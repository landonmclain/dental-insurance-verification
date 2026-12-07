"""The canonical audit stream: one append-only JSONL file, every server action.

``data/state/audit.jsonl`` is the single audit record for the whole server — one
JSON object per line. It is not per-card: every line carries ``card_id``/``job_id``,
so per-card views are a filter, not the storage unit. The stream is append-only and
survives clears: a ``cleared_all`` line names the count and the chain head it wiped.

Line schema:

- ``seq`` — monotonic, never reused
- ``ts`` — timestamp with timezone
- ``card_id``, ``job_id``
- ``trace_id`` — the OTel W3C trace id; one id, two systems: a raw-log line and its
  Langfuse trace.
- ``category`` — taxonomy below
- ``action`` — the specific call (e.g. the ``stedi.eligibility`` POST)
- ``status`` — ``ok`` | ``error`` | ``refused``
- ``duration_ms``
- ``detail`` — small structured fields (route, outcome, counts)
- ``request``, ``response`` — full bodies for external calls; PHI is synthetic in
  the demo, clearable on demand, local-only in production
- ``hash`` — sha256 (keyed HMAC when ``IV_AUDIT_KEY`` is set) of this line;
  ``prev_hash`` — the previous line's hash. The hash chain is what separates an
  audit log from a log file: tamper-evident.

Single writer. Appends take an advisory lock, extend the chain, and keep the last
hash in memory.
"""

from __future__ import annotations

import contextvars
import fcntl
import hashlib
import hmac
import json
import secrets
from datetime import datetime
from pathlib import Path

# The taxonomy. Every write point names one of these.
CATEGORIES = (
    "http.request",  # the catch-all: every backend call
    "pipeline.stage",  # vision read, validate, 270 send, eligibility, summarize, ask
    "stedi.eligibility",  # the Stedi 270/271, with the raw X12 bodies
    "model.call",  # vision and ask model calls: provider, model, prompt, tokens
    "model.ask",  # the grounded Q&A turn, tied to trace_id
    "ui.action",  # the POSTs a user triggered (verify, ask), human-attributed
)

STATUSES = ("ok", "error", "refused")

# The middleware's catch-all is the stream's bulk: the frontend polls `/config`
# and `/audit/verify`, so ``http.request`` is the majority of lines. Reads exclude
# it unless the caller names it, so the API default matches the audit page's
# checkbox default and the raw log shows events by default.
NOISE_CATEGORY = "http.request"

# Milestone actions for the executive-summary view: the actions the write points
# actually produce, in the order a card run passes through them.
MILESTONE_ACTIONS = ("verify_run", "ask", "cleared_all")

# The hash-chain seed: prev_hash for the first line.
GENESIS = "0" * 64

# The request's trace id, shared by every write point in the same request. The
# middleware sets it; the pipeline, Stedi, and model calls read it by default, so
# one id ties the raw line to the OTel/Langfuse trace.
_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "audit_trace_id", default=None
)

# The card the current work belongs to. The request middleware sets it for
# request-scoped lines; the job thread sets it at the start of a run, so the
# pipeline stages, the model call, and the Stedi call inside the run all write
# card-filterable lines. A verification run happens in a background thread,
# outside the request, so the run itself has to name its card.
_card_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("audit_card_id", default=None)

# The recorded root span of the current run. The pipeline sets it once, at the
# start of a card run, to the span id of its 'pipeline.run' root. Any span opened
# without an explicit parent nests under it -- the stage spans, the vlm model
# call, and the Stedi call inside a run all land in the run's tree. A follow-up
# ask runs in its own request, so the ask endpoint reads the card's stored root
# and passes it explicitly; the contextvar is empty on that request.
_root_span_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "audit_root_span_id", default=None
)


def new_trace_id() -> str:
    """A W3C trace id: 32 hex chars, the format OTel and Langfuse read."""
    return secrets.token_hex(16)


def card_trace_id(card_id: str, run_ts: str) -> str:
    """A W3C trace id derived from a card and the moment its run started.

    A card scan is one trace: the trace id is the card + the run timestamp, hashed
    to a valid 32-hex id. Scanning the same card again is a DIFFERENT trace -- the
    run timestamp differs -- so runs do not merge. A follow-up ask for that run
    re-uses THIS id (the one the verify request returned), so the ask lands in the
    same trace as its run. The card itself is the grouping across runs -- that is
    the session id, not this trace id.
    """
    return hashlib.sha256(f"{card_id}:{run_ts}".encode()).hexdigest()[:32]


def set_trace_id(trace_id: str) -> None:
    _trace_id.set(trace_id)


def get_trace_id() -> str | None:
    return _trace_id.get()


def set_card_id(card_id: str | None) -> None:
    """Name the card the running code's lines belong to."""
    _card_id.set(card_id)


def get_card_id() -> str | None:
    return _card_id.get()


def set_root_span_id(span_id: int | None) -> None:
    """Name the recorded root span the current run's spans nest under."""
    _root_span_id.set(span_id)


def get_root_span_id() -> int | None:
    return _root_span_id.get()


def served_categories(explicit: list[str]) -> list[str]:
    """The categories one read serves: the named ones, or the whole taxonomy
    without the ``http.request`` catch-all when none are named.

    An explicit list is taken as-is, so naming only ``http.request`` gets the
    catch-all, and naming every category gets the unfiltered stream.
    """
    if explicit:
        return list(explicit)
    return [c for c in CATEGORIES if c != NOISE_CATEGORY]


def _line_hash(body: dict, key: bytes | None) -> str:
    """The line's content digest, excluding the hash fields. Keyed HMAC when a
    key is set, plain sha256 when not."""
    content = {k: v for k, v in body.items() if k not in ("hash", "prev_hash")}
    payload = json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    if key:
        return hmac.new(key, payload, hashlib.sha256).hexdigest()
    return hashlib.sha256(payload).hexdigest()


class AuditLog:
    """Append-only writer and reader over the canonical stream.

    A line is appended per server action: middleware requests, Stedi calls,
    pipeline stages, model calls, and the user-triggered POSTs. The reader serves
    the audit views — filtered pages, the raw tail, milestones — as filters of the
    same stream. No new storage.
    """

    def __init__(self, path: Path | str, key: str = ""):
        self.path = Path(path)
        self._key = key.encode() if key else None
        self._seq = 0
        self._last_hash = GENESIS
        self._sync()

    def _sync(self) -> None:
        """Seed seq and the chain head from the last line on disk."""
        if not self.path.exists():
            return
        last = None
        with self.path.open("r") as fh:
            for line in fh:
                if line.strip():
                    last = line
        if last is None:
            return
        try:
            rec = json.loads(last)
            self._seq = rec.get("seq", 0)
            self._last_hash = rec.get("hash", GENESIS)
        except json.JSONDecodeError:
            # The last line is not parseable (a torn write); the chain head is
            # the hash of the last good line, which the reader reports.
            pass

    def log(
        self,
        category: str,
        action: str,
        status: str = "ok",
        card_id: str | None = None,
        job_id: str | None = None,
        trace_id: str | None = None,
        duration_ms: int | None = None,
        detail: dict | None = None,
        request: str | None = None,
        response: str | None = None,
    ) -> dict:
        """Append one line, chained. Returns the recorded line."""
        if trace_id is None:
            trace_id = get_trace_id()
        if card_id is None:
            card_id = get_card_id()
        body = {
            "seq": self._seq + 1,
            "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "card_id": card_id,
            "job_id": job_id,
            "trace_id": trace_id,
            "category": category,
            "action": action,
            "status": status,
            "duration_ms": duration_ms,
            "detail": detail,
            "request": request,
            "response": response,
            "prev_hash": self._last_hash,
        }
        body["hash"] = _line_hash(body, self._key)
        self._append(body)
        self._seq = body["seq"]
        self._last_hash = body["hash"]
        return body

    def _append(self, body: dict) -> None:
        """Append under the advisory lock: one writer, no interleaving."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(json.dumps(body, separators=(",", ":")) + "\n")
            fh.flush()

    def read(self) -> list[dict]:
        """The whole stream, in append order. Torn lines are dropped."""
        if not self.path.exists():
            return []
        out = []
        with self.path.open("r") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def tail(
        self,
        n: int = 50,
        offset: int = 0,
        categories: list[str] | None = None,
        card_id: str | None = None,
    ) -> tuple[list[dict], int]:
        """The newest ``n`` matches at ``offset``, newest first, plus the total.

        ``offset`` pages toward older lines. The tail takes the same filters the
        filtered views do, so the raw log can show one card's events without the
        catch-all's polling lines.
        """
        rows = self.read()
        if categories:
            rows = [r for r in rows if r["category"] in categories]
        if card_id:
            rows = [r for r in rows if r.get("card_id") == card_id]
        total = len(rows)
        return rows[total - offset - n : total - offset][::-1], total

    def filter(
        self,
        categories: list[str] | None = None,
        card_id: str | None = None,
        job_id: str | None = None,
        trace_id: str | None = None,
        status: str | None = None,
        since: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        """One filtered page, newest first, plus the count of all matches.

        ``categories`` is a set of the taxonomy, not one category. ``since`` is an
        ISO timestamp; ``offset`` pages toward older lines.
        """
        rows = self.read()
        if categories:
            rows = [r for r in rows if r["category"] in categories]
        if card_id:
            rows = [r for r in rows if r.get("card_id") == card_id]
        if job_id:
            rows = [r for r in rows if r.get("job_id") == job_id]
        if trace_id:
            rows = [r for r in rows if r.get("trace_id") == trace_id]
        if status:
            rows = [r for r in rows if r["status"] == status]
        if since:
            rows = [r for r in rows if r["ts"] >= since]
        total = len(rows)
        rows.reverse()
        page = rows[offset : offset + limit] if limit else rows[offset:]
        return page, total

    def milestones(
        self,
        card_id: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        """One page of the executive summary, newest first, plus the total."""
        rows = [r for r in self.read() if r["action"] in MILESTONE_ACTIONS]
        if card_id:
            rows = [r for r in rows if r.get("card_id") == card_id]
        total = len(rows)
        rows.reverse()
        page = rows[offset : offset + limit] if limit else rows[offset:]
        return page, total

    def verify_chain(self) -> tuple[bool, int]:
        """Verify the hash chain. Returns (ok, seq of first break)."""
        prev = GENESIS
        for rec in self.read():
            if rec.get("prev_hash") != prev:
                return False, rec.get("seq", 0)
            if rec.get("hash") != _line_hash(rec, self._key):
                return False, rec.get("seq", 0)
            prev = rec["hash"]
        return True, 0

    def clear_all(self) -> int:
        """Wipe the stream, recording the clear as the new head.

        A full wipe cannot leave the prior lines in place, so the ``cleared_all``
        line names the count and the chain head it wiped.
        """
        rows = self.read()
        removed = len(rows)
        head = rows[-1]["hash"] if rows else GENESIS
        self._last_hash = GENESIS
        self._seq = 0
        line = self.log(
            "ui.action",
            "cleared_all",
            detail={"lines_removed": removed, "prior_head": head},
        )
        self._write([line])
        return removed

    def _write(self, lines: list[dict]) -> None:
        """Replace the file (rewrites happen only for clears)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w") as fh:
            for rec in lines:
                fh.write(json.dumps(rec, separators=(",", ":")) + "\n")


# One log per stream path, shared by the API process.
_LOGS: dict[Path, AuditLog] = {}


def get_audit_log(path: Path | str, key: str = "") -> AuditLog:
    """The process-wide audit log for the given stream path.

    ``audit.jsonl`` lives under the gitignored state directory, so clearing the
    demo clears it.
    """
    root = Path(path)
    key_ = root.resolve()
    if key_ not in _LOGS:
        _LOGS[key_] = AuditLog(key_, key)
    return _LOGS[key_]

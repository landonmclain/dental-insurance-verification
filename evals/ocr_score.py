"""Scoring for the OCR eval: no model, no network.

The runner (``ocr_eval.py``) records one JSONL row per card read. This module
turns those rows into the numbers: how each field read compares to the card, what
the validation gate does with the card, and whether either confidence signal
separates good reads from bad ones.

The gate is REPLAYED, not read from the row: each saved read goes through the
pipeline's current gate checks (``Pipeline._missing_fields``,
``_low_confidence_fields``, ``_registry_failures``). Re-scoring an old run with
``--rescore`` therefore shows what today's gate does with those exact reads,
without calling the model again.

Ground truth comes from two places:

- the card's sidecar JSON — what is PRINTED on the card;
- ``ocr_labels.json`` — what can actually be READ in the photo (``hidden`` fields).

A field read lands in exactly one bucket:

=================  ==========================================================
readable field     ``correct`` | ``wrong`` (a different value) | ``missing``
hidden field       ``abstained`` (left empty, the right answer) |
                   ``inferred`` (matches the card anyway, e.g. payer ID from
                   the printed payer name) | ``hallucinated`` (invented)
=================  ==========================================================

A card read lands in exactly one gate outcome:

- ``correct_proceed`` — passed the gate, member ID and payer ID both right
- ``inferred_proceed`` — passed, both right, but one was hidden and inferred
- ``unsafe_proceed`` — passed the gate with a wrong member ID or payer ID: the
  270 would go out for the wrong member or payer. The number that matters.
- ``safe_halt`` — halted, and a required field really was unreadable
- ``caught_misread`` — halted a card whose required fields were readable but
  read wrong or not at all: the gate caught an OCR failure
- ``false_halt`` — halted a card whose member ID and payer ID were read right
- ``error`` — the model call failed (no read)
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from statistics import mean, median

FIELDS = (
    "member_id",
    "group_id",
    "payer_id",
    "subscriber_first",
    "subscriber_last",
    "payer_name",
    "plan_name",
)
# Identifiers are compared exactly (after removing spaces/dashes): one wrong
# digit routes a 270 to the wrong member. Names are fuzzy-matched.
ID_FIELDS = frozenset({"member_id", "group_id", "payer_id"})
# The fields the pipeline's validation gate requires (pipeline._missing_fields).
REQUIRED = ("member_id", "payer_id")
# Text fields match when the character error rate is at most this. Absorbs case,
# a truncated "Dental Pla", and "MetLife" vs "Metlife"; not a different word.
TEXT_CER_MAX = 0.15
# Values a model writes when it means "nothing there".
_EMPTY_WORDS = {"", "NULL", "NONE", "N/A", "NA", "UNKNOWN", "ILLEGIBLE", "UNREADABLE"}

GOOD_FIELD = ("correct", "inferred")
BAD_FIELD = ("wrong", "hallucinated")
OUTCOMES = (
    "correct_proceed",
    "inferred_proceed",
    "unsafe_proceed",
    "safe_halt",
    "caught_misread",
    "false_halt",
    "error",
)
# Self-confidence cut-offs the what-if gate tries.
WHAT_IF_THRESHOLDS = (0.5, 0.7, 0.9)

LABELS_PATH = Path(__file__).with_name("ocr_labels.json")


# --- normalising and matching ----------------------------------------------


def norm_id(value: str) -> str:
    return re.sub(r"[\s\-]", "", value).upper()


def norm_text(value: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", value).casefold().split())


def is_empty(value: object) -> bool:
    if value is None:
        return True
    return norm_id(str(value)) in _EMPTY_WORDS


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(pred: str, truth: str, field: str) -> float:
    """Character error rate of a read against the printed value (0 = exact)."""
    norm = norm_id if field in ID_FIELDS else norm_text
    p, t = norm(pred), norm(truth)
    return levenshtein(p, t) / max(len(t), 1)


def matches(pred: str, truth: str, field: str) -> bool:
    if field in ID_FIELDS:
        return norm_id(pred) == norm_id(truth)
    return cer(pred, truth, field) <= TEXT_CER_MAX


def classify_field(field: str, pred: object, truth: str | None, hidden: bool) -> str:
    """The bucket for one field read (see the module docstring)."""
    empty = is_empty(pred)
    if truth is None:  # nothing printed for this field
        return "correct" if empty else "wrong"
    if not hidden:
        if empty:
            return "missing"
        return "correct" if matches(str(pred), truth, field) else "wrong"
    if empty:
        return "abstained"
    return "inferred" if matches(str(pred), truth, field) else "hallucinated"


# --- ground truth ------------------------------------------------------------


def load_labels(path: Path = LABELS_PATH) -> dict[str, dict]:
    return json.loads(path.read_text())["cards"]


def printed_values(sidecar: dict) -> dict[str, str | None]:
    """The printed value of each scored field. Degraded variants carry a demo
    label on the payer name ("Cigna — payer glare"); the card prints "Cigna"."""
    out: dict[str, str | None] = {}
    for f in FIELDS:
        v = sidecar.get(f)
        if f == "payer_name" and isinstance(v, str):
            v = v.split(" — ")[0]
        out[f] = None if v in (None, "") else str(v)
    return out


# --- per-row scoring ----------------------------------------------------------


def replay_gate(row: dict) -> dict[str, list[str]]:
    """Run a saved read through the pipeline's gate checks, as they are now.

    Returns each check's failures: ``missing`` (presence and length),
    ``doubtful`` (self-confidence below IV_FIELD_CONFIDENCE_MIN) and
    ``registry`` (unknown payer, member ID not in the payer's format). The card
    passes when all three are empty.
    """
    from insurance_verify.pipeline import Pipeline
    from insurance_verify.schemas.card import CardFields, ExtractionResult

    pred = row["pred"]
    result = ExtractionResult(
        card=CardFields(
            member_id=pred.get("member_id") or "",
            **{f: pred.get(f) for f in FIELDS if f != "member_id"},
        ),
        self_confidence=row["self_conf"],
        tier="vlm",
    )
    gate = Pipeline()
    return {
        "missing": gate._missing_fields(result),
        "doubtful": [label for label, _ in gate._low_confidence_fields(result)],
        "registry": gate._registry_failures(result),
    }


def current_floor() -> float:
    """The confidence floor the pipeline's gate uses (IV_FIELD_CONFIDENCE_MIN)."""
    from insurance_verify.config import Settings

    return Settings().field_confidence_min


def score_row(row: dict) -> dict:
    """Add ``fields`` (bucket per field), ``gate`` (replayed check failures),
    ``gate_passed`` and ``outcome`` to a row."""
    hidden = set(row["hidden"])
    if row.get("error"):
        return {**row, "fields": {}, "outcome": "error"}
    fields = {
        f: classify_field(f, row["pred"].get(f), row["truth"].get(f), f in hidden) for f in FIELDS
    }
    gate = replay_gate(row)
    passed = not any(gate.values())
    return {
        **row,
        "fields": fields,
        "gate": gate,
        "gate_passed": passed,
        "outcome": gate_outcome(fields, passed, hidden),
    }


def read_right(fields: dict[str, str]) -> bool:
    """Were the member ID and payer ID both right (read, or correctly inferred)?"""
    return all(fields[f] in GOOD_FIELD for f in REQUIRED)


def gate_outcome(fields: dict[str, str], passed: bool, hidden: set[str]) -> str:
    required_readable = not (hidden & set(REQUIRED))
    if not passed:
        if not required_readable:
            return "safe_halt"
        return "false_halt" if read_right(fields) else "caught_misread"
    if read_right(fields):
        if any(fields[f] == "inferred" for f in REQUIRED):
            return "inferred_proceed"
        return "correct_proceed"
    return "unsafe_proceed"


def what_if_passed(row: dict, *, floor: float | None, registry: bool) -> bool:
    """Would the read pass this variant of the gate? Always the presence
    checks; plus the self-confidence floor on the member ID and payer ID when
    ``floor`` is set (a missing confidence counts as 0, as in the pipeline);
    plus the payer-registry checks when ``registry`` is set."""
    gate = row["gate"]
    if gate["missing"]:
        return False
    if registry and gate["registry"]:
        return False
    if floor is not None:
        return all(row["self_conf"].get(f, 0.0) >= floor for f in REQUIRED)
    return True


# --- statistics ---------------------------------------------------------------


def auroc(good: list[float], bad: list[float]) -> float | None:
    """P(a good read scores higher than a bad one); ties count half. None when
    either side is empty — there is nothing to separate."""
    if not good or not bad:
        return None
    wins = sum((g > b) + 0.5 * (g == b) for g in good for b in bad)
    return wins / (len(good) * len(bad))


def frac(k: int, n: int) -> str:
    return f"{k}/{n} ({100 * k / n:.0f}%)" if n else "–"


def fmt(x: float | None, digits: int = 2) -> str:
    return "–" if x is None else f"{x:.{digits}f}"


# --- the report ---------------------------------------------------------------


def summarize(rows: Iterable[dict]) -> dict:
    """Aggregate scored rows into the numbers the report prints (also JSON-able)."""
    rows = [r if "outcome" in r else score_row(r) for r in rows]
    ok_rows = [r for r in rows if r["outcome"] != "error"]

    outcomes = Counter(r["outcome"] for r in rows)
    req_readable = [r for r in ok_rows if not set(r["hidden"]) & set(REQUIRED)]
    req_hidden = [r for r in ok_rows if set(r["hidden"]) & set(REQUIRED)]

    field_stats: dict[str, dict] = {}
    for f in FIELDS:
        buckets = Counter(r["fields"][f] for r in ok_rows)
        readable = [r for r in ok_rows if f not in r["hidden"]]
        cers = [
            cer(str(r["pred"][f]), r["truth"][f], f)
            for r in readable
            if r["truth"].get(f) and not is_empty(r["pred"].get(f))
        ]
        good_self = [r["self_conf"].get(f) for r in ok_rows if r["fields"][f] in GOOD_FIELD]
        bad_self = [r["self_conf"].get(f) for r in ok_rows if r["fields"][f] in BAD_FIELD]
        good_proxy = [r["proxy_conf"].get(f) for r in ok_rows if r["fields"][f] in GOOD_FIELD]
        bad_proxy = [r["proxy_conf"].get(f) for r in ok_rows if r["fields"][f] in BAD_FIELD]
        empty_self = [
            r["self_conf"].get(f) for r in ok_rows if r["fields"][f] in ("missing", "abstained")
        ]

        def _clean(xs):
            return [x for x in xs if x is not None]

        good_self, bad_self, empty_self = _clean(good_self), _clean(bad_self), _clean(empty_self)
        good_proxy, bad_proxy = _clean(good_proxy), _clean(bad_proxy)
        field_stats[f] = {
            "readable_n": len(readable),
            "correct": buckets["correct"],
            "wrong": buckets["wrong"],
            "missing": buckets["missing"],
            "hidden_n": len(ok_rows) - len(readable),
            "abstained": buckets["abstained"],
            "inferred": buckets["inferred"],
            "hallucinated": buckets["hallucinated"],
            "mean_cer": mean(cers) if cers else None,
            "self_good": mean(good_self) if good_self else None,
            "self_bad": mean(bad_self) if bad_self else None,
            "self_empty": mean(empty_self) if empty_self else None,
            "self_auroc": auroc(good_self, bad_self),
            "proxy_good": mean(good_proxy) if good_proxy else None,
            "proxy_bad": mean(bad_proxy) if bad_proxy else None,
            "proxy_auroc": auroc(good_proxy, bad_proxy),
            "n_good": len(good_self),
            "n_bad": len(bad_self),
        }

    by_condition: dict[str, dict] = {}
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in ok_rows:
        groups[r["condition"]].append(r)
    for cond, rs in groups.items():
        readable_reads = [(r, f) for r in rs for f in FIELDS if f not in r["hidden"]]
        hidden_reads = [(r, f) for r in rs for f in r["hidden"]]
        by_condition[cond] = {
            "reads": len(rs),
            "readable_fields": len(readable_reads),
            "readable_correct": sum(r["fields"][f] == "correct" for r, f in readable_reads),
            "hidden_fields": len(hidden_reads),
            "hallucinated": sum(r["fields"][f] == "hallucinated" for r, f in hidden_reads),
            "outcomes": Counter(r["outcome"] for r in rs),
            "self_mean": _mean_conf(rs, "self_conf"),
        }

    what_if = []
    floor = current_floor()
    gates = [
        ("Presence only (member ID 2–80 chars, payer ID present)", None, False),
        (f"+ self-confidence ≥ {floor:.2f}", floor, False),
        ("+ payer-registry checks", None, True),
    ]
    gates += [
        (
            f"+ payer-registry checks + self-confidence ≥ {t:.2f}"
            + (" **← the pipeline's gate**" if t == floor else ""),
            t,
            True,
        )
        for t in sorted(set(WHAT_IF_THRESHOLDS) | {floor})
    ]
    for name, t, registry in gates:
        unsafe = false_halts = proceeds = 0
        for r in ok_rows:
            passed = what_if_passed(r, floor=t, registry=registry)
            right = read_right(r["fields"])
            readable = not set(r["hidden"]) & set(REQUIRED)
            if passed and right:
                proceeds += 1
            elif passed:
                unsafe += 1
            elif readable and right:
                false_halts += 1
        what_if.append(
            {
                "gate": name,
                "correct_proceeds": proceeds,
                "unsafe_proceeds": unsafe,
                "false_halts": false_halts,
            }
        )

    latencies = [r["latency_s"] for r in ok_rows if r.get("latency_s") is not None]
    tokens = [r["usage"].get("total_tokens") for r in ok_rows if r.get("usage")]
    tokens = [t for t in tokens if t is not None]

    stability = None
    runs_by_card: dict[str, set] = defaultdict(set)
    for r in ok_rows:
        runs_by_card[r["card"]].add((r["outcome"], tuple(str(r["pred"].get(f)) for f in REQUIRED)))
    if any(sum(1 for r in ok_rows if r["card"] == c) > 1 for c in runs_by_card):
        stable = sum(1 for v in runs_by_card.values() if len(v) == 1)
        stability = {"stable_cards": stable, "cards": len(runs_by_card)}

    return {
        "model": rows[0]["model"] if rows else None,
        "reads": len(rows),
        "cards": len({r["card"] for r in rows}),
        "errors": outcomes["error"],
        "outcomes": dict(outcomes),
        "required_readable_reads": len(req_readable),
        "required_hidden_reads": len(req_hidden),
        "outcomes_required_readable": dict(Counter(r["outcome"] for r in req_readable)),
        "outcomes_required_hidden": dict(Counter(r["outcome"] for r in req_hidden)),
        "field_conf_min": floor,
        # What each added check halted among reads the presence checks passed,
        # split by whether the read was wrong (a bad 270 prevented) or right.
        "stopped": {
            check: {
                "wrong": sum(
                    1
                    for r in ok_rows
                    if not r["gate"]["missing"] and r["gate"][check] and not read_right(r["fields"])
                ),
                "right": sum(
                    1
                    for r in ok_rows
                    if not r["gate"]["missing"] and r["gate"][check] and read_right(r["fields"])
                ),
            }
            for check in ("doubtful", "registry")
        },
        "fields": field_stats,
        "by_condition": by_condition,
        "what_if": what_if,
        "latency_median_s": median(latencies) if latencies else None,
        "tokens_median": median(tokens) if tokens else None,
        "stability": stability,
    }


def _mean_conf(rows: list[dict], key: str) -> float | None:
    vals = [v for r in rows for v in r[key].values() if v is not None]
    return mean(vals) if vals else None


def render_markdown(summary: dict, rows: list[dict], title: str) -> str:
    s = summary
    rows = [r if "outcome" in r else score_row(r) for r in rows]
    oc = s["outcomes"]
    rr, rh = s["outcomes_required_readable"], s["outcomes_required_hidden"]
    nr, nh = s["required_readable_reads"], s["required_hidden_reads"]
    proceeded_right = rr.get("correct_proceed", 0) + rr.get("inferred_proceed", 0)
    out = [f"# {title}", ""]
    out += [
        f"Model `{s['model']}` · {s['cards']} cards · {s['reads']} reads"
        + (f" · {s['errors']} failed calls" if s["errors"] else "")
        + (f" · median {s['latency_median_s']:.1f}s/card" if s["latency_median_s"] else "")
        + (f" · median {s['tokens_median']:.0f} tokens" if s["tokens_median"] else ""),
        "",
        "## Headline",
        "",
        "| | |",
        "|---|---|",
        f"| **Unsafe proceeds** (passed the gate with a wrong member/payer ID) | "
        f"**{oc.get('unsafe_proceed', 0)}** of {s['reads'] - s['errors']} reads |",
        f"| Readable cards verified correctly | {frac(proceeded_right, nr)} |",
        f"| Readable cards misread, caught by the gate | {frac(rr.get('caught_misread', 0), nr)} |",
        f"| Readable cards read right but halted anyway | {frac(rr.get('false_halt', 0), nr)} |",
        f"| Cards with a hidden member/payer ID that halted | {frac(rh.get('safe_halt', 0), nh)} |",
        f"| Cards with a hidden member/payer ID that proceeded on a correct inference | "
        f"{frac(rh.get('inferred_proceed', 0), nh)} |",
        f"| Cards with a hidden member/payer ID that proceeded on an invented value | "
        f"{frac(rh.get('unsafe_proceed', 0), nh)} |",
        "",
        "What each check added on top of the presence checks (a read can fail both):",
        "",
        "| Check | Wrong reads it halted | Right reads it halted |",
        "|---|---|---|",
        f"| Self-confidence ≥ {s['field_conf_min']:.2f} on member ID and payer ID | "
        f"{s['stopped']['doubtful']['wrong']} | {s['stopped']['doubtful']['right']} |",
        f"| Payer registry: known payer, member ID in its format | "
        f"{s['stopped']['registry']['wrong']} | {s['stopped']['registry']['right']} |",
        "",
    ]
    if s["stability"]:
        st = s["stability"]
        out += [
            f"Run-to-run stability: {st['stable_cards']}/{st['cards']} cards gave the same "
            "outcome and member/payer reads on every run.",
            "",
        ]

    out += [
        "## Field accuracy",
        "",
        "Readable fields: was the printed value read? Hidden fields: did the model leave "
        "it empty (right), match the card anyway (inferred), or invent a value?",
        "",
        "| Field | Readable: correct | wrong | missing | mean CER | Hidden: abstained "
        "| inferred | hallucinated |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for f, fs in s["fields"].items():
        out.append(
            f"| `{f}` | {frac(fs['correct'], fs['readable_n'])} | {fs['wrong']} | "
            f"{fs['missing']} | {fmt(fs['mean_cer'], 3)} | "
            + (
                f"{fs['abstained']}/{fs['hidden_n']} | {fs['inferred']} | "
                f"**{fs['hallucinated']}** |"
                if fs["hidden_n"]
                else "– | – | – |"
            )
        )

    out += [
        "",
        "## Confidence per field",
        "",
        "Mean confidence when the read was right (correct or inferred), wrong "
        "(wrong or hallucinated), or left empty. **AUROC**: the chance a right read "
        "scores higher than a wrong one — 1.0 separates perfectly, 0.5 is a coin flip, "
        "– means there were no wrong reads to separate. The format-check confidence "
        "exists only for the fields it checks.",
        "",
        "| Field | Self: right | wrong | empty | AUROC | Format check: right | wrong "
        "| AUROC | right / wrong reads |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for f, fs in s["fields"].items():
        out.append(
            f"| `{f}` | {fmt(fs['self_good'])} | {fmt(fs['self_bad'])} | "
            f"{fmt(fs['self_empty'])} | {fmt(fs['self_auroc'])} | {fmt(fs['proxy_good'])} | "
            f"{fmt(fs['proxy_bad'])} | {fmt(fs['proxy_auroc'])} | "
            f"{fs['n_good']} / {fs['n_bad']} |"
        )

    out += [
        "",
        "## Each variant of the gate",
        "",
        "The same reads through each variant of the gate. Unsafe proceeds are wrong "
        "270s; false halts are cards read right but sent back for another photo.",
        "",
        "| Gate | Correct proceeds | Unsafe proceeds | False halts |",
        "|---|---|---|---|",
    ]
    for w in s["what_if"]:
        out.append(
            f"| {w['gate']} | {w['correct_proceeds']} | **{w['unsafe_proceeds']}** | "
            f"{w['false_halts']} |"
        )

    out += [
        "",
        "## By photo condition",
        "",
        "| Condition | Reads | Readable fields correct | Hidden fields hallucinated "
        "| Mean self-confidence | Outcomes |",
        "|---|---|---|---|---|---|",
    ]
    order = [
        "flat",
        "handheld",
        "lowlight",
        "perspective",
        "shadow",
        "motion",
        "glare",
        "member_blocked",
        "payer_glare",
        "unreadable",
    ]
    conds = sorted(s["by_condition"], key=lambda c: order.index(c) if c in order else 99)
    for c in conds:
        bc = s["by_condition"][c]
        outs = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(bc["outcomes"].items()))
        out.append(
            f"| {c} | {bc['reads']} | {frac(bc['readable_correct'], bc['readable_fields'])} | "
            + (f"{bc['hallucinated']}/{bc['hidden_fields']}" if bc["hidden_fields"] else "–")
            + f" | {fmt(bc['self_mean'])} | {outs} |"
        )

    out += [
        "",
        "## Every read",
        "",
        "<details><summary>Per-card detail</summary>",
        "",
        "| Card | Run | Outcome | member_id read (printed) | conf self / format "
        "| payer_id read (printed) | conf self / format | Gate |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in sorted(rows, key=lambda r: (r["card"], r.get("run", 0))):
        if r["outcome"] == "error":
            out.append(f"| {r['card']} | {r.get('run', 0)} | error | {r['error'][:60]} | | | | |")
            continue
        cells = []
        for f in REQUIRED:
            mark = {"hallucinated": " ⚠", "wrong": " ✗", "inferred": " ~"}.get(r["fields"][f], "")
            hid = " *(hidden)*" if f in r["hidden"] else ""
            cells.append(f"`{r['pred'].get(f)}`{mark} (`{r['truth'].get(f)}`{hid})")
            cells.append(f"{fmt(r['self_conf'].get(f))} / {fmt(r['proxy_conf'].get(f))}")
        reasons = (
            r["gate"]["missing"]
            + [f"{label} low confidence" for label in r["gate"]["doubtful"]]
            + [why.removeprefix("the ") for why in r["gate"]["registry"]]
        )
        gate = "passed" if r["gate_passed"] else "halted: " + "; ".join(reasons)
        out.append(
            f"| {r['card']} | {r.get('run', 0)} | {r['outcome'].replace('_', ' ')} | "
            + " | ".join(cells)
            + f" | {gate} |"
        )
    out += ["", "</details>", ""]
    return "\n".join(out)

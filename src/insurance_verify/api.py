"""FastAPI backend: verify endpoint + SSE event stream.

The frontend POSTs a card id, gets a job id, then subscribes to the SSE stream
to watch the pipeline run in real time. The pipeline runs on the committed
sample card image; there is no upload.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from insurance_verify.ask import AskRequest, stream_answer
from insurance_verify.audit import (
    card_trace_id,
    get_audit_log,
    new_trace_id,
    served_categories,
    set_card_id,
    set_trace_id,
)
from insurance_verify.config import get_audit_settings, get_settings, provider_of
from insurance_verify.events import broker, sse_format
from insurance_verify.observability import flush_observability, setup_observability

# FastAPI 0.143 ships built-in ASGI telemetry that auto-activates once a global
# TracerProvider is configured, emitting a root span + fastapi.* children per
# HTTP request. /config polling floods Langfuse with that framework noise. Our
# pipeline/model spans are emitted on the provider directly (trace_span), so
# disabling FastAPI tracing drops the noise without touching our spans.
app = FastAPI(
    title="Insurance Verify",
    version="0.1.0",
    # tracing=False drops the per-request root span; operation_spans=False drops
    # the fastapi.dependencies/endpoint/serialization children (gated separately
    # in _asgi.py). metrics/logs stay on -- harmless, no spans.
    telemetry={"tracing": False, "operation_spans": False},
)

CARDS_DIR = Path("data/cards")


@app.on_event("startup")
def _start_tracing() -> None:
    """Configure the global OTel provider once, if the ingest keys are set. No-op
    when tracing is off, so a demo with no keys runs the same code path."""
    setup_observability()


@app.middleware("http")
async def trace_request(request, call_next):
    """Open one trace per request, carry its id in the context var, and record
    the request as one ``http.request`` audit line — the taxonomy's catch-all.

    The response echoes the trace id in a header, so a client (the eval harness)
    can read the trace id for the run it just triggered. The line carries method,
    path, status code, and duration; bodies stay with the write points that own
    them (ui.action, stedi.eligibility), so the catch-all stays cheap. Reads
    exclude this category by default, which is what keeps the frontend's polling
    of /config and /audit/verify out of the page's default view.
    """
    trace_id = new_trace_id()
    set_trace_id(trace_id)
    start = time.monotonic()
    response = await call_next(request)
    response.headers["X-Trace-Id"] = trace_id
    flush_observability()
    settings = get_audit_settings()
    get_audit_log(settings.audit_path, settings.audit_key).log(
        "http.request",
        f"{request.method} {request.url.path}",
        status="ok" if response.status_code < 400 else "refused",
        duration_ms=int((time.monotonic() - start) * 1000),
        detail={"path": request.url.path, "status_code": response.status_code},
    )
    return response


class VerifyRequest(BaseModel):
    card_id: str


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/config")
def config() -> dict:
    """Runtime mode, active vision/ask models and providers, and Stedi key status."""
    settings = get_settings()
    return {
        "mode": settings.mode,
        "ask_enabled": settings.ask_enabled,
        "vision_model": settings.vision_model,
        "vision_provider": provider_of(settings.vision_model),
        "ask_model": settings.ask_model,
        "ask_provider": provider_of(settings.ask_model),
        "stedi_key_set": bool(settings.stedi_api_key),
    }


@app.get("/cards")
def list_cards() -> list[dict]:
    """List the generated sample cards for the demo card picker."""
    cards: list[dict] = []
    for png in sorted(CARDS_DIR.glob("card_*.png")):
        card_id = png.stem
        payer = None
        sidecar = png.with_suffix(".json")
        if sidecar.exists():
            try:
                payer = json.loads(sidecar.read_text()).get("payer_name")
            except Exception:
                payer = None
        cards.append({"id": card_id, "payer": payer, "image_url": f"/cards/{card_id}/image"})
    return cards


@app.get("/cards/{card_id}/image")
def card_image(card_id: str) -> FileResponse:
    """Serve one generated sample card image."""
    png = CARDS_DIR / f"{card_id}.png"
    if not png.exists():
        raise HTTPException(status_code=404, detail="Card not found")
    return FileResponse(png, media_type="image/png")


@app.post("/verify")
async def verify(req: VerifyRequest) -> dict:
    """Run the pipeline on a committed sample card, return a job id to subscribe to.

    The trace id is minted from the card + the moment this run starts, not the
    middleware's per-request random id: a card scan is one trace, and re-scanning
    the card is a NEW trace (the run timestamp differs). The id is returned so a
    follow-up ask can reuse it and land in this run's trace.
    """
    png = CARDS_DIR / f"{req.card_id}.png"
    if not req.card_id.startswith("card_") or not png.exists():
        raise HTTPException(status_code=404, detail="Card not found")

    run_ts = datetime.now(UTC).isoformat()
    trace_id = card_trace_id(req.card_id, run_ts)
    # Override the middleware's random id so the job thread's spans carry this one.
    set_trace_id(trace_id)
    set_card_id(req.card_id)
    job_id = broker.create_job(str(png), card_id=req.card_id)
    return {"job_id": job_id, "trace_id": trace_id}


@app.post("/ask")
async def ask(req: AskRequest) -> StreamingResponse:
    """Grounded benefit Q&A: stream an answer from the run's parsed 271.

    The request carries the raw 271 and in-run history, so the endpoint is
    stateless. Mock mode refuses (403) — the chat needs a text model.
    """
    if not get_settings().ask_enabled:
        raise HTTPException(
            status_code=403,
            detail="Q&A chat is not available in mock mode",
        )

    # A follow-up ask joins the run it questions. The card's OTel-minted trace
    # id from the broker takes precedence over the card+time hash the verify
    # request returned: the run's root lives in the OTel-minted trace, so the
    # ask must land in THAT trace to nest under the root. A parent span id that
    # lives in a foreign trace renders as a standalone observation. Only fall
    # back to req.trace_id when no OTel-minted run trace is recorded for the card.
    trace_id = broker.card_trace(req.card_id) or req.trace_id
    if trace_id:
        set_trace_id(trace_id)
    set_card_id(req.card_id)

    async def gen():
        q: asyncio.Queue = asyncio.Queue()

        def run() -> None:
            try:
                for event in stream_answer(req, broker.root_span(req.card_id)):
                    q.put_nowait(event)
            except Exception as exc:  # noqa: BLE001 - surface any failure
                q.put_nowait({"type": "error", "message": str(exc)})

        task = asyncio.create_task(asyncio.to_thread(run))
        while True:
            event = await q.get()
            yield sse_format(event)
            if event.get("type") in ("done", "error"):
                break
        await task

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/events/{job_id}")
async def events(job_id: str) -> StreamingResponse:
    """SSE stream of pipeline events for a job."""
    q = broker.subscribe(job_id)
    if q is None:
        raise HTTPException(status_code=404, detail="Unknown job")

    # Start the pipeline only once the client is subscribed.
    broker.start(job_id)

    async def gen():
        while True:
            try:
                event = await asyncio.to_thread(q.get, True, 30)
            except Exception:
                break
            yield sse_format(event)
            if event.get("step") == "end":
                broker.close(job_id)
                break

    return StreamingResponse(gen(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# Audit stream reads. One canonical file, four views: the audit page's views are
# filters of the same stream, no new storage.
# ---------------------------------------------------------------------------


def _audit():
    """The canonical audit stream for the configured path, with its chain key."""
    settings = get_settings()
    return get_audit_log(settings.audit_path, settings.audit_key)


@app.get("/audit")
def audit_log(
    category: list[str] = Query([]),  # noqa: B008 - FastAPI requires Query() in defaults
    card_id: str | None = None,
    job_id: str | None = None,
    trace_id: str | None = None,
    status: str | None = None,
    since: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict:
    """The raw log view: one filtered page of the canonical audit stream.

    ``category`` repeats, so a read takes a set of categories, not one. With no
    category named the read excludes the ``http.request`` catch-all — the polling
    bulk — matching the audit page's default checkbox set; naming categories
    serves exactly those, so naming only ``http.request`` gets the catch-all and
    naming all of them gets the unfiltered stream.

    Newest first. ``offset`` pages toward older lines and ``total`` is the count
    of all matches, so the page can show prev/next. Each returned line carries
    its full request/response body, which the page expands on the row.
    """
    rows, total = _audit().filter(
        categories=served_categories(category),
        card_id=card_id,
        job_id=job_id,
        trace_id=trace_id,
        status=status,
        since=since,
        limit=limit,
        offset=offset,
    )
    return {"count": len(rows), "total": total, "offset": offset, "lines": rows}


@app.get("/audit/raw")
def audit_raw(
    n: int = 50,
    offset: int = 0,
    category: list[str] = Query([]),  # noqa: B008 - FastAPI requires Query() in defaults
    card_id: str | None = None,
) -> dict:
    """The newest ``n`` matches at ``offset``, newest first — the raw log's tail.

    ``offset`` pages toward older lines; ``total`` is the count of all matches.
    The tail takes the same filters the other views do, so one card's events
    without the ``http.request`` polling lines is the default raw view.
    """
    lines, total = _audit().tail(n, offset, categories=served_categories(category), card_id=card_id)
    return {"count": len(lines), "total": total, "offset": offset, "lines": lines}


@app.get("/audit/events")
def audit_events(card_id: str | None = None, limit: int | None = None, offset: int = 0) -> dict:
    """The milestones view: executive summary, newest first, one page."""
    rows, total = _audit().milestones(card_id, limit, offset)
    return {"count": len(rows), "total": total, "offset": offset, "milestones": rows}


@app.get("/audit/verify")
def audit_verify() -> dict:
    """Verify the hash chain — the tamper check the audit stream exists for."""
    ok, seq = _audit().verify_chain()
    return {"ok": ok, "break_at_seq": seq}

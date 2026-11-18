"""Observability — structured traces to Langfuse over OTLP, fully local.

The audit stream (``audit.py``) is the durable, tamper-evident record. This
module is the ephemeral view of the same work: OpenTelemetry spans shipped over
OTLP to a collector, and Langfuse accepts OTLP directly. Both share one trace id
(the W3C 32-hex id from ``audit.new_trace_id``), so one id ties a raw audit line
to its Langfuse trace.

Tracing is env-gated: spans leave the machine only when all three of
``IV_OTEL_EXPORT_ENDPOINT`` + ``LANGFUSE_PUBLIC_KEY`` + ``LANGFUSE_SECRET_KEY``
are set (see ``config.tracing_enabled``). A shipped demo with no keys emits
nothing, and traces stay on the machine.
"""

from __future__ import annotations

import atexit
import base64
import json
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from insurance_verify.audit import get_root_span_id
from insurance_verify.config import get_settings

# The global provider is configured exactly once. A process that sets it never
# replaces it (OTel refuses a second set_tracer_provider), so it lives until
# process exit; shutdown is registered at that point, not on every request.
_setup_active: bool = False


def setup_observability() -> bool:
    """Enable tracing if the endpoint + both Langfuse keys are configured.

    Returns True if tracing was enabled. Safe to call unconditionally: it no-ops
    when any key or the endpoint is absent, so the package works with tracing off
    (tests, offline, a demo with no keys).
    """
    global _setup_active
    settings = get_settings()
    if not settings.tracing_enabled:
        return False
    if _setup_active:
        return True

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:  # opentelemetry not installed -> tracing disabled
        return False

    # Auth is carried on the exporter. Do NOT set OTEL_EXPORTER_OTLP_HEADERS:
    # an empty-string value makes the exporter drop the Authorization header we
    # pass below, so Langfuse silently rejects every POST (traces never land).
    headers = {
        "Authorization": "Basic "
        + base64.b64encode(
            f"{settings.langfuse_public_key}:{settings.langfuse_secret_key}".encode()
        ).decode()
    }

    provider = TracerProvider(resource=Resource.create({"service.name": "insurance-verify"}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otlp_endpoint, headers=headers))
    )
    trace.set_tracer_provider(provider)
    # The global provider lives until process exit; flush the batch exporter then.
    atexit.register(provider.shutdown)
    _setup_active = True
    return True


def flush_observability() -> None:
    """Force-flush pending spans. Called at the end of a request/job so a
    short-lived process (an eval run) doesn't exit with spans in the batch queue."""
    if not _setup_active:
        return
    try:
        from opentelemetry import trace

        provider = trace.get_tracer_provider()
        force_flush = getattr(provider, "force_flush", None)
        if force_flush is not None:
            force_flush()
    except Exception:  # noqa: BLE001 - flush must never break the run
        pass


def _json_dumps(value: Any) -> str:
    """Serialize an attribute value the way Langfuse's OTel mapper expects.

    ``langfuse.observation.*`` values must be JSON-encodable strings; dicts and
    list-scalars go as their JSON text so Langfuse decodes them back into
    structured input/output, not a bare repr.
    """
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return str(value)


@contextmanager
def trace_span(
    trace_id: str | None,
    name: str,
    parent_span_id: int | None = None,
    **attributes: Any,
) -> Iterator[Any]:
    """Open a span nested under a specific trace id, and yield it.

    OTel generates its own trace id on a new span, so a span opened here would
    land on a trace unrelated to the audit line. This builds a parent span
    context with the given W3C ``trace_id`` (the id ``audit.new_trace_id``
    produced), so the span nests under the SAME trace as the audit line -- one
    id ties the raw JSONL line to its Langfuse trace. The span is a child of that
    context: the audit ``trace_id`` is the trace, the span's own id is new.

    Pass ``parent_span_id`` (the 64-bit id of a recorded span, captured from
    ``span.get_span_context().span_id`` when that span was opened) to nest this
    span under THAT recorded observation. Without it the parent context mints a
    fresh, unrecorded span id, so Langfuse renders the span as a root; with it,
    children collapse into one tree under the recorded parent. A span that has
    already closed can still be the parent -- OTel needs only its id, not a live
    span -- so a later span can nest under an earlier, ended root.

    Langfuse key mapping: ``langfuse.observation.input`` /
    ``langfuse.observation.output`` for I/O, ``langfuse.observation.type``
    (SPAN | GENERATION), ``langfuse.observation.usage_details`` /
    ``langfuse.observation.cost_details`` for a model call, ``level`` +
    ``status_message`` for a failing case, ``langfuse.observation.metadata.<key>``
    for free-form values, ``langfuse.session.id`` / ``langfuse.user.id`` as raw
    strings. No-op when tracing is off (no provider): returns a non-recording
    span, so callers need no branch.
    """
    from opentelemetry import trace

    tracer = trace.get_tracer("insurance-verify")
    parent = None
    if trace_id:
        try:
            tid = int(trace_id, 16)
        except (ValueError, TypeError):
            tid = None
        if tid:
            from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

            # Explicit parent wins; otherwise nest under the run's recorded root
            # span (set by the pipeline via the contextvar) so in-run model calls
            # join the tree; mint a fresh id when there is no root.
            span_id = (
                parent_span_id
                if parent_span_id is not None
                else get_root_span_id() or int(secrets.token_hex(8), 16)
            )
            span_ctx = SpanContext(
                trace_id=tid,
                span_id=span_id,
                is_remote=True,
                trace_flags=TraceFlags(TraceFlags.SAMPLED),
            )
            parent = trace.set_span_in_context(NonRecordingSpan(span_ctx))
    with tracer.start_as_current_span(name, context=parent) as span:
        for key, value in attributes.items():
            if key.startswith("langfuse.observation."):
                span.set_attribute(key, _json_dumps(value))
            else:
                span.set_attribute(key, value)
        yield span


@contextmanager
def root_span(
    name: str,
    tracer: Any | None = None,
    *,
    new_trace: bool = False,
    **attributes: Any,
) -> Iterator[Any]:
    """Open a trace's ROOT span and yield it, so the caller attaches Langfuse I/O.

    Langfuse's OTLP mapper reads ``langfuse.observation.input`` /
    ``langfuse.observation.output`` for the I/O columns. A pipeline stage that has
    no model call is a plain ``SPAN``; a model call sets
    ``langfuse.observation.type`` to ``GENERATION`` with ``usage_details`` /
    ``cost_details``. A failing case is marked ``level``=``ERROR`` with a
    ``status_message``.

    ``attributes`` may be set here (known before the run, e.g. the input) or on
    the yielded span later (e.g. the output once the answer lands). No-op when
    tracing is disabled — returns a null span, so callers need no branch.

    ``new_trace=True`` roots a NEW trace from an empty OTel context, so a job
    that runs outside the request that triggered it (the pipeline runs on a
    background thread) starts its own trace rather than nesting under an
    unrelated request span. Relate such traces with ``langfuse.session.id``.
    """
    from opentelemetry import context as otel_context
    from opentelemetry import trace

    tracer = tracer or trace.get_tracer("insurance-verify")
    assert tracer is not None  # OTel SDK returns a no-op tracer, never None
    parent = otel_context.Context() if new_trace else None
    with tracer.start_as_current_span(name, context=parent) as span:
        for key, value in attributes.items():
            # Only langfuse.observation.* feeds Langfuse's structured I/O parser
            # and needs JSON encoding. All OTHER attributes (notably
            # langfuse.session.id) must be set as RAW strings — JSON-encoding a
            # session id stores '"foo"' with embedded quotes and breaks the
            # downstream exact-value filters/grouping.
            if key.startswith("langfuse.observation."):
                span.set_attribute(key, _json_dumps(value))
            else:
                span.set_attribute(key, value)
        yield span

"""Pipeline event layer: brokers pipeline events to the frontend over SSE."""

from __future__ import annotations

import json
import queue
import threading
import uuid

from insurance_verify.audit import set_card_id, set_trace_id
from insurance_verify.observability import flush_observability
from insurance_verify.pipeline import run_pipeline


class EventBroker:
    """Holds a per-job event queue so the pipeline can stream to the frontend."""

    def __init__(self) -> None:
        self._queues: dict[str, queue.Queue] = {}
        self._images: dict[str, str] = {}
        self._traces: dict[str, tuple[str | None, str | None]] = {}
        # Card -> the recorded root span's 64-bit id, published by the pipeline's
        # 'root' event. A follow-up ask nests its span under that recorded span,
        # so asks join the run's tree, not a flat list.
        self._roots: dict[str, int] = {}
        # Card -> its last run's OTel-minted trace id, captured from the pipeline's
        # 'root' event. A follow-up ask whose request omits the trace id reuses
        # THIS, so its span nests under the run's recorded root in the SAME trace --
        # a child whose parent span id lives in a foreign trace renders standalone.
        # NOTE: this is the OTel-minted trace id, NOT the card+time hash the verify
        # minted; the hash lives as audit.trace_id + the trace's metadata.run_id.
        self._card_traces: dict[str, str] = {}
        self._started: set[str] = set()
        self._lock = threading.Lock()

    def create_job(self, image_path: str, card_id: str | None = None) -> str:
        """Create a job and return its id. The pipeline starts on subscribe.

        Captures the request's trace id (set by the middleware) and the card id,
        so the job thread — which a new ``threading.Thread`` does NOT inherit
        contextvars into — can set them and every span and audit line it writes
        carries the same W3C trace id the request carries.
        """
        from insurance_verify.audit import get_trace_id

        trace_id = get_trace_id()
        job_id = uuid.uuid4().hex
        with self._lock:
            self._queues[job_id] = queue.Queue()
            self._images[job_id] = image_path
            self._traces[job_id] = (trace_id, card_id)
        return job_id

    def start(self, job_id: str) -> None:
        """Start the pipeline for a job (idempotent)."""
        with self._lock:
            if job_id in self._started:
                return
            self._started.add(job_id)
            image_path = self._images.get(job_id)
            trace_id, card_id = self._traces.get(job_id, (None, None))
        if image_path is None:
            return

        def _run() -> None:
            # A new thread starts with an empty context, so re-establish the
            # trace id and card id the request captured.
            set_trace_id(trace_id)
            set_card_id(card_id)
            try:
                summary = run_pipeline(image_path, emit=lambda e: self.emit(job_id, e))
                self.emit(
                    job_id,
                    {"step": "result", "status": "done", "detail": summary.model_dump_json()},
                )
            except Exception as exc:  # noqa: BLE001 - surface any failure to the client
                self.emit(job_id, {"step": "error", "status": "error", "detail": str(exc)})
            finally:
                self.emit(job_id, {"step": "end", "status": "done", "detail": ""})
                flush_observability()

        threading.Thread(target=_run, daemon=True).start()

    def root_span(self, card_id: str | None) -> int | None:
        """The recorded root span id for a card, set by the pipeline's root event."""
        if card_id is None:
            return None
        with self._lock:
            return self._roots.get(card_id)

    def card_trace(self, card_id: str | None) -> str | None:
        """The card's last run OTel-minted trace id, so an ask that omits it nests
        under the run's recorded root in that trace."""
        if card_id is None:
            return None
        with self._lock:
            return self._card_traces.get(card_id)

    def emit(self, job_id: str, event: dict) -> None:
        with self._lock:
            q = self._queues.get(job_id)
            card_id = self._traces.get(job_id, (None, None))[1]
            # The pipeline publishes its root span id through a 'root' event; keep
            # it keyed by card so a later ask can nest under it.
            if event.get("step") == "root" and card_id:
                # The 'root' event detail is JSON {"span_id":…, "trace_id":…} --
                # the recorded root span id AND the OTel-minted trace id the run's
                # root opened on. Keep both keyed by card so a later ask nests under
                # that root in that trace.
                try:
                    payload = json.loads(event["detail"])
                    self._roots[card_id] = int(payload["span_id"])
                    self._card_traces[card_id] = str(payload["trace_id"])
                except (KeyError, ValueError, json.JSONDecodeError):
                    pass
        if q is not None:
            q.put(event)

    def subscribe(self, job_id: str) -> queue.Queue | None:
        with self._lock:
            return self._queues.get(job_id)

    def close(self, job_id: str) -> None:
        with self._lock:
            self._queues.pop(job_id, None)
            self._images.pop(job_id, None)
            self._traces.pop(job_id, None)


broker = EventBroker()


def start_verification(image_path: str) -> str:
    """Convenience: create a job and start the pipeline immediately (tests)."""
    job_id = broker.create_job(image_path)
    broker.start(job_id)
    return job_id


def sse_format(event: dict) -> str:
    """Format an event dict as an SSE frame."""
    return f"data: {json.dumps(event)}\n\n"

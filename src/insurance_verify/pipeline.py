"""Pipeline engine: extract -> validate -> 270 -> 271 -> summary, emitting
progress events via a callback.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from pathlib import Path

from opentelemetry.trace import StatusCode

from insurance_verify.audit import get_audit_log, get_card_id, get_trace_id
from insurance_verify.config import Settings, get_audit_settings, get_settings
from insurance_verify.observability import root_span, trace_span
from insurance_verify.schemas.card import CardFields, ExtractionResult
from insurance_verify.schemas.eligibility import (
    EligibilityRequest270,
    EligibilityResponse271,
    Provider,
    Subscriber,
)
from insurance_verify.schemas.summary import BenefitSummary
from synth.payers import PRACTICE, get_payer

# An event is a dict: {"step": str, "status": str, "detail": str, "elapsed_ms": int}
EventCallback = Callable[[dict], None]

# Stedi requires a member ID of length 2-80; enforce it as a deterministic gate
# before any eligibility request is built or sent, so a score like the
# unreadable card produced never reaches Stedi.
MEMBER_ID_MIN_LEN = 2
MEMBER_ID_MAX_LEN = 80


class CardUnreadableError(Exception):
    """Raised when required fields are missing/unusable, so the pipeline halts
    before building a 270 or calling Stedi."""


def _noop(event: dict) -> None:
    pass


class Pipeline:
    """Runs the verification pipeline, emitting progress events."""

    def __init__(self, emit: EventCallback = _noop):
        self._emit = emit
        self._start = time.monotonic()
        # The recorded root span's 64-bit id and the OTel-minted trace id, captured
        # when the run's root opens. A follow-up ask nests its span under that root
        # in that trace, keyed by card in the broker.
        self._root_span_id: int | None = None
        self._otel_trace_id: str | None = None

    def _event(self, step: str, status: str, detail: str = "") -> None:
        self._emit(
            {
                "step": step,
                "status": status,
                "detail": detail,
                "elapsed_ms": int((time.monotonic() - self._start) * 1000),
            }
        )

    def _record(
        self,
        step: str,
        status: str,
        request: str,
        response: str,
        duration_ms: int,
        level: str | None = None,
        status_message: str | None = None,
    ) -> None:
        """One stage = one span nested under the request's audit trace id, plus one
        ``pipeline.stage`` audit line. Both carry the SAME W3C trace id, so the raw
        line and the Langfuse trace are one trace. A stage with no model call is a
        plain SPAN; its input/output columns are the exact strings the stage saw.

        ``level`` marks a Langfuse observation level (WARNING/ERROR). A scope
        mismatch -- a medical plan run by the dental tool -- is WARNING: the card
        parsed and the 271 returned, so the run is not a failure. Langfuse renders
        WARNING as a yellow badge, ERROR (the hard validate gate) as red.
        """
        settings = get_audit_settings()
        audit = get_audit_log(settings.audit_path, settings.audit_key)
        attrs = {
            "langfuse.observation.type": "SPAN",
            "langfuse.observation.input": request,
            "langfuse.observation.output": response,
            "langfuse.observation.metadata.step": step,
            "langfuse.session.id": get_card_id(),
        }
        if level:
            attrs["langfuse.observation.level"] = level
            if status_message:
                attrs["langfuse.observation.status_message"] = status_message
        # Nest under the CURRENT root span -- the run's pipeline.run root, opened
        # by root_span(new_trace=True) as the current context. trace_span with a
        # null trace_id parents the span to the current context, so the stage joins
        # the run's tree for free (OTel parents a child by the current span, no
        # synthesized/phantom parent needed).
        with trace_span(None, f"pipeline.stage {step}", **attrs) as span:
            if status == "error":
                span.set_status(StatusCode.ERROR, response)
        audit.log(
            "pipeline.stage",
            step,
            status=status,
            duration_ms=duration_ms,
            detail={"step": step},
            request=request,
            response=response,
        )

    def run(self, image_path: str | Path) -> BenefitSummary:
        """Run the full pipeline on a card image and return a benefit summary.

        Each stage writes one ``pipeline.stage`` audit line and one span nested
        under the request's trace id, carrying the exact strings the stage saw as
        its Langfuse input/output columns.
        """
        self._start = time.monotonic()

        # Root span for this card run: a genuine OTel root -- opened on an empty
        # context, so it has NO parent. Langfuse's preview UI flags root-ness from
        # parentObservationId IS NULL, so a null-parented root is the one way to
        # get "Is Root Observation = true". A custom trace id cannot be pinned to a
        # null-parented root (seeding a trace id needs a phantom parent, which is
        # what the #12896 root-flag bug comes from), so the card+time hash the
        # verify mint produced lives as trace metadata, not as the OTel trace id:
        # the audit line -- whose trace_id IS that hash -- ties to this Langfuse
        # trace via audit.trace_id == trace metadata.run_id. Stage and model spans
        # run INSIDE this context, so they nest under the current root for free.
        # The root closes at the run's end. This is the reusable pattern: open the
        # root via root_span(new_trace=True), nest children via trace_span(None,..).
        with root_span(
            "pipeline.run",
            new_trace=True,
            **{
                "langfuse.observation.type": "SPAN",
                "langfuse.observation.input": str(image_path),
                "langfuse.session.id": get_card_id(),
                "langfuse.trace.metadata.run_id": get_trace_id(),
            },
        ) as root:
            ctx = root.get_span_context()
            # The OTel-minted trace id (32-hex) + recorded root span id. A
            # follow-up ask nests under this root in this trace, keyed by card in
            # the broker.
            self._root_span_id = ctx.span_id
            self._otel_trace_id = format(ctx.trace_id, "016x")
            self._event(
                "root",
                "done",
                json.dumps({"span_id": self._root_span_id, "trace_id": self._otel_trace_id}),
            )

            # 1. Extract
            self._event("extract", "started", "Reading card")
            t0 = time.monotonic()
            result = self._extract(image_path)
            self._record(
                "extract",
                "ok",
                str(image_path),
                result.model_dump_json(),
                int((time.monotonic() - t0) * 1000),
            )
            self._event("extract", "done", f"confidence: {result.overall_confidence:.2f}")
            self._event("extract_result", "done", result.model_dump_json())

            # 2. Validate - hard gate: required fields must be present and usable
            # before any request is built or sent. An unreadable card halts here.
            self._event("validate", "started", "Checking fields")
            t0 = time.monotonic()
            validated = self._validate(result)
            fields = self._missing_fields(result)
            doubtful = self._low_confidence_fields(result)
            mismatched = self._registry_failures(result)
            self._record(
                "validate",
                "ok" if validated else "error",
                result.model_dump_json(),
                "Fields OK" if validated else "Needs review",
                int((time.monotonic() - t0) * 1000),
            )
            if not validated:
                raise CardUnreadableError(
                    f"Card unreadable - {self._halt_clause(fields, doubtful, mismatched)}. "
                    "Capture a clearer, well-lit photo of the card. "
                    "No eligibility request was sent."
                )
            # Gate passed: mark validate complete. The UI marks a step done only on
            # its 'done' event, so the success path must emit one -- without it the
            # validate box spins into the next stage. Detail matches the _record
            # response so the row shows 'Fields OK'.
            self._event("validate", "done", "Fields OK")

            # 3. Build 270
            self._event("270", "started", "Building eligibility request")
            t0 = time.monotonic()
            request = self._build_270(result.card)
            self._record(
                "270",
                "ok",
                result.card.model_dump_json(),
                request.model_dump_json(),
                int((time.monotonic() - t0) * 1000),
            )
            self._event("270", "done", f"payer: {request.payer_id or 'unknown'}")

            # 4. Eligibility call
            self._event("eligibility", "started", "Sending for verification")
            t0 = time.monotonic()
            response = self._check_eligibility(request)
            self._record(
                "eligibility",
                "ok",
                request.model_dump_json(),
                response.model_dump_json(),
                int((time.monotonic() - t0) * 1000),
            )
            self._event("eligibility", "done", f"status: {response.status}")

            # 5. Summarize
            self._event("summarize", "started", "Writing benefit summary")
            t0 = time.monotonic()
            summary = self._summarize(response)
            # A medical plan is a scope mismatch, not a failure: the dental tool
            # ran a real 271 against a medical card. Flag the summarize span
            # WARNING (not ERROR) so Langfuse surfaces it without halting the run.
            medical = summary.coverage_type == "Medical"
            self._record(
                "summarize",
                "ok",
                response.model_dump_json(),
                summary.model_dump_json(),
                int((time.monotonic() - t0) * 1000),
                level="WARNING" if medical else None,
                status_message=(
                    "Medical coverage - dental verification out of scope" if medical else None
                ),
            )
            self._event("summarize", "done", "Summary ready")

            self._event("done", "done", "Verification complete")
            return summary

    # Step implementations, selected by tier

    def _extract(self, image_path: str | Path) -> ExtractionResult:
        """mock: read the card's sidecar answer key (no model, no network).
        llm/live: real VLM OCR on the card image.
        """
        if get_settings().extraction_mode == "vlm":
            from insurance_verify.extract.vlm import extract_vlm

            return extract_vlm(image_path)

        p = Path(image_path)
        gt_path = p.with_suffix(".json")
        if gt_path.exists():
            gt = json.loads(gt_path.read_text())
            card = CardFields(
                member_id=gt.get("member_id", ""),
                group_id=gt.get("group_id"),
                payer_id=gt.get("payer_id"),
                subscriber_first=gt.get("subscriber_first"),
                subscriber_last=gt.get("subscriber_last"),
                payer_name=gt.get("payer_name"),
                plan_name=gt.get("plan_name"),
                subscriber_dob=gt.get("subscriber_dob"),
                subscriber_address_line1=gt.get("subscriber_address_line1"),
                subscriber_address_city=gt.get("subscriber_address_city"),
                subscriber_address_state=gt.get("subscriber_address_state"),
                subscriber_address_zip=gt.get("subscriber_address_zip"),
            )
            confidences = {
                k: 0.99 for k in ("member_id", "payer_id", "subscriber_first", "subscriber_last")
            }
            return ExtractionResult(
                card=card,
                confidences=confidences,
                overall_confidence=0.99,
                tier="ocr",
                needs_review=False,
            )

        # No sidecar: deterministic stub fields.
        import hashlib

        try:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            digest = p.name
        seed = int(digest[:8], 16)
        payer_id = ["84103", "AMTAS00425", "62308", "52133", "10134"][seed % 5]
        # The payer's own test member ID, so the stub read passes the gate's
        # member-ID format check for that payer.
        member_id = get_payer(payer_id).stedi_member_id
        card = CardFields(
            member_id=member_id,
            payer_id=payer_id,
            subscriber_first="Demo",
            subscriber_last="Patient",
            payer_name=f"Payer {payer_id}",
        )
        return ExtractionResult(
            card=card,
            confidences={"member_id": 0.9, "payer_id": 0.9},
            overall_confidence=0.9,
            tier="ocr",
            needs_review=False,
        )

    def _missing_fields(self, result: ExtractionResult) -> list[str]:
        """Return the human labels of required fields that failed the gate.
        Empty list means the card is usable."""
        card = result.card
        missing: list[str] = []
        member_ok = bool(card.member_id) and (
            MEMBER_ID_MIN_LEN <= len(card.member_id) <= MEMBER_ID_MAX_LEN
        )
        if not member_ok:
            missing.append("member ID")
        if not card.payer_id:
            missing.append("payer")
        return missing

    def _low_confidence_fields(self, result: ExtractionResult) -> list[tuple[str, float | None]]:
        """Required fields a model read that the model itself doubts: (label,
        self-confidence) for each present member ID / payer ID whose per-field
        self-confidence is below IV_FIELD_CONFIDENCE_MIN. Fails closed: a field
        with no confidence reported counts as doubted (confidence None).

        Per field, not an average: a thumb over the member ID still leaves six
        clear fields, and the card-level mean stays high while the one field
        that routes the 270 is a guess. The format check can't catch it either
        -- an invented ID can be perfectly well-formed. Only model reads are
        checked; the mock tier reads the answer key and reports no confidence.
        """
        if result.tier != "vlm":
            return []
        # Settings() rather than get_settings(): the gate needs no API keys, so a
        # missing key must not turn into an error here (see get_audit_settings).
        floor = Settings().field_confidence_min
        doubtful: list[tuple[str, float | None]] = []
        for field_name, label in (("member_id", "member ID"), ("payer_id", "payer")):
            if not getattr(result.card, field_name):
                continue  # already reported missing by _missing_fields
            conf = result.self_confidence.get(field_name)
            if conf is None or conf < floor:
                doubtful.append((label, conf))
        return doubtful

    def _registry_failures(self, result: ExtractionResult) -> list[str]:
        """Deterministic checks against the payer registry, for every read:

        - the payer ID must be a known payer. An unknown one has no route: the
          270 would otherwise go out with the Stedi client's fallback payer;
        - the member ID must match that payer's member-ID format.

        These catch a confident misread of a field that IS readable -- a "U"
        read as "5", an extra digit -- which the confidence floor can't: the
        model is sure of the wrong value. The registry is the demo's payers
        (synth/payers.py); a deployment checks against the clearinghouse's
        payer directory. Returns halt-message clauses; a missing field is
        skipped, _missing_fields already names it. The member ID itself is not
        echoed: it is PHI on a real card.
        """
        card = result.card
        if not card.payer_id:
            return []
        payer = get_payer(card.payer_id)
        if payer is None:
            return [f"the payer ID {card.payer_id} is not a known payer"]
        member_ok = card.member_id and MEMBER_ID_MIN_LEN <= len(card.member_id) <= MEMBER_ID_MAX_LEN
        if (
            member_ok
            and payer.member_format
            and not re.fullmatch(payer.member_format, card.member_id)
        ):
            return [f"the member ID does not match {payer.name}'s member ID format"]
        return []

    @staticmethod
    def _halt_clause(
        missing: list[str],
        doubtful: list[tuple[str, float | None]],
        mismatched: list[str] | None = None,
    ) -> str:
        """The reason part of the halt message, naming each failed field."""
        floor = Settings().field_confidence_min
        parts = [f"the {' and '.join(missing)} could not be read"] if missing else []
        for label, conf in doubtful:
            seen = "no confidence reported" if conf is None else f"confidence {conf:.2f}"
            parts.append(f"the {label} could not be read confidently ({seen}, minimum {floor:.2f})")
        parts.extend(mismatched or [])
        return " and ".join(parts)

    def _validate(self, result: ExtractionResult) -> bool:
        """Deterministic gate, run before any request is built or sent:

        - member ID present and 2-80 characters, payer ID present -- the
          constraint Stedi enforces;
        - for a model read, the model's own confidence in the member ID and the
          payer ID each at least IV_FIELD_CONFIDENCE_MIN (_low_confidence_fields);
        - a known payer ID, and a member ID in that payer's format
          (_registry_failures).

        An unusable, doubted or misread card halts here instead of reaching
        eligibility.
        """
        ok = not (
            self._missing_fields(result)
            or self._low_confidence_fields(result)
            or self._registry_failures(result)
        )
        result.needs_review = not ok
        return ok

    def _build_270(self, card: CardFields) -> EligibilityRequest270:
        payer = get_payer(card.payer_id) if card.payer_id else None
        return EligibilityRequest270(
            payer_id=card.payer_id,
            payer_name=card.payer_name,
            # Stedi routing: test mode uses "STEDI".
            trading_partner_id=payer.stedi_payer_id if payer else None,
            provider=Provider(
                npi=PRACTICE.npi,
                organization_name=PRACTICE.organization_name,
            ),
            subscriber=Subscriber(
                member_id=card.member_id,
                first_name=card.subscriber_first,
                last_name=card.subscriber_last,
                dob=card.subscriber_dob,
                address_line1=card.subscriber_address_line1,
                address_city=card.subscriber_address_city,
                address_state=card.subscriber_address_state,
                address_zip=card.subscriber_address_zip,
            ),
        )

    def _check_eligibility(self, request: EligibilityRequest270) -> EligibilityResponse271:
        """Real Stedi 270/271 call, or the deterministic mock for tests."""
        if get_settings().eligibility_mode == "stedi":
            from insurance_verify.eligibility.stedi import check_eligibility

            return check_eligibility(request)
        from insurance_verify.eligibility.mock import check_eligibility

        return check_eligibility(request)

    def _summarize(self, response: EligibilityResponse271) -> BenefitSummary:
        from insurance_verify.summarize.basic import summarize

        return summarize(response)


def run_pipeline(image_path: str | Path, emit: EventCallback = _noop) -> BenefitSummary:
    """Convenience wrapper: run the pipeline on an image, emitting events."""
    return Pipeline(emit=emit).run(image_path)

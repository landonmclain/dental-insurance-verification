"""Tests for the pipeline engine."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from insurance_verify.pipeline import (
    CardUnreadableError,
    Pipeline,
    run_pipeline,
)
from insurance_verify.schemas.card import CardFields, ExtractionResult
from insurance_verify.schemas.eligibility import (
    EligibilityRequest270,
    EligibilityResponse271,
    Subscriber,
)
from insurance_verify.schemas.summary import BenefitSummary


def _make_gt(tmp_path: Path, member_id: str = "123456789", payer_id: str = "AMTAS00425") -> Path:
    """Write a synthetic ground-truth sidecar and return the PNG path."""
    gt = {
        "member_id": member_id,
        "group_id": "5121024",
        "payer_id": payer_id,
        "subscriber_first": "Jane",
        "subscriber_last": "Doe",
        "payer_name": "Ameritas",
        "plan_name": "DENTAL PLAN PLUS",
    }
    png = tmp_path / "card.png"
    png.write_bytes(b"fake-png-bytes")
    (tmp_path / "card.json").write_text(json.dumps(gt))
    return png


def test_run_emits_events_in_order(tmp_path: Path):
    png = _make_gt(tmp_path)
    events: list[dict] = []
    run_pipeline(png, emit=events.append)

    steps = [e["step"] for e in events]
    # The run opens by recording its OTel trace + root span, so 'root' is first;
    # each stage then emits started + done, so expect pairs in order.
    assert steps[0] == "root"
    assert "validate" in steps
    assert "270" in steps
    assert "eligibility" in steps
    assert "summarize" in steps
    assert steps[-1] == "done"
    # Order is preserved (dedupe the started/done pairs).
    order = []
    for s in steps:
        if s != "done" and (not order or order[-1] != s):
            order.append(s)
    assert order == [
        "root",
        "extract",
        "extract_result",
        "validate",
        "270",
        "eligibility",
        "summarize",
    ]


def test_run_returns_benefit_summary(tmp_path: Path):
    png = _make_gt(tmp_path)
    summary = run_pipeline(png)
    assert isinstance(summary, BenefitSummary)
    assert summary.eligibility_status in ("active", "inactive")
    assert summary.benefits


def test_extract_reads_ground_truth_sidecar(tmp_path: Path):
    png = _make_gt(tmp_path, member_id="999888777", payer_id="AMTAS00425")
    result = Pipeline()._extract(png)
    assert result.card.member_id == "999888777"
    assert result.card.payer_id == "AMTAS00425"
    assert result.card.subscriber_first == "Jane"
    assert result.overall_confidence == 0.99
    assert result.tier == "ocr"


def test_extract_falls_back_without_sidecar(tmp_path: Path):
    png = tmp_path / "upload.png"
    png.write_bytes(b"some-image-bytes")
    result = Pipeline()._extract(png)
    # Fallback produces a plausible member id and a known payer.
    assert result.card.member_id
    assert result.card.payer_id in ("84103", "AMTAS00425", "62308", "52133", "10134")
    assert result.overall_confidence == 0.9


def test_validate_ok_for_valid_card():
    result = ExtractionResult(
        card=CardFields(member_id="123", payer_id="AMTAS00425"),
        overall_confidence=0.9,
    )
    assert Pipeline()._validate(result) is True
    assert result.needs_review is False


def test_validate_fails_without_member_id():
    result = ExtractionResult(
        card=CardFields(member_id="", payer_id="AMTAS00425"),
        overall_confidence=0.9,
    )
    assert Pipeline()._validate(result) is False
    assert result.needs_review is True


def test_validate_fails_without_payer_id():
    result = ExtractionResult(
        card=CardFields(member_id="123", payer_id=None),
        overall_confidence=0.9,
    )
    assert Pipeline()._validate(result) is False
    assert result.needs_review is True


def test_build_270_from_card():
    card = CardFields(
        member_id="123",
        payer_id="AMTAS00425",
        payer_name="Ameritas",
        subscriber_first="Jane",
        subscriber_last="Doe",
    )
    req = Pipeline()._build_270(card)
    assert isinstance(req, EligibilityRequest270)
    assert req.payer_id == "AMTAS00425"
    assert req.subscriber.member_id == "123"
    assert req.subscriber.first_name == "Jane"


def test_check_eligibility_returns_response():
    req = EligibilityRequest270(
        payer_id="AMTAS00425",
        subscriber=Subscriber(member_id="123456789"),
    )
    resp = Pipeline()._check_eligibility(req)
    assert resp.status in ("active", "inactive")
    assert resp.benefits


def test_run_halts_on_unreadable_card_before_stedi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """An unreadable card (empty member ID) halts in validate and never reaches
    the eligibility call — the gate that the Stedi 400 exposed."""
    png = _make_gt(tmp_path)
    calls = []

    def fake_stedi(request):
        calls.append(request)
        return EligibilityResponse271(
            trace_number="X",
            subscriber=request.subscriber,
            status="active",
            benefits=[],
            raw="{}",
            x12="",
        )

    monkeypatch.setenv("IV_MODE", "live")
    monkeypatch.setattr("insurance_verify.eligibility.stedi.check_eligibility", fake_stedi)

    # Force the gate: sidecar has a member id, so overwrite extraction with an
    # empty member id (the unreadable-card shape).
    def _extract(self, image_path):
        return ExtractionResult(
            card=CardFields(member_id="", payer_id="AMTAS00425"),
            overall_confidence=0.125,
            tier="vlm",
        )

    monkeypatch.setattr(Pipeline, "_extract", _extract)

    with pytest.raises(CardUnreadableError):
        Pipeline().run(png)
    assert calls == [], "the gate must halt before Stedi is called"


def test_halts_message_names_member_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """When only the member ID fails, the halt message names it - not 'payer'."""
    png = _make_gt(tmp_path)
    monkeypatch.setenv("IV_MODE", "live")

    def _extract(self, image_path):
        return ExtractionResult(
            card=CardFields(member_id="", payer_id="AMTAS00425"),
            overall_confidence=0.125,
            tier="vlm",
        )

    monkeypatch.setattr(Pipeline, "_extract", _extract)
    with pytest.raises(CardUnreadableError) as exc:
        Pipeline().run(png)
    msg = str(exc.value)
    assert "member ID" in msg
    assert "payer" not in msg  # payer was read fine -> not named


def test_halts_message_names_payer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """When only the payer fails, the halt message names it - not 'member ID'."""
    png = _make_gt(tmp_path)
    monkeypatch.setenv("IV_MODE", "live")

    def _extract(self, image_path):
        return ExtractionResult(
            card=CardFields(member_id="123456789", payer_id=None),
            overall_confidence=0.125,
            tier="vlm",
        )

    monkeypatch.setattr(Pipeline, "_extract", _extract)
    with pytest.raises(CardUnreadableError) as exc:
        Pipeline().run(png)
    msg = str(exc.value)
    assert "payer" in msg
    assert "member ID" not in msg


def test_halts_message_names_both_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """When both fail, the halt message names both."""
    png = _make_gt(tmp_path)
    monkeypatch.setenv("IV_MODE", "live")

    def _extract(self, image_path):
        return ExtractionResult(
            card=CardFields(member_id="", payer_id=None),
            overall_confidence=0.125,
            tier="vlm",
        )

    monkeypatch.setattr(Pipeline, "_extract", _extract)
    with pytest.raises(CardUnreadableError) as exc:
        Pipeline().run(png)
    msg = str(exc.value)
    assert "member ID" in msg
    assert "payer" in msg


def test_validate_rejects_too_short_member_id():
    """A 1-char member id violates Stedi's 2-80 length constraint."""
    result = ExtractionResult(
        card=CardFields(member_id="1", payer_id="AMTAS00425"),
        overall_confidence=0.9,
    )
    assert Pipeline()._validate(result) is False
    assert result.needs_review is True


def test_summarize_returns_summary():
    req = EligibilityRequest270(subscriber=Subscriber(member_id="123"))
    resp = Pipeline()._check_eligibility(req)
    summary = Pipeline()._summarize(resp)
    assert isinstance(summary, BenefitSummary)
    assert summary.headline


class _FakeSpan:
    """Stand-in for the OTel span a stage opens; records nothing, just needs to
    absorb the set_status/set_attribute calls the pipeline makes."""

    def set_status(self, *a, **k):
        pass

    def set_attribute(self, *a, **k):
        pass


def _record_spans(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    """Swap pipeline's trace_span for a recorder, so tests read the Langfuse
    level a stage span is marked with, with no tracer provider. Returns the list
    of (span_name, attributes) the run opened."""
    from contextlib import contextmanager

    opened: list[tuple[str, dict]] = []

    @contextmanager
    def fake(trace_id, name, parent_span_id=None, **attrs):
        opened.append((name, attrs))
        yield _FakeSpan()

    monkeypatch.setattr("insurance_verify.pipeline.trace_span", fake)
    return opened


def test_medical_card_marks_summarize_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A medical plan run by the dental tool is a scope mismatch, not a failure.
    The 271 for payer 61101 is medical, so the summarize span is flagged WARNING
    with a dental-out-of-scope status message."""
    png = _make_gt(tmp_path, member_id="HUMANA123", payer_id="61101")
    spans = _record_spans(monkeypatch)
    Pipeline().run(png)

    stage = next((a for n, a in spans if n == "pipeline.stage summarize"), None)
    assert stage is not None, "the summarize stage span must be recorded"
    assert stage["langfuse.observation.level"] == "WARNING"
    msg = stage["langfuse.observation.status_message"]
    assert "dental" in msg.lower()


def test_dental_card_summarize_has_no_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A dental plan is in scope, so the summarize span carries no WARNING level."""
    png = _make_gt(tmp_path, member_id="007007007", payer_id="AMTAS00425")
    spans = _record_spans(monkeypatch)
    Pipeline().run(png)

    stage = next((a for n, a in spans if n == "pipeline.stage summarize"), None)
    assert "langfuse.observation.level" not in stage

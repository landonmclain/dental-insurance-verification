from pathlib import Path

import insurance_verify.ask as ask
import insurance_verify.openai_compat as openai_compat
from insurance_verify.ask import build_context
from insurance_verify.benefits import parse_271

FIXTURES = Path(__file__).parent / "fixtures"


def test_build_context_includes_payer_info():
    raw = (FIXTURES / "271_ameritas.json").read_text()
    cat = parse_271(raw)
    ctx = build_context(cat, raw, "Ameritas")
    assert "PAYER: Ameritas" in ctx
    assert "ELIGIBILITY STATUS: active" in ctx
    assert "PAYER ID: AMTAS00425" in ctx
    assert "8004875553" in ctx  # payer phone from the 271
    assert "GROUP@AMERITAS.COM" in ctx


def test_build_context_includes_subscriber_provider_and_card():
    raw = (FIXTURES / "271_ameritas.json").read_text()
    cat = parse_271(raw)
    card = {
        "payer_name": "Ameritas",
        "plan_name": "DENTAL PLAN PLUS",
        "group_id": "5121024",
        "member_id": "007007007",
        "subscriber_first": "FALCON",
        "subscriber_last": "DENT",
    }
    ctx = build_context(cat, raw, "Ameritas", card)
    # Subscriber echoed in the 271
    assert "SUBSCRIBER: FALCON DENT" in ctx
    assert "member 007007007" in ctx
    assert "DOB 1985-06-07" in ctx
    assert "gender FEMALE" in ctx
    assert "987 SOARING EAGLE LANE" in ctx
    # Provider from the 271
    assert "PROVIDER: NPI 1999999984" in ctx
    assert "type PROVIDER" in ctx
    # Card fields from OCR extraction
    assert "CARD: payer Ameritas" in ctx
    assert "group 5121024" in ctx


def test_build_context_without_payer_name():
    raw = (FIXTURES / "271_ameritas.json").read_text()
    cat = parse_271(raw)
    ctx = build_context(cat, raw)
    assert "PAYER: Unknown" in ctx
    assert "ELIGIBILITY STATUS: active" in ctx


def _collect(gen):
    """Consume a token generator, returning (tokens, usage) from StopIteration."""
    tokens = []
    while True:
        try:
            tokens.append(next(gen))
        except StopIteration as stop:
            return tokens, stop.value


def _fake_urlopen(lines: list[bytes]):
    """A urlopen stand-in: a context manager whose iteration yields SSE lines."""

    class Resp:
        def __enter__(self):
            return iter(lines)

        def __exit__(self, *exc):
            return False

    return lambda req, timeout=None: Resp()


def test_stream_survives_usage_chunk_with_empty_choices(monkeypatch):
    """Regression: the include_usage final chunk carries empty choices, which
    used to raise IndexError -- the ask drawer's "list index out of range".
    Streaming must finish with the tokens and the usage, not an error."""
    lines = [
        b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n',
        b'data: {"choices":[{"delta":{"content":" there"}}]}\n',
        b'data: {"choices":[],"usage":'
        b'{"prompt_tokens":10,"completion_tokens":2,"total_tokens":12}}\n',
        b"data: [DONE]\n",
    ]
    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", _fake_urlopen(lines))
    messages = [{"role": "user", "content": "hi"}]
    tokens, usage = _collect(ask._stream_openai_completions("https://x/v1", messages, "m", "k"))
    assert tokens == ["Hi", " there"]
    assert usage["total_tokens"] == 12


def test_stream_usage_only_chunk_yields_no_tokens(monkeypatch):
    lines = [
        b'data: {"choices":[],"usage":'
        b'{"prompt_tokens":3,"completion_tokens":0,"total_tokens":3}}\n',
        b"data: [DONE]\n",
    ]
    monkeypatch.setattr(openai_compat.urllib.request, "urlopen", _fake_urlopen(lines))
    tokens, usage = _collect(ask._stream_openai_completions("https://x/v1", [], "m", "k"))
    assert tokens == []
    assert usage["prompt_tokens"] == 3

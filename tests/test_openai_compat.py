"""Tests for the shared chat-completions POST (openai_compat.open_chat).

urlopen is faked: no network. Pins the temperature fallback that lets models
which only accept the default temperature (OpenAI's gpt-6-luna) run OCR and chat.
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

import insurance_verify.openai_compat as oc


def _http_error(message: str, code: int = 400) -> urllib.error.HTTPError:
    body = json.dumps({"error": {"message": message}}).encode()
    return urllib.error.HTTPError("https://x", code, "Bad Request", {}, io.BytesIO(body))


def _fake_urlopen(responses: list, sent: list[dict]):
    """Return each response in turn (raising it if it is an exception),
    recording the JSON payload of every request."""

    def urlopen(req, timeout=None):
        sent.append(json.loads(req.data))
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    return urlopen


def test_sends_temperature_when_accepted(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(oc.urllib.request, "urlopen", _fake_urlopen(["ok"], sent))
    assert oc.open_chat("https://x", {"model": "m", "temperature": 0}, "k") == "ok"
    assert sent == [{"model": "m", "temperature": 0}]


def test_retries_without_temperature_when_rejected(monkeypatch):
    sent: list[dict] = []
    rejected = _http_error(
        "Unsupported value: 'temperature' does not support 0 with this model. "
        "Only the default (1) value is supported."
    )
    monkeypatch.setattr(oc.urllib.request, "urlopen", _fake_urlopen([rejected, "ok"], sent))
    assert oc.open_chat("https://x", {"model": "gpt-6-luna", "temperature": 0}, "k") == "ok"
    assert sent == [{"model": "gpt-6-luna", "temperature": 0}, {"model": "gpt-6-luna"}]


def test_other_400_is_raised_not_retried(monkeypatch):
    sent: list[dict] = []
    bad = _http_error("Invalid image data")
    monkeypatch.setattr(oc.urllib.request, "urlopen", _fake_urlopen([bad, "ok"], sent))
    with pytest.raises(urllib.error.HTTPError):
        oc.open_chat("https://x", {"model": "m", "temperature": 0}, "k")
    assert len(sent) == 1


def test_non_400_is_raised(monkeypatch):
    sent: list[dict] = []
    err = _http_error("temperature overload", code=500)
    monkeypatch.setattr(oc.urllib.request, "urlopen", _fake_urlopen([err], sent))
    with pytest.raises(urllib.error.HTTPError):
        oc.open_chat("https://x", {"model": "m", "temperature": 0}, "k")

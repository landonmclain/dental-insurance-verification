"""Tests for the FastAPI app (api.py): health, verify, events, 404, request audit."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from insurance_verify.api import app

client = TestClient(app)


def _audit_lines(path: Path) -> list[dict]:
    """Parsed audit lines, reading the stream the app wrote during this test."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _http_lines(path: Path) -> list[dict]:
    """The middleware's http.request lines only."""
    return [line for line in _audit_lines(path) if line["category"] == "http.request"]


def test_health():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_verify_returns_job_id():
    resp = client.post("/verify", json={"card_id": "card_0000"})
    assert resp.status_code == 200
    body = resp.json()
    assert "job_id" in body
    assert body["job_id"]


def test_verify_rejects_unknown_card():
    resp = client.post("/verify", json={"card_id": "card_9999"})
    assert resp.status_code == 404


def test_verify_rejects_bad_card_id():
    resp = client.post("/verify", json={"card_id": "../../etc/passwd"})
    assert resp.status_code == 404


def test_events_streams_result_and_end():
    # Start a verification, then read its SSE stream.
    up = client.post("/verify", json={"card_id": "card_0000"})
    job_id = up.json()["job_id"]

    with client.stream("GET", f"/events/{job_id}") as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")

        steps = []
        result_detail = None
        for line in resp.iter_lines():
            if line and line.startswith("data: "):
                ev = json.loads(line[6:])
                steps.append(ev["step"])
                if ev["step"] == "result":
                    result_detail = ev["detail"]
                if ev["step"] == "end":
                    break

    assert "result" in steps
    assert steps[-1] == "end"
    assert result_detail is not None
    summary = json.loads(result_detail)
    assert summary["eligibility_status"] in ("active", "inactive")


def test_events_unknown_job_404():
    resp = client.get("/events/does-not-exist")
    assert resp.status_code == 404


def test_request_logged_as_http_request(tmp_path, monkeypatch):
    # Redirect the stream to tmp_path so tests never append to the demo's log.
    monkeypatch.setenv("IV_AUDIT_PATH", str(tmp_path / "audit.jsonl"))
    resp = client.get("/health")
    assert resp.status_code == 200
    http_lines = _http_lines(tmp_path / "audit.jsonl")
    assert len(http_lines) == 1
    line = http_lines[0]
    assert line["action"] == "GET /health"
    assert line["status"] == "ok"
    assert line["detail"] == {"path": "/health", "status_code": 200}
    assert isinstance(line["duration_ms"], int)
    # The echoed header and the recorded line name the same trace.
    assert line["trace_id"] == resp.headers["X-Trace-Id"]


def test_request_logs_refused_for_404(tmp_path, monkeypatch):
    monkeypatch.setenv("IV_AUDIT_PATH", str(tmp_path / "audit.jsonl"))
    resp = client.post("/verify", json={"card_id": "card_9999"})
    assert resp.status_code == 404
    http_lines = _http_lines(tmp_path / "audit.jsonl")
    assert len(http_lines) == 1
    assert http_lines[0]["status"] == "refused"
    assert http_lines[0]["detail"]["status_code"] == 404
    assert http_lines[0]["action"] == "POST /verify"

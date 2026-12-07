"""The one POST to an OpenAI-compatible chat-completions endpoint.

OCR (extract/vlm.py) and the Q&A chat (ask.py) both ask for ``temperature: 0`` so
a read is repeatable. Some models refuse any temperature but the default:
OpenAI's ``gpt-6-luna`` answers 400 "Unsupported value: 'temperature' does not
support 0 with this model". Rather than keep a per-model list, the request is
retried once without the temperature when the server rejects it, so models that
accept 0 stay deterministic and the ones that don't still work.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from http.client import HTTPResponse


def _request(endpoint: str, payload: dict, api_key: str) -> urllib.request.Request:
    return urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )


def open_chat(endpoint: str, payload: dict, api_key: str, timeout: float = 120) -> HTTPResponse:
    """POST ``payload`` and return the open response (use it as a context manager).

    A 400 that names ``temperature`` is retried once with the temperature
    removed; any other error is raised unchanged.
    """
    try:
        return urllib.request.urlopen(_request(endpoint, payload, api_key), timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code != 400 or "temperature" not in payload:
            raise
        if "temperature" not in exc.read().decode(errors="replace"):
            raise
    retry = {k: v for k, v in payload.items() if k != "temperature"}
    return urllib.request.urlopen(_request(endpoint, retry, api_key), timeout=timeout)

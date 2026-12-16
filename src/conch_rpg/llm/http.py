"""Shared HTTP plumbing for providers: no redirects, no proxy env, capped bodies."""

from __future__ import annotations

from typing import Any

import httpx

from conch_rpg.llm.base import LLMError

MAX_RESPONSE_BYTES = 1024 * 1024


def make_client(timeout: float, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)),
        follow_redirects=False,
        trust_env=False,
        transport=transport,
    )


def post_json(
    client: httpx.Client, url: str, body: dict[str, Any], headers: dict[str, str] | None = None
) -> dict[str, Any]:
    try:
        response = client.post(url, json=body, headers=headers or {})
    except httpx.TimeoutException as exc:
        raise LLMError("timeout") from exc
    except httpx.HTTPError as exc:
        raise LLMError("unavailable", type(exc).__name__) from exc
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise LLMError("bad_response", "response too large")
    status = response.status_code
    if status in (401, 403):
        raise LLMError("auth", f"HTTP {status}")
    if status == 429:
        raise LLMError("rate_limited", "HTTP 429")
    if status in (400, 404, 422):
        raise LLMError("refused", f"HTTP {status}")
    if status >= 300:
        raise LLMError("unavailable", f"HTTP {status}")
    try:
        data = response.json()
    except ValueError as exc:
        raise LLMError("bad_response", "not JSON") from exc
    if not isinstance(data, dict):
        raise LLMError("bad_response", "not an object")
    return data


def optional_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None

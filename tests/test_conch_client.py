"""The HTTP client speaks Conch's REST contract exactly."""

from __future__ import annotations

import json

import httpx
import pytest

from conch_rpg.conch.client import ConchError, HttpConchClient, drain

MSG = {
    "schema": "conch.message.v2",
    "id": 5,
    "channel_id": 1,
    "author_id": 2,
    "created_at": "2026-12-15T20:00:00.123Z",
    "body": "hello",
    "some_future_field": True,
}


def client(handler: httpx.MockTransport) -> HttpConchClient:
    return HttpConchClient("http://conch.test", "conch_secret", transport=handler)


def test_list_messages_request_shape() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"messages": [MSG], "next_after": 0})

    messages, next_after = client(httpx.MockTransport(handler)).list_messages("dm room", 4)
    req = seen[0]
    assert req.method == "GET"
    assert req.url.raw_path.split(b"?")[0] == b"/v2/channels/dm%20room/messages"
    assert dict(req.url.params) == {"after": "4", "limit": "100", "order": "asc"}
    assert req.headers["Authorization"] == "Bearer conch_secret"
    assert messages[0].id == 5 and messages[0].body == "hello" and next_after == 0


def test_post_message_thread_reply() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert json.loads(request.content) == {"body": "hi", "thread_root_id": 3}
        return httpx.Response(201, json={"message": {**MSG, "thread_root_id": 3}})

    m = client(httpx.MockTransport(handler)).post_message("c", "hi", thread_root_id=3)
    assert m.thread_root_id == 3


def test_errors_carry_code_and_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429, json={"code": "rate_limited", "message": "slow"}, headers={"Retry-After": "7"}
        )

    with pytest.raises(ConchError) as err:
        client(httpx.MockTransport(handler)).whoami()
    assert err.value.status == 429 and err.value.code == "rate_limited"
    assert err.value.retry_after == 7
    assert "conch_secret" not in str(err.value)


def test_redirects_are_not_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://evil.test/steal"})

    with pytest.raises(ConchError) as err:
        client(httpx.MockTransport(handler)).whoami()
    assert err.value.status == 302


def test_malformed_response_is_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"messages": [{"id": "not-a-number"}]})

    with pytest.raises(ConchError) as err:
        client(httpx.MockTransport(handler)).list_messages("c", 0)
    assert err.value.code == "bad_response"


def test_drain_follows_next_after_and_rejects_non_advancing() -> None:
    pages = {0: ([{**MSG, "id": 1}], 1), 1: ([{**MSG, "id": 2}], 0)}

    def handler(request: httpx.Request) -> httpx.Response:
        page, nxt = pages[int(request.url.params["after"])]
        return httpx.Response(200, json={"messages": page, "next_after": nxt})

    assert [m.id for m in drain(client(httpx.MockTransport(handler)), "c", 0)] == [1, 2]

    def stuck(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"messages": [], "next_after": 3})

    with pytest.raises(ConchError):
        drain(client(httpx.MockTransport(stuck)), "c", 5)

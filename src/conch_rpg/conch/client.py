"""Conch REST client: an ordinary API client holding an issued agent credential.

conch-rpg uses only these routes, all gated by Conch's manifest (D10):

  GET  /v1/whoami                              who the credential is
  GET  /v2/channels/{channel}/messages         messages.read + read
  POST /v2/channels/{channel}/messages         messages.post + post
  GET  /v1/channels/{channel}/members          membership (who can read here)

It never calls admin, approval, file or credential routes.
"""

from __future__ import annotations

from typing import Any, Protocol
from urllib.parse import quote

import httpx

from conch_rpg import __version__
from conch_rpg.conch.models import Member, Message, Principal, WireError

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
PAGE_LIMIT = 100  # Conch's maximum page size


class ConchError(Exception):
    """A refusal or failure talking to Conch. Never carries a token or body text."""

    def __init__(
        self, status: int, code: str, message: str = "", retry_after: float | None = None
    ) -> None:
        super().__init__(f"conch {status} {code}: {message}".rstrip(": "))
        self.status = status
        self.code = code
        self.retry_after = retry_after


class ConchAPI(Protocol):
    def whoami(self) -> Principal: ...

    def list_messages(
        self, channel: str, after: int, limit: int = PAGE_LIMIT
    ) -> tuple[list[Message], int]:
        """Messages with id > after, oldest first, and the next cursor (0 = no more)."""
        ...

    def recent_messages(self, channel: str, limit: int) -> list[Message]:
        """The newest `limit` messages, returned oldest first."""
        ...

    def post_message(self, channel: str, body: str, thread_root_id: int = 0) -> Message: ...

    def members(self, channel: str) -> list[Member]: ...


def drain(api: ConchAPI, channel: str, after: int) -> list[Message]:
    """Every message after the cursor, following next_after until exhausted."""
    out: list[Message] = []
    cursor = after
    while True:
        page, next_after = api.list_messages(channel, cursor)
        out.extend(page)
        if not next_after:
            return out
        if next_after <= cursor:
            raise ConchError(0, "non_advancing_cursor", f"next_after {next_after} <= {cursor}")
        cursor = next_after


class HttpConchClient:
    def __init__(
        self,
        server: str,
        token: str,
        *,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._http = httpx.Client(
            base_url=server,
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": f"conch-rpg/{__version__}",
                "Accept": "application/json",
            },
            timeout=timeout,
            follow_redirects=False,  # never carry the credential to another host
            trust_env=False,  # ignore proxy environment variables
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        expect: int = 200,
    ) -> Any:
        try:
            response = self._http.request(method, path, params=params, json=json)
        except httpx.TimeoutException as exc:
            raise ConchError(0, "timeout", "request to conchd timed out") from exc
        except httpx.HTTPError as exc:
            raise ConchError(0, "unavailable", type(exc).__name__) from exc
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise ConchError(response.status_code, "response_too_large")
        if response.status_code != expect:
            code, message, retry = "http_error", "", None
            try:
                err = response.json()
                if isinstance(err, dict):
                    code = str(err.get("code") or code)
                    message = str(err.get("message") or "")[:200]
                    if isinstance(err.get("retry_after_seconds"), int):
                        retry = float(err["retry_after_seconds"])
            except ValueError:
                pass
            header = response.headers.get("Retry-After")
            if retry is None and header and header.isdigit():
                retry = float(header)
            raise ConchError(response.status_code, code, message, retry)
        try:
            return response.json()
        except ValueError as exc:
            raise ConchError(response.status_code, "bad_response", "not JSON") from exc

    @staticmethod
    def _channel(channel: str) -> str:
        return quote(channel, safe="")

    def whoami(self) -> Principal:
        try:
            return Principal.from_wire(self._request("GET", "/v1/whoami"))
        except WireError as exc:
            raise ConchError(200, "bad_response", str(exc)) from exc

    def list_messages(
        self, channel: str, after: int, limit: int = PAGE_LIMIT
    ) -> tuple[list[Message], int]:
        data = self._request(
            "GET",
            f"/v2/channels/{self._channel(channel)}/messages",
            params={"after": after, "limit": limit, "order": "asc"},
        )
        return self._page(data)

    def recent_messages(self, channel: str, limit: int) -> list[Message]:
        if limit <= 0:
            limit = 1  # still learn the newest id for the cursor
        data = self._request(
            "GET",
            f"/v2/channels/{self._channel(channel)}/messages",
            params={"limit": min(limit, PAGE_LIMIT), "order": "desc"},
        )
        messages, _ = self._page(data)
        return sorted(messages, key=lambda m: m.id)

    @staticmethod
    def _page(data: Any) -> tuple[list[Message], int]:
        try:
            if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
                raise WireError("messages: expected list")
            messages = [Message.from_wire(m) for m in data["messages"]]
            next_after = data.get("next_after", 0) or 0
            if not isinstance(next_after, int):
                raise WireError("next_after: expected integer")
        except WireError as exc:
            raise ConchError(200, "bad_response", str(exc)) from exc
        return messages, next_after

    def post_message(self, channel: str, body: str, thread_root_id: int = 0) -> Message:
        payload: dict[str, Any] = {"body": body}
        if thread_root_id:
            payload["thread_root_id"] = thread_root_id
        data = self._request(
            "POST",
            f"/v2/channels/{self._channel(channel)}/messages",
            json=payload,
            expect=201,
        )
        try:
            if not isinstance(data, dict):
                raise WireError("response: expected object")
            return Message.from_wire(data.get("message"))  # type: ignore[arg-type]
        except WireError as exc:
            raise ConchError(201, "bad_response", str(exc)) from exc

    def members(self, channel: str) -> list[Member]:
        data = self._request("GET", f"/v1/channels/{self._channel(channel)}/members")
        try:
            if not isinstance(data, dict) or not isinstance(data.get("members"), list):
                raise WireError("members: expected list")
            return [Member.from_wire(m) for m in data["members"]]
        except WireError as exc:
            raise ConchError(200, "bad_response", str(exc)) from exc

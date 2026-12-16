"""An in-memory stand-in for conchd, for tests and the local simulator.

It models only what conch-rpg relies on, with conchd's refusals: a
non-member gets 404 channel_not_found (the channel "does not exist" to them),
threads are one level deep, and a reply takes its root's channel.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from conch_rpg.conch.client import PAGE_LIMIT, ConchError
from conch_rpg.conch.models import Member, Message, Principal


@dataclass
class _Channel:
    id: int
    name: str
    members: set[int] = field(default_factory=set)
    messages: list[Message] = field(default_factory=list)


class FakeConch:
    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self.principals: dict[int, Principal] = {}
        self.channels: dict[str, _Channel] = {}
        self._next_principal = 1
        self._next_channel = 1
        self._next_message = 1
        self.clock = clock or (lambda: datetime.now(UTC))
        self.post_failures: list[ConchError] = []  # raised (FIFO) by the next posts

    def add_principal(self, name: str, kind: str = "human") -> Principal:
        p = Principal(id=self._next_principal, kind=kind, name=name)
        self._next_principal += 1
        self.principals[p.id] = p
        return p

    def add_channel(self, name: str, members: list[Principal]) -> None:
        self.channels[name] = _Channel(
            id=self._next_channel, name=name, members={m.id for m in members}
        )
        self._next_channel += 1

    def add_member(self, channel: str, principal: Principal) -> None:
        self.channels[channel].members.add(principal.id)

    def post(self, channel: str, author: Principal, body: str, thread_root_id: int = 0) -> Message:
        """Post as anyone (the test or simulator speaking for a human)."""
        return self.client(author).post_message(channel, body, thread_root_id)

    def client(self, principal: Principal) -> FakeConchClient:
        return FakeConchClient(self, principal)

    def messages(self, channel: str) -> list[Message]:
        return list(self.channels[channel].messages)


class FakeConchClient:
    """Implements conch.client.ConchAPI against a FakeConch, as one principal."""

    def __init__(self, server: FakeConch, me: Principal) -> None:
        self._server = server
        self._me = me

    def _channel(self, name: str) -> _Channel:
        channel = self._server.channels.get(name)
        if channel is None or self._me.id not in channel.members:
            raise ConchError(404, "channel_not_found", "channel not found")
        return channel

    def whoami(self) -> Principal:
        return self._me

    def list_messages(
        self, channel: str, after: int, limit: int = PAGE_LIMIT
    ) -> tuple[list[Message], int]:
        messages = [m for m in self._channel(channel).messages if m.id > after]
        page = messages[:limit]
        more = len(messages) > limit
        return page, (page[-1].id if more and page else 0)

    def recent_messages(self, channel: str, limit: int) -> list[Message]:
        messages = self._channel(channel).messages
        return list(messages[-max(limit, 1) :])

    def post_message(self, channel: str, body: str, thread_root_id: int = 0) -> Message:
        ch = self._channel(channel)
        if self._server.post_failures:
            raise self._server.post_failures.pop(0)
        if not body.strip():
            raise ConchError(400, "invalid_request", "body must not be empty")
        if thread_root_id:
            root = next((m for m in ch.messages if m.id == thread_root_id), None)
            if root is None:
                raise ConchError(404, "message_not_found", "thread root not found")
            if root.thread_root_id:
                raise ConchError(400, "invalid_request", "threads are one level deep")
        message = Message(
            id=self._server._next_message,
            channel_id=ch.id,
            author_id=self._me.id,
            created_at=self._server.clock(),
            body=body,
            thread_root_id=thread_root_id,
        )
        self._server._next_message += 1
        ch.messages.append(message)
        return message

    def members(self, channel: str) -> list[Member]:
        ch = self._channel(channel)
        return [
            Member(
                principal_id=p,
                name=self._server.principals[p].name,
                kind=self._server.principals[p].kind,
            )
            for p in sorted(ch.members)
        ]

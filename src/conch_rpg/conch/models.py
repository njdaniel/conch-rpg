"""The subset of Conch's wire shapes conch-rpg uses (pkg/schema in the Conch repo).

Conch is schema-first: these mirror `MessageV2`, `WhoAmIResponseV1`,
`ChannelMemberV1` and `Error` and must not invent fields. Parsing is strict on
the fields we rely on and tolerant of fields we do not know (Conch adds fields
additively). docs/conch-integration.md lists the exact routes and shapes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


class WireError(ValueError):
    """A Conch response did not have the shape we rely on."""


def _int(d: dict[str, Any], key: str, *, default: int | None = None) -> int:
    value = d.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise WireError(f"{key}: expected integer")
    return value


def _str(d: dict[str, Any], key: str, *, default: str | None = None) -> str:
    value = d.get(key, default)
    if not isinstance(value, str):
        raise WireError(f"{key}: expected string")
    return value


def parse_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise WireError("timestamp: not RFC 3339") from exc
    if parsed.tzinfo is None:
        raise WireError("timestamp: no time zone")
    return parsed


@dataclass(frozen=True)
class Principal:
    id: int
    kind: str  # "human" | "agent"
    name: str

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> Principal:
        return cls(id=_int(d, "id"), kind=_str(d, "kind"), name=_str(d, "name"))


@dataclass(frozen=True)
class Member:
    principal_id: int
    name: str
    kind: str

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> Member:
        return cls(
            principal_id=_int(d, "principal_id"),
            name=_str(d, "name", default=""),
            kind=_str(d, "kind", default=""),
        )


@dataclass(frozen=True)
class Message:
    id: int
    channel_id: int
    author_id: int
    created_at: datetime
    body: str
    thread_root_id: int = 0
    audience: dict[str, Any] | None = None
    edited: bool = False
    removed: bool = False

    @property
    def channel_wide(self) -> bool:
        return self.audience is None

    @classmethod
    def from_wire(cls, d: dict[str, Any]) -> Message:
        if not isinstance(d, dict):
            raise WireError("message: expected object")
        audience = d.get("audience")
        if audience is not None and not isinstance(audience, dict):
            raise WireError("audience: expected object")
        return cls(
            id=_int(d, "id"),
            channel_id=_int(d, "channel_id"),
            author_id=_int(d, "author_id"),
            created_at=parse_timestamp(_str(d, "created_at")),
            body=_str(d, "body"),
            thread_root_id=_int(d, "thread_root_id", default=0),
            audience=audience,
            edited=d.get("edited_at") is not None,
            removed=bool(d.get("removed", False)),
        )

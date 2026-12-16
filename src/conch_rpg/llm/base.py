"""The one interface every LLM provider implements.

Providers get text in and return text out. They are given no tools: the model
cannot run code, read files, reach the network or write to the campaign
database. Anything it "proposes" is parsed by code and held for DM approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

ErrorKind = Literal["timeout", "rate_limited", "auth", "refused", "bad_response", "unavailable"]


class LLMError(Exception):
    """A provider failure from a closed set of kinds. Never carries a key or prompt text."""

    def __init__(self, kind: ErrorKind, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class ChatRequest:
    system: str
    messages: tuple[ChatMessage, ...]
    max_output_tokens: int = 1024
    temperature: float = 0.8


@dataclass(frozen=True)
class ChatResponse:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str = ""


class Provider(Protocol):
    name: str

    def chat(self, request: ChatRequest) -> ChatResponse: ...

"""Provider adapters: Ollama, OpenAI-compatible, Anthropic, and a mock.

Each speaks its HTTP API directly with httpx; there are no vendor SDKs.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from conch_rpg.config import LLMConfig, load_llm_key
from conch_rpg.llm.base import ChatRequest, ChatResponse, LLMError, Provider
from conch_rpg.llm.http import make_client, optional_int, post_json


def _messages(request: ChatRequest) -> list[dict[str, str]]:
    return [{"role": m.role, "content": m.content} for m in request.messages]


class OllamaProvider:
    """Ollama's native chat API: POST {endpoint}/api/chat."""

    name = "ollama"

    def __init__(
        self,
        endpoint: str,
        model: str,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = f"{endpoint}/api/chat"
        self._model = model
        self._http = make_client(timeout, transport)

    def chat(self, request: ChatRequest) -> ChatResponse:
        data = post_json(
            self._http,
            self._url,
            {
                "model": self._model,
                "stream": False,
                "messages": [{"role": "system", "content": request.system}, *_messages(request)],
                "options": {
                    "temperature": request.temperature,
                    "num_predict": request.max_output_tokens,
                },
            },
        )
        message = data.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise LLMError("bad_response", "no message.content")
        return ChatResponse(
            text=message["content"],
            input_tokens=optional_int(data.get("prompt_eval_count")),
            output_tokens=optional_int(data.get("eval_count")),
            stop_reason=str(data.get("done_reason") or ""),
        )


class OpenAICompatibleProvider:
    """Any /chat/completions server (llama.cpp, vLLM, LM Studio, OpenAI, ...).

    The endpoint includes the version prefix, e.g. http://127.0.0.1:8000/v1.
    """

    name = "openai_compatible"

    def __init__(
        self,
        endpoint: str,
        model: str,
        api_key: str,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = f"{endpoint}/chat/completions"
        self._model = model
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = make_client(timeout, transport)

    def chat(self, request: ChatRequest) -> ChatResponse:
        data = post_json(
            self._http,
            self._url,
            {
                "model": self._model,
                "messages": [{"role": "system", "content": request.system}, *_messages(request)],
                "max_tokens": request.max_output_tokens,
                "temperature": request.temperature,
            },
            self._headers,
        )
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("bad_response", "no choices[0].message.content") from exc
        if not isinstance(text, str):
            raise LLMError("bad_response", "content is not text")
        raw_usage = data.get("usage")
        usage: dict[str, object] = raw_usage if isinstance(raw_usage, dict) else {}
        return ChatResponse(
            text=text,
            input_tokens=optional_int(usage.get("prompt_tokens")),
            output_tokens=optional_int(usage.get("completion_tokens")),
            stop_reason=str(choice.get("finish_reason") or ""),
        )


class AnthropicProvider:
    """Anthropic's Messages API: POST {endpoint}/v1/messages."""

    name = "anthropic"
    API_VERSION = "2023-06-01"

    def __init__(
        self,
        endpoint: str,
        model: str,
        api_key: str,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = f"{endpoint}/v1/messages"
        self._model = model
        self._headers = {"x-api-key": api_key, "anthropic-version": self.API_VERSION}
        self._http = make_client(timeout, transport)

    def chat(self, request: ChatRequest) -> ChatResponse:
        data = post_json(
            self._http,
            self._url,
            {
                "model": self._model,
                "max_tokens": request.max_output_tokens,
                "temperature": request.temperature,
                "system": request.system,
                "messages": _messages(request),
            },
            self._headers,
        )
        content = data.get("content")
        if not isinstance(content, list):
            raise LLMError("bad_response", "no content")
        text = "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
        raw_usage = data.get("usage")
        usage: dict[str, object] = raw_usage if isinstance(raw_usage, dict) else {}
        return ChatResponse(
            text=text,
            input_tokens=optional_int(usage.get("input_tokens")),
            output_tokens=optional_int(usage.get("output_tokens")),
            stop_reason=str(data.get("stop_reason") or ""),
        )


Responder = Callable[[ChatRequest], str]


class MockProvider:
    """Deterministic provider for tests and the offline simulator.

    It records every request, so tests can assert exactly what a model was
    shown (the secrets barrier is tested this way).
    """

    name = "mock"

    def __init__(self, responder: Responder | None = None) -> None:
        self.requests: list[ChatRequest] = []
        self._responder = responder or _default_mock_reply
        self.fail_with: LLMError | None = None

    def chat(self, request: ChatRequest) -> ChatResponse:
        self.requests.append(request)
        if self.fail_with is not None:
            raise self.fail_with
        return ChatResponse(text=self._responder(request), stop_reason="end_turn")


def _default_mock_reply(request: ChatRequest) -> str:
    last = request.messages[-1].content if request.messages else ""
    marker = "<request-"
    snippet = last[last.rfind(marker) :] if marker in last else last
    snippet = snippet.split(">", 1)[-1].split("</request-", 1)[0].strip()
    return f"(mock model) I heard: {snippet[:200]}"


def build_provider(cfg: LLMConfig, *, transport: httpx.BaseTransport | None = None) -> Provider:
    if cfg.provider == "mock":
        return MockProvider()
    key = load_llm_key(cfg)
    if cfg.provider == "ollama":
        return OllamaProvider(cfg.endpoint, cfg.model, cfg.timeout_seconds, transport)
    if cfg.provider == "openai_compatible":
        return OpenAICompatibleProvider(
            cfg.endpoint, cfg.model, key, cfg.timeout_seconds, transport
        )
    if cfg.provider == "anthropic":
        return AnthropicProvider(cfg.endpoint, cfg.model, key, cfg.timeout_seconds, transport)
    raise ValueError(f"unknown provider {cfg.provider!r}")


__all__ = [
    "AnthropicProvider",
    "MockProvider",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "build_provider",
]

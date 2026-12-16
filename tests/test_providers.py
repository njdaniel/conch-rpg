"""Each provider adapter speaks its API and maps failures to a closed set."""

from __future__ import annotations

import json

import httpx
import pytest

from conch_rpg.llm.base import ChatMessage, ChatRequest, LLMError
from conch_rpg.llm.providers import AnthropicProvider, OllamaProvider, OpenAICompatibleProvider

REQ = ChatRequest(system="SYS", messages=(ChatMessage("user", "hello"),), max_output_tokens=50)


def test_ollama() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content)
        assert r.url.path == "/api/chat" and body["stream"] is False
        assert body["messages"][0] == {"role": "system", "content": "SYS"}
        assert body["options"]["num_predict"] == 50
        return httpx.Response(
            200, json={"message": {"content": "hi"}, "prompt_eval_count": 3, "eval_count": 1}
        )

    p = OllamaProvider("http://127.0.0.1:11434", "m", 5, httpx.MockTransport(handler))
    out = p.chat(REQ)
    assert out.text == "hi" and out.input_tokens == 3


def test_openai_compatible() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        assert r.url.path == "/v1/chat/completions"
        assert r.headers["Authorization"] == "Bearer k"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2},
            },
        )

    p = OpenAICompatibleProvider(
        "http://127.0.0.1:8000/v1", "m", "k", 5, httpx.MockTransport(handler)
    )
    assert p.chat(REQ).output_tokens == 2


def test_anthropic() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content)
        assert r.url.path == "/v1/messages"
        assert r.headers["x-api-key"] == "k" and r.headers["anthropic-version"]
        assert body["system"] == "SYS" and body["messages"] == [
            {"role": "user", "content": "hello"}
        ]
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "hi"}, {"type": "text", "text": "!"}],
                "usage": {"input_tokens": 9, "output_tokens": 2},
                "stop_reason": "end_turn",
            },
        )

    p = AnthropicProvider("https://api.anthropic.com", "m", "k", 5, httpx.MockTransport(handler))
    out = p.chat(REQ)
    assert out.text == "hi!" and out.stop_reason == "end_turn"


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "auth"), (429, "rate_limited"), (400, "refused"), (503, "unavailable")],
)
def test_error_mapping_hides_details(status: int, kind: str) -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": "secret-key-echo"})

    p = AnthropicProvider("https://x.test", "m", "secret-key", 5, httpx.MockTransport(handler))
    with pytest.raises(LLMError) as err:
        p.chat(REQ)
    assert err.value.kind == kind and "secret" not in str(err.value)


def test_timeout() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=r)

    p = OllamaProvider("http://127.0.0.1:11434", "m", 5, httpx.MockTransport(handler))
    with pytest.raises(LLMError) as err:
        p.chat(REQ)
    assert err.value.kind == "timeout"

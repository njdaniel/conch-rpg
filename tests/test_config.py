"""Configuration is strict and refuses unsafe setups."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from conch_rpg.config import (
    ConchConfig,
    ConfigError,
    endpoint_is_local,
    load_conch_token,
    load_config,
    parse_config,
)

BASE: dict[str, Any] = {
    "llm": {"provider": "ollama", "model": "qwen3:14b"},
    "campaigns": [
        {"slug": "coast", "dms": [2, 3], "channels": [{"channel": "dms", "mode": "workshop"}]}
    ],
}


def cfg(**overrides: Any) -> dict[str, Any]:
    data = {k: (dict(v) if isinstance(v, dict) else v) for k, v in BASE.items()}
    for key, value in overrides.items():
        data[key] = value
    return data


def test_minimal_config_defaults_to_local_ollama() -> None:
    c = parse_config(cfg())
    assert c.llm.endpoint == "http://127.0.0.1:11434" and not c.llm.hosted
    assert c.campaigns[0].dms == (2, 3)


def test_example_config_parses() -> None:
    example = Path(__file__).parent.parent / "examples" / "config.toml"
    assert load_config(example).campaigns


def test_unknown_keys_are_errors() -> None:
    with pytest.raises(ConfigError, match="unknown key"):
        parse_config(cfg(llm={"provider": "ollama", "model": "m", "modle": "typo"}))


def test_hosted_provider_needs_explicit_consent() -> None:
    hosted = {"provider": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "K"}
    with pytest.raises(ConfigError, match="allow_hosted"):
        parse_config(cfg(llm=hosted))
    assert parse_config(cfg(llm={**hosted, "allow_hosted": True})).llm.hosted


def test_remote_ollama_counts_as_hosted_and_needs_https() -> None:
    remote = {
        "provider": "ollama",
        "model": "m",
        "endpoint": "http://gpu.example.com:11434",
        "allow_hosted": True,
    }
    with pytest.raises(ConfigError, match="https"):
        parse_config(cfg(llm=remote))


def test_endpoint_with_credentials_is_refused() -> None:
    with pytest.raises(ConfigError, match="credentials"):
        parse_config(
            cfg(
                llm={
                    "provider": "ollama",
                    "model": "m",
                    "endpoint": "http://user:pw@127.0.0.1:11434",
                }
            )
        )


@pytest.mark.parametrize(
    ("endpoint", "local"),
    [
        ("http://127.0.0.1:1", True),
        ("http://localhost", True),
        ("http://192.168.1.5", True),
        ("http://[::1]:1", True),
        ("https://api.example.com", False),
        ("http://8.8.8.8", False),
    ],
)
def test_locality(endpoint: str, local: bool) -> None:
    assert endpoint_is_local(endpoint) is local


def test_play_mode_is_opt_in() -> None:
    play = [{"slug": "c", "dms": [2], "channels": [{"channel": "t", "mode": "play"}]}]
    with pytest.raises(ConfigError, match="experimental"):
        parse_config(cfg(campaigns=play))
    assert parse_config(cfg(campaigns=play, experimental={"active_dm": True}))


def test_channel_bound_twice_is_refused() -> None:
    two = [
        {"slug": "a", "dms": [2], "channels": [{"channel": "x"}]},
        {"slug": "b", "dms": [2], "channels": [{"channel": "x"}]},
    ]
    with pytest.raises(ConfigError, match="bound twice"):
        parse_config(cfg(campaigns=two))


def test_unreachable_approval_rule_is_refused() -> None:
    bad = [
        {
            "slug": "a",
            "dms": [2, 3],
            "approvals_required": 2,
            "allow_self_approval": False,
            "channels": [],
        }
    ]
    with pytest.raises(ConfigError, match="never be reached"):
        parse_config(cfg(campaigns=bad))


def test_token_file_must_be_private(tmp_path: Path) -> None:
    token = tmp_path / "agent.token"
    token.write_text("conch_abc\n")
    os.chmod(token, 0o644)
    conch = ConchConfig(server="http://x", token_file=token)
    with pytest.raises(ConfigError, match="chmod 600"):
        load_conch_token(conch, env={})
    os.chmod(token, 0o600)
    assert load_conch_token(conch, env={}) == "conch_abc"
    assert load_conch_token(conch, env={"CONCH_RPG_TOKEN": "from-env"}) == "from-env"

"""Configuration: one TOML file, secrets only from the environment or 0600 files.

The config file is operator-controlled and is the source of truth for anything
that grants authority: which Conch channels are bound to which campaign, in
which mode, and which Conch principals are DMs. None of that can be changed from
chat. Campaign *content* lives in SQLite (see memory/).
"""

from __future__ import annotations

import ipaddress
import os
import re
import stat
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from conch_rpg import prompts as default_prompts


class ConfigError(Exception):
    """The configuration is invalid or unsafe. The message names the key."""


MODES = ("workshop", "assistant", "play")
DM_MODES = ("workshop", "assistant")
PROVIDERS = ("ollama", "openai_compatible", "anthropic", "mock")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

DEFAULT_ENDPOINTS = {
    "ollama": "http://127.0.0.1:11434",
    "openai_compatible": "http://127.0.0.1:8000/v1",
    "anthropic": "https://api.anthropic.com",
    "mock": "",
}


@dataclass(frozen=True)
class ConchConfig:
    server: str
    token_file: Path | None
    poll_interval_seconds: float = 2.0
    request_timeout_seconds: float = 15.0


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    endpoint: str
    api_key_env: str = ""
    allow_hosted: bool = False
    timeout_seconds: float = 120.0
    max_output_tokens: int = 1024
    temperature: float = 0.8

    @property
    def hosted(self) -> bool:
        """True when campaign content would leave this machine's network."""
        if self.provider == "mock":
            return False
        if self.provider == "anthropic":
            return True
        return not endpoint_is_local(self.endpoint)


@dataclass(frozen=True)
class BotConfig:
    command_prefix: str = "!rpg"
    reply_max_chars: int = 4000
    max_replies_per_minute: int = 6
    context_messages: int = 20
    max_trigger_age_seconds: int = 600
    reply_to_agents: bool = False
    retrieval_budget_chars: int = 6000
    member_cache_seconds: int = 60
    log_content: bool = False


@dataclass(frozen=True)
class PromptConfig:
    system: str = default_prompts.SYSTEM
    workshop: str = default_prompts.WORKSHOP
    assistant: str = default_prompts.ASSISTANT
    play: str = default_prompts.PLAY

    def for_mode(self, mode: str) -> str:
        return {"workshop": self.workshop, "assistant": self.assistant, "play": self.play}[mode]


@dataclass(frozen=True)
class ChannelBinding:
    channel: str
    mode: str


@dataclass(frozen=True)
class CampaignConfig:
    slug: str
    name: str
    dms: tuple[int, ...]
    channels: tuple[ChannelBinding, ...]
    ruleset: str = "freeform"
    approvals_required: int = 1
    allow_self_approval: bool = True
    prompt: str = ""


@dataclass(frozen=True)
class Config:
    conch: ConchConfig
    database: Path
    llm: LLMConfig
    bot: BotConfig = field(default_factory=BotConfig)
    prompts: PromptConfig = field(default_factory=PromptConfig)
    experimental_active_dm: bool = False
    campaigns: tuple[CampaignConfig, ...] = ()

    def binding(self, channel: str) -> tuple[CampaignConfig, ChannelBinding] | None:
        for campaign in self.campaigns:
            for binding in campaign.channels:
                if binding.channel == channel:
                    return campaign, binding
        return None

    @property
    def channels(self) -> list[str]:
        return [b.channel for c in self.campaigns for b in c.channels]


# --------------------------------------------------------------------------
# Helpers


def endpoint_is_local(endpoint: str) -> bool:
    """Whether an endpoint's host is loopback, private or link-local.

    Only literal addresses and ``localhost`` count: a DNS name is treated as
    hosted, because what it resolves to can change.
    """
    host = urlsplit(endpoint).hostname or ""
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local


def normalize_endpoint(endpoint: str, *, key: str) -> str:
    """Refuse endpoints that could carry credentials or surprise routing."""
    parts = urlsplit(endpoint)
    if parts.scheme not in ("http", "https"):
        raise ConfigError(f"{key}: must be an http or https URL")
    if not parts.hostname:
        raise ConfigError(f"{key}: has no host")
    if parts.username or parts.password:
        raise ConfigError(f"{key}: must not contain credentials; use an environment variable")
    if parts.query or parts.fragment:
        raise ConfigError(f"{key}: must not have a query or fragment")
    return endpoint.rstrip("/")


class _Table:
    """A TOML table read strictly: unknown keys are an error (typos fail loudly)."""

    def __init__(self, data: Mapping[str, Any], path: str) -> None:
        self._data = dict(data)
        self._path = path
        self._seen: set[str] = set()

    def _get(self, key: str, kind: type | tuple[type, ...], default: Any) -> Any:
        self._seen.add(key)
        if key not in self._data:
            return default
        value = self._data[key]
        # bool is a subclass of int; refuse true/false where a number is wanted.
        if isinstance(value, bool) and bool not in (kind if isinstance(kind, tuple) else (kind,)):
            raise ConfigError(f"{self._path}.{key}: wrong type")
        if not isinstance(value, kind):
            raise ConfigError(f"{self._path}.{key}: wrong type")
        return value

    def get_str(self, key: str, default: str = "") -> str:
        return str(self._get(key, str, default))

    def get_bool(self, key: str, default: bool = False) -> bool:
        return bool(self._get(key, bool, default))

    def get_int(self, key: str, default: int, lo: int, hi: int) -> int:
        value = int(self._get(key, int, default))
        if not lo <= value <= hi:
            raise ConfigError(f"{self._path}.{key}: must be between {lo} and {hi}")
        return value

    def get_float(self, key: str, default: float, lo: float, hi: float) -> float:
        value = float(self._get(key, (int, float), default))
        if not lo <= value <= hi:
            raise ConfigError(f"{self._path}.{key}: must be between {lo} and {hi}")
        return value

    def table(self, key: str) -> _Table:
        return _Table(self._get(key, dict, {}), f"{self._path}.{key}")

    def tables(self, key: str) -> list[_Table]:
        items = self._get(key, list, [])
        out = []
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                raise ConfigError(f"{self._path}.{key}[{i}]: must be a table")
            out.append(_Table(item, f"{self._path}.{key}[{i}]"))
        return out

    def raw(self, key: str) -> Any:
        self._seen.add(key)
        return self._data.get(key)

    def done(self) -> None:
        unknown = sorted(set(self._data) - self._seen)
        if unknown:
            raise ConfigError(f"{self._path}: unknown key(s) {', '.join(unknown)}")


def _expand(path: str, base: Path) -> Path:
    p = Path(os.path.expanduser(path))
    return p if p.is_absolute() else (base / p)


def _prompt(table: _Table, key: str, default: str, base: Path) -> str:
    inline = table.get_str(key, "")
    file = table.get_str(f"{key}_file", "")
    if inline and file:
        raise ConfigError(f"prompts: set {key} or {key}_file, not both")
    if file:
        try:
            return _expand(file, base).read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigError(f"prompts.{key}_file: cannot read ({exc.strerror})") from exc
    return inline or default


# --------------------------------------------------------------------------
# Loading


def load_config(path: Path) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"{path}: cannot read ({exc.strerror})") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML ({exc})") from exc
    return parse_config(data, base=path.parent)


def parse_config(data: Mapping[str, Any], *, base: Path = Path(".")) -> Config:
    root = _Table(data, "config")

    t = root.table("conch")
    server = normalize_endpoint(t.get_str("server", "http://127.0.0.1:8080"), key="conch.server")
    token_file = t.get_str("token_file", "")
    conch = ConchConfig(
        server=server,
        token_file=_expand(token_file, base) if token_file else None,
        poll_interval_seconds=t.get_float("poll_interval_seconds", 2.0, 0.2, 300),
        request_timeout_seconds=t.get_float("request_timeout_seconds", 15.0, 1, 300),
    )
    t.done()

    t = root.table("storage")
    database = _expand(t.get_str("database", "conch-rpg.db"), base)
    t.done()

    t = root.table("llm")
    provider = t.get_str("provider", "ollama")
    if provider not in PROVIDERS:
        raise ConfigError(f"llm.provider: must be one of {', '.join(PROVIDERS)}")
    endpoint = t.get_str("endpoint", DEFAULT_ENDPOINTS[provider])
    if provider != "mock":
        endpoint = normalize_endpoint(endpoint, key="llm.endpoint")
    model = t.get_str("model", "mock" if provider == "mock" else "")
    if not model:
        raise ConfigError("llm.model: required")
    llm = LLMConfig(
        provider=provider,
        model=model,
        endpoint=endpoint,
        api_key_env=t.get_str("api_key_env", ""),
        allow_hosted=t.get_bool("allow_hosted", False),
        timeout_seconds=t.get_float("timeout_seconds", 120, 1, 900),
        max_output_tokens=t.get_int("max_output_tokens", 1024, 16, 32768),
        temperature=t.get_float("temperature", 0.8, 0, 2),
    )
    t.done()
    if llm.hosted:
        if not llm.allow_hosted:
            raise ConfigError(
                "llm: this provider sends campaign content off this machine; "
                "set llm.allow_hosted = true to consent (see docs/SECURITY.md)"
            )
        if not llm.endpoint.startswith("https://"):
            raise ConfigError("llm.endpoint: a hosted endpoint must use https")
    if llm.provider == "anthropic" and not llm.api_key_env:
        raise ConfigError("llm.api_key_env: required for anthropic")

    t = root.table("bot")
    prefix = t.get_str("command_prefix", "!rpg")
    if not re.fullmatch(r"[!/.$%&][a-z]{1,15}", prefix):
        raise ConfigError("bot.command_prefix: one of ! / . $ % & then 1-15 lowercase letters")
    bot = BotConfig(
        command_prefix=prefix,
        reply_max_chars=t.get_int("reply_max_chars", 4000, 200, 20000),
        max_replies_per_minute=t.get_int("max_replies_per_minute", 6, 1, 60),
        context_messages=t.get_int("context_messages", 20, 0, 100),
        max_trigger_age_seconds=t.get_int("max_trigger_age_seconds", 600, 10, 86400),
        reply_to_agents=t.get_bool("reply_to_agents", False),
        retrieval_budget_chars=t.get_int("retrieval_budget_chars", 6000, 500, 100000),
        member_cache_seconds=t.get_int("member_cache_seconds", 60, 0, 3600),
        log_content=t.get_bool("log_content", False),
    )
    t.done()

    t = root.table("prompts")
    prompts = PromptConfig(
        system=_prompt(t, "system", default_prompts.SYSTEM, base),
        workshop=_prompt(t, "workshop", default_prompts.WORKSHOP, base),
        assistant=_prompt(t, "assistant", default_prompts.ASSISTANT, base),
        play=_prompt(t, "play", default_prompts.PLAY, base),
    )
    t.done()

    t = root.table("experimental")
    active_dm = t.get_bool("active_dm", False)
    t.done()

    campaigns: list[CampaignConfig] = []
    seen_slugs: set[str] = set()
    seen_channels: set[str] = set()
    for ct in root.tables("campaigns"):
        slug = ct.get_str("slug")
        if not SLUG_RE.fullmatch(slug):
            raise ConfigError(f"{ct._path}.slug: lowercase letters, digits and dashes")
        if slug in seen_slugs:
            raise ConfigError(f"{ct._path}.slug: duplicate {slug!r}")
        seen_slugs.add(slug)
        dms_raw = ct.raw("dms")
        if (
            not isinstance(dms_raw, list)
            or not dms_raw
            or not all(isinstance(d, int) and not isinstance(d, bool) and d > 0 for d in dms_raw)
        ):
            raise ConfigError(f"{ct._path}.dms: a non-empty list of Conch principal ids")
        channels: list[ChannelBinding] = []
        for bt in ct.tables("channels"):
            channel = bt.get_str("channel")
            mode = bt.get_str("mode", "workshop")
            bt.done()
            if not channel:
                raise ConfigError(f"{bt._path}.channel: required")
            if mode not in MODES:
                raise ConfigError(f"{bt._path}.mode: must be one of {', '.join(MODES)}")
            if mode == "play" and not active_dm:
                raise ConfigError(
                    f"{bt._path}.mode: play is experimental; set [experimental] active_dm = true"
                )
            if channel in seen_channels:
                raise ConfigError(f"{bt._path}.channel: {channel!r} is bound twice")
            seen_channels.add(channel)
            channels.append(ChannelBinding(channel=channel, mode=mode))
        campaign = CampaignConfig(
            slug=slug,
            name=ct.get_str("name", slug),
            dms=tuple(dms_raw),
            channels=tuple(channels),
            ruleset=ct.get_str("ruleset", "freeform"),
            approvals_required=ct.get_int("approvals_required", 1, 1, 10),
            allow_self_approval=ct.get_bool("allow_self_approval", True),
            prompt=ct.get_str("prompt", ""),
        )
        ct.done()
        eligible = len(set(campaign.dms)) - (0 if campaign.allow_self_approval else 1)
        if campaign.approvals_required > eligible:
            raise ConfigError(
                f"{ct._path}.approvals_required: {campaign.approvals_required} approvals can "
                f"never be reached with {len(set(campaign.dms))} DM(s)"
                + ("" if campaign.allow_self_approval else " when authors cannot approve")
            )
        campaigns.append(campaign)

    root.done()
    return Config(
        conch=conch,
        database=database,
        llm=llm,
        bot=bot,
        prompts=prompts,
        experimental_active_dm=active_dm,
        campaigns=tuple(campaigns),
    )


# --------------------------------------------------------------------------
# Secrets


def _read_secret_file(path: Path, what: str) -> str:
    try:
        st = path.stat()
    except OSError as exc:
        raise ConfigError(f"{what}: cannot read {path} ({exc.strerror})") from exc
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{what}: {path} must not be readable by group or others (chmod 600)")
    value = path.read_text(encoding="utf-8").strip()
    if not value:
        raise ConfigError(f"{what}: {path} is empty")
    return value


def load_conch_token(cfg: ConchConfig, env: Mapping[str, str] = os.environ) -> str:
    """The agent's Conch credential: $CONCH_RPG_TOKEN, else the 0600 token file."""
    token = env.get("CONCH_RPG_TOKEN", "").strip()
    if token:
        return token
    if cfg.token_file is None:
        raise ConfigError("conch: set CONCH_RPG_TOKEN or conch.token_file")
    return _read_secret_file(cfg.token_file, "conch.token_file")


def load_llm_key(cfg: LLMConfig, env: Mapping[str, str] = os.environ) -> str:
    if not cfg.api_key_env:
        return ""
    key = env.get(cfg.api_key_env, "").strip()
    if not key:
        raise ConfigError(f"llm.api_key_env: ${cfg.api_key_env} is not set")
    return key

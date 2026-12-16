"""Shared fixtures: a fake Conch with two DMs, a player, and the bot's agent."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conch_rpg.conch.fake import FakeConch
from conch_rpg.conch.models import Principal
from conch_rpg.config import (
    BotConfig,
    CampaignConfig,
    ChannelBinding,
    ConchConfig,
    Config,
    LLMConfig,
)
from conch_rpg.engine.bot import DMBot
from conch_rpg.llm.base import ChatRequest
from conch_rpg.llm.providers import MockProvider
from conch_rpg.memory.db import connect
from conch_rpg.memory.store import CampaignStore


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 15, 20, 0, tzinfo=UTC)
        self.mono = 1000.0

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        self.mono += seconds


@dataclass
class World:
    conch: FakeConch
    clock: Clock
    alice: Principal  # DM
    bob: Principal  # DM
    carol: Principal  # player
    gm: Principal  # the bot's agent principal
    other_bot: Principal
    db_path: Path
    responder: Callable[[ChatRequest], str] | None = None
    providers: list[MockProvider] = field(default_factory=list)

    def config(self, **bot_overrides: object) -> Config:
        return Config(
            conch=ConchConfig(server="http://conch.test", token_file=None),
            database=self.db_path,
            llm=LLMConfig(provider="mock", model="mock", endpoint=""),
            bot=BotConfig(**bot_overrides),  # type: ignore[arg-type]
            experimental_active_dm=True,
            campaigns=(
                CampaignConfig(
                    slug="coast",
                    name="The Shattered Coast",
                    dms=(self.alice.id, self.bob.id),
                    channels=(
                        ChannelBinding("coast-dms", "workshop"),
                        ChannelBinding("coast-assist", "assistant"),
                        ChannelBinding("coast-table", "play"),
                    ),
                ),
                CampaignConfig(
                    slug="moon",
                    name="Moonfall",
                    dms=(self.alice.id,),
                    channels=(ChannelBinding("moon-dms", "workshop"),),
                ),
            ),
        )

    def bot(self, **bot_overrides: object) -> tuple[DMBot, MockProvider]:
        """A fresh bot process: new DB connection, new provider, same files."""
        provider = MockProvider(self.responder)
        self.providers.append(provider)
        store = CampaignStore(connect(self.db_path))
        bot = DMBot(
            self.config(**bot_overrides),
            self.conch.client(self.gm),
            store,
            provider,
            rng=random.Random(7),
            now=lambda: self.clock.now,
            monotonic=lambda: self.clock.mono,
        )
        bot.start()
        return bot, provider

    def say(self, channel: str, who: Principal, body: str, thread_root_id: int = 0) -> int:
        return self.conch.post(channel, who, body, thread_root_id).id

    def bot_replies(self, channel: str) -> list[str]:
        return [m.body for m in self.conch.messages(channel) if m.author_id == self.gm.id]

    def last_reply(self, channel: str) -> str:
        replies = self.bot_replies(channel)
        assert replies, f"the bot has not replied in {channel}"
        return replies[-1]


@pytest.fixture
def world(tmp_path: Path) -> World:
    clock = Clock()
    conch = FakeConch(clock=lambda: clock.now)
    alice = conch.add_principal("alice")
    bob = conch.add_principal("bob")
    carol = conch.add_principal("carol")
    gm = conch.add_principal("gm", kind="agent")
    other_bot = conch.add_principal("helper-bot", kind="agent")
    conch.add_channel("coast-dms", [alice, bob, gm])
    conch.add_channel("coast-assist", [alice, bob, gm])
    conch.add_channel("coast-table", [alice, carol, gm])
    conch.add_channel("moon-dms", [alice, gm])
    return World(conch, clock, alice, bob, carol, gm, other_bot, tmp_path / "campaigns.db")


def proposal_reply(items: str) -> Callable[[ChatRequest], str]:
    """A responder that answers with prose plus a <proposals> block."""

    def respond(request: ChatRequest) -> str:
        return f"Here is an idea for your coast.\n<proposals>\n{items}\n</proposals>"

    return respond

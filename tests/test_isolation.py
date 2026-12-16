"""Campaign isolation: one campaign's memory never reaches another's channels."""

from __future__ import annotations

import sqlite3

import pytest
from conftest import World

from conch_rpg.memory.visibility import Audience


def test_proposals_and_canon_are_per_campaign(world: World) -> None:
    bot, provider = world.bot()
    world.say("coast-dms", world.alice, "!rpg propose npc Kestrel Vane :: innkeeper")
    bot.poll_once()
    # Proposal #1 belongs to the coast; it can't be approved from the moon campaign.
    world.say("moon-dms", world.alice, "!rpg approve 1")
    world.say("moon-dms", world.alice, "!rpg show 1")
    bot.poll_once()
    approve, show = world.bot_replies("moon-dms")
    assert "no proposal #1 in this campaign" in approve
    assert "no proposal #1 in this campaign" in show

    world.say("coast-dms", world.alice, "!rpg approve 1")
    world.say("moon-dms", world.alice, "@gm who is Kestrel Vane?")
    world.say("moon-dms", world.alice, "!rpg canon")
    bot.poll_once()
    assert "Kestrel" not in provider.requests[-1].system
    assert world.last_reply("moon-dms") == "Nothing in canon yet."


def test_cross_campaign_references_rejected_by_schema(world: World) -> None:
    bot, _ = world.bot()
    store = bot.store
    coast = store.campaign("coast")
    moon = store.campaign("moon")
    assert coast and moon
    store.create_proposal(
        coast.id,
        world.alice.id,
        {"op": "upsert_entity", "kind": "npc", "name": "Kestrel", "summary": "s"},
    )
    store.vote(coast.id, 1, world.alice.id, "approve")
    kestrel = store.find_entity(coast.id, Audience.DM, "npc", "Kestrel")
    assert kestrel
    with pytest.raises(sqlite3.IntegrityError):
        store.conn.execute(
            "INSERT INTO facts (campaign_id, entity_id, text, visibility, created_at) "
            "VALUES (?, ?, 'leak', 'players', 'now')",
            (moon.id, kestrel.id),
        )


def test_channel_bindings_follow_config(world: World) -> None:
    bot, _ = world.bot()
    binding = bot.store.binding("moon-dms")
    assert binding and binding.campaign.slug == "moon"
    assert bot.store.binding("unbound-channel") is None
    assert bot.store.dm_ids(binding.campaign.id) == {world.alice.id}

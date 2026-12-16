"""Information permissions: DM-only content never reaches players, and only
configured DMs can change campaign memory."""

from __future__ import annotations

from conftest import World

from conch_rpg.memory.visibility import Audience

SECRET = "SENTINEL-7f3a-the-duke-is-a-drowned-spirit"
DETAIL = "SENTINEL-detail-wants-the-crown"


def _seed_canon(world: World) -> None:
    bot, _ = world.bot()
    world.say(
        "coast-dms",
        world.alice,
        "!rpg propose npc Duke Alder :: Ruler of Saltmere, old and pale.",
    )
    world.say("coast-dms", world.alice, f"!rpg secret npc Duke Alder :: {SECRET}")
    world.say("coast-dms", world.alice, "!rpg approve 1")
    world.say("coast-dms", world.alice, "!rpg approve 2")
    bot.poll_once()
    store = bot.store
    cid = bot.channels["coast-dms"].binding.campaign.id
    store.create_proposal(
        cid,
        world.alice.id,
        {
            "op": "upsert_entity",
            "kind": "npc",
            "name": "Duke Alder",
            "summary": "",
            "details": {"motivation": DETAIL},
        },
    )
    world.say("coast-dms", world.alice, "!rpg approve 3")
    world.say("coast-dms", world.alice, "!rpg reveal npc Duke Alder")
    bot.poll_once()
    assert "now known to players" in world.last_reply("coast-dms")
    bot.store.conn.close()


def test_player_prompt_never_contains_secrets_or_dm_notes(world: World) -> None:
    _seed_canon(world)
    bot, provider = world.bot()
    world.say("coast-table", world.carol, "@gm I bow to Duke Alder. What do I see?")
    bot.poll_once()
    request = provider.requests[-1]
    everything = request.system + "".join(m.content for m in request.messages)
    assert "Duke Alder" in everything  # revealed: players may know him
    assert SECRET not in everything  # but never his secret
    assert DETAIL not in everything  # nor the DMs' notes on him


def test_dm_channel_prompt_does_contain_secrets(world: World) -> None:
    _seed_canon(world)
    bot, provider = world.bot()
    world.say("coast-dms", world.bob, "@gm remind me about Duke Alder")
    bot.poll_once()
    assert SECRET in provider.requests[-1].system
    assert DETAIL in provider.requests[-1].system


def test_unrevealed_entities_are_invisible_to_players(world: World) -> None:
    bot, _provider = world.bot()
    world.say("coast-dms", world.alice, "!rpg propose faction The Gray Hand :: assassins")
    world.say("coast-dms", world.alice, "!rpg approve 1")
    world.say("coast-table", world.carol, "!rpg lore faction The Gray Hand")
    world.say("coast-table", world.carol, "!rpg canon")
    bot.poll_once()
    lore, canon = world.bot_replies("coast-table")[-2:]
    assert "don't know of" in lore
    assert "Gray Hand" not in canon


def test_lore_command_in_player_channel_hides_secret(world: World) -> None:
    _seed_canon(world)
    bot, _ = world.bot()
    world.say("coast-table", world.carol, "!rpg lore npc Duke Alder")
    bot.poll_once()
    reply = world.last_reply("coast-table")
    assert "Duke Alder" in reply and SECRET not in reply and DETAIL not in reply


def test_non_dm_in_dm_channel_blocks_all_dm_content(world: World) -> None:
    _seed_canon(world)
    world.conch.add_member("coast-dms", world.carol)  # a player is added by mistake
    bot, provider = world.bot()
    world.say("coast-dms", world.alice, "@gm what is Duke Alder's secret?")
    world.say("coast-dms", world.alice, "!rpg lore npc Duke Alder")
    bot.poll_once()
    replies = world.bot_replies("coast-dms")
    assert "people who are not DMs" in replies[-1]  # warned once...
    assert "carol" in replies[-1]
    assert all(SECRET not in r for r in replies)  # ...and nothing leaked
    assert provider.requests == []  # the model was never even asked


def test_players_cannot_run_dm_commands(world: World) -> None:
    bot, _ = world.bot()
    for command in ("propose npc X :: y", "approve 1", "proposals", "event something"):
        world.say("coast-table", world.carol, f"!rpg {command}")
    bot.poll_once()
    replies = world.bot_replies("coast-table")
    assert len(replies) == 4
    assert all(r.startswith("Can't do that") for r in replies)
    cid = bot.channels["coast-table"].binding.campaign.id
    assert bot.store.counts(cid)["pending"] == 0


def test_dm_commands_refused_in_player_channel_even_for_dms(world: World) -> None:
    bot, _ = world.bot()
    world.say("coast-table", world.alice, "!rpg proposals")
    bot.poll_once()
    assert "private channel" in world.last_reply("coast-table")


def test_ai_proposals_start_dm_only(world: World) -> None:
    world.responder = lambda r: (
        '<proposals>[{"kind": "npc", "name": "Mira", "summary": "a scout", '
        '"visibility": "players"}]</proposals>'
    )
    bot, _ = world.bot()
    world.say("coast-dms", world.alice, "@gm give me a scout")
    world.say("coast-dms", world.alice, "!rpg approve 1")
    bot.poll_once()
    cid = bot.channels["coast-dms"].binding.campaign.id
    entity = bot.store.find_entity(cid, Audience.DM, "npc", "Mira")
    assert entity is not None and entity.visibility == "dm"


def test_two_dm_approval_rule(world: World) -> None:
    from dataclasses import replace

    bot, _ = world.bot()
    state = bot.channels["coast-dms"]
    state.campaign_cfg = replace(
        state.campaign_cfg, approvals_required=2, allow_self_approval=False
    )
    world.say("coast-dms", world.alice, "!rpg propose location Saltmere :: a ford town")
    world.say("coast-dms", world.alice, "!rpg approve 1")
    bot.poll_once()
    assert "another DM" in world.last_reply("coast-dms")
    world.say("coast-dms", world.bob, "!rpg approve 1")
    bot.poll_once()
    assert "1 of 2" in world.last_reply("coast-dms")  # needs a third DM in practice

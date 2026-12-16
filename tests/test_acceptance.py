"""Milestone 1 acceptance: two human DMs build a world with the AI in a private
Conch channel, and the AI still knows it after the process restarts."""

from __future__ import annotations

import json

from conftest import World, proposal_reply

NPC = json.dumps(
    [
        {
            "kind": "npc",
            "name": "Kestrel Vane",
            "summary": "Innkeeper of the Drowned Lantern at Saltmere ford.",
            "details": {"personality": "dry, watchful", "motivation": "protect her smugglers"},
            "secret": "She hid the missing shipment in the inn's cellar.",
        }
    ]
)


def test_two_dms_build_a_world_that_survives_restart(world: World) -> None:
    # --- first process -------------------------------------------------
    world.responder = proposal_reply(NPC)
    bot, provider = world.bot()

    # Alice sets the world premise by explicit proposal, Bob approves it.
    world.say(
        "coast-dms",
        world.alice,
        "!rpg propose world The Shattered Coast :: A storm-broken coastline of drowned "
        "towns and smuggler ports, ruled by the Tide Council.",
    )
    bot.poll_once()
    assert "Proposed #1" in world.last_reply("coast-dms")

    world.say("coast-dms", world.bob, "!rpg approve 1 love it")
    bot.poll_once()
    assert "now canon" in world.last_reply("coast-dms")

    # Bob brainstorms with the AI; it proposes an NPC, which is NOT canon yet.
    world.say("coast-dms", world.bob, "@gm we need an innkeeper near the ford")
    bot.poll_once()
    reply = world.last_reply("coast-dms")
    assert "Kestrel Vane" in reply and "not canon yet" in reply
    assert "<proposals>" not in reply
    world.say("coast-dms", world.alice, "!rpg canon npc")
    bot.poll_once()
    assert world.last_reply("coast-dms") == "No npc in canon yet."

    # Alice approves the AI's proposal: now it is canon, secret included.
    world.say("coast-dms", world.alice, "!rpg approve 2")
    bot.poll_once()
    assert "Approved #2" in world.last_reply("coast-dms")

    # --- restart: a brand-new process on the same database --------------
    bot.store.conn.close()
    world.responder = None
    bot2, provider2 = world.bot()

    world.say("coast-dms", world.alice, "!rpg canon")
    bot2.poll_once()
    canon = world.last_reply("coast-dms")
    assert "The Shattered Coast" in canon and "Kestrel Vane" in canon

    world.say("coast-dms", world.bob, "@gm what does Kestrel Vane know about the shipment?")
    bot2.poll_once()
    prompt = provider2.requests[-1].system
    assert "Kestrel Vane" in prompt
    assert "cellar" in prompt  # the DM-only secret is available in the DM channel
    assert "Tide Council" in prompt  # the world is always included

    # The restarted bot did not answer anything twice.
    assert len(provider.requests) == 1 and len(provider2.requests) == 1

"""Response-loop prevention and trigger rules."""

from __future__ import annotations

from conftest import World

from conch_rpg.conch.client import ConchError


def test_answers_only_when_addressed(world: World) -> None:
    bot, provider = world.bot()
    world.say("coast-dms", world.alice, "just chatting with bob about gm stuff")
    world.say("coast-dms", world.alice, "email me at alice@gm.example")  # not a mention
    world.say("coast-dms", world.alice, "!rpgx help")  # not the prefix
    bot.poll_once()
    assert world.bot_replies("coast-dms") == []
    assert provider.requests == []


def test_skips_history_from_before_first_start(world: World) -> None:
    world.say("coast-dms", world.alice, "@gm hello from before you existed")
    bot, provider = world.bot()
    bot.poll_once()
    assert provider.requests == []


def test_never_answers_itself_even_if_its_reply_mentions_it(world: World) -> None:
    world.responder = lambda r: "I am @gm and I say !rpg help"
    bot, provider = world.bot()
    world.say("coast-dms", world.alice, "@gm hi")
    for _ in range(3):
        bot.poll_once()
    assert len(provider.requests) == 1
    # Its own mention was neutralized so it can't ping anyone either.
    assert "@gm" not in world.last_reply("coast-dms")


def test_model_output_cannot_mention_people(world: World) -> None:
    world.responder = lambda r: "@alice @bob @helper-bot wake up"
    bot, _ = world.bot()
    world.say("coast-dms", world.alice, "@gm ping everyone")
    bot.poll_once()
    assert "@" not in world.last_reply("coast-dms")


def test_ignores_other_agents_by_default(world: World) -> None:
    world.conch.add_member("coast-dms", world.other_bot)
    world.conch.add_member("coast-table", world.other_bot)
    bot, provider = world.bot()
    world.say("coast-table", world.other_bot, "@gm what do you think?")
    world.say("coast-table", world.other_bot, "!rpg roll 3d6")
    bot.poll_once()
    assert world.bot_replies("coast-table") == []
    assert provider.requests == []


def test_at_most_one_reply_per_message_across_restart(world: World) -> None:
    bot, _provider = world.bot()
    mid = world.say("coast-dms", world.alice, "@gm hello")
    bot.poll_once()
    assert len(world.bot_replies("coast-dms")) == 1
    # Simulate a crash after replying but before the cursor was saved.
    bot.store.conn.execute(
        "UPDATE channel_cursors SET last_message_id = ? WHERE channel = 'coast-dms'", (mid - 1,)
    )
    bot.store.conn.close()
    bot2, provider2 = world.bot()
    bot2.poll_once()
    assert len(world.bot_replies("coast-dms")) == 1
    assert provider2.requests == []


def test_missed_messages_during_downtime_are_answered_if_fresh(world: World) -> None:
    bot, _ = world.bot()
    bot.store.conn.close()
    world.say("coast-dms", world.alice, "!rpg status")  # while the bot is down
    bot2, _ = world.bot()
    bot2.poll_once()
    assert "Shattered Coast" in world.last_reply("coast-dms")


def test_stale_triggers_are_dropped(world: World) -> None:
    bot, _provider = world.bot()
    bot.store.conn.close()
    world.say("coast-dms", world.alice, "@gm are you there?")
    world.clock.advance(3600)  # the bot was down for an hour
    bot2, provider2 = world.bot()
    bot2.poll_once()
    assert world.bot_replies("coast-dms") == []
    assert provider2.requests == []


def test_reply_rate_limit(world: World) -> None:
    bot, _ = world.bot(max_replies_per_minute=2)
    for i in range(5):
        world.say("coast-dms", world.alice, f"!rpg roll {i + 1}d6")
    bot.poll_once()
    assert len(world.bot_replies("coast-dms")) == 2
    world.clock.advance(61)
    world.say("coast-dms", world.alice, "!rpg roll 1d6")
    bot.poll_once()
    assert len(world.bot_replies("coast-dms")) == 3


def test_replies_go_in_the_trigger_thread_and_follow_ups_work(world: World) -> None:
    bot, provider = world.bot()
    root = world.say("coast-dms", world.alice, "@gm start a thread")
    bot.poll_once()
    reply = world.conch.messages("coast-dms")[-1]
    assert reply.author_id == world.gm.id and reply.thread_root_id == root
    # A reply in that thread needs no mention...
    world.say("coast-dms", world.bob, "and another thing", thread_root_id=root)
    bot.poll_once()
    assert len(provider.requests) == 2
    assert world.conch.messages("coast-dms")[-1].thread_root_id == root
    # ...but a thread the bot was never in does.
    other = world.say("coast-dms", world.alice, "a human-only thread")
    world.say("coast-dms", world.bob, "agreed", thread_root_id=other)
    bot.poll_once()
    assert len(provider.requests) == 2


def test_failed_post_is_not_retried(world: World) -> None:
    bot, provider = world.bot()
    world.say("coast-dms", world.alice, "@gm hi")
    world.conch.post_failures.append(ConchError(429, "rate_limited", "slow down", 5))
    bot.poll_once()
    bot.poll_once()
    assert world.bot_replies("coast-dms") == []
    assert len(provider.requests) == 1


def test_model_failure_is_reported_briefly(world: World) -> None:
    from conch_rpg.llm.base import LLMError

    bot, provider = world.bot()
    provider.fail_with = LLMError("timeout")
    world.say("coast-dms", world.alice, "@gm hi")
    bot.poll_once()
    assert "timeout" in world.last_reply("coast-dms")


def test_long_replies_are_truncated(world: World) -> None:
    world.responder = lambda r: "x" * 10_000
    bot, _ = world.bot(reply_max_chars=500)
    world.say("coast-dms", world.alice, "@gm write a lot")
    bot.poll_once()
    reply = world.last_reply("coast-dms")
    assert len(reply) <= 500 and reply.endswith("(truncated)")


def test_cursor_ahead_of_channel_is_reset(world: World) -> None:
    bot, _ = world.bot()
    bot.store.reset_cursor("coast-dms", 10_000)  # e.g. conchd restored from a backup
    bot.store.conn.close()
    bot2, _ = world.bot()
    world.say("coast-dms", world.alice, "!rpg status")
    bot2.poll_once()
    assert "Shattered Coast" in world.last_reply("coast-dms")


def test_bare_prefix_shows_help(world: World) -> None:
    bot, _ = world.bot()
    world.say("coast-dms", world.alice, "!rpg")
    bot.poll_once()
    assert "Conch RPG" in world.last_reply("coast-dms")

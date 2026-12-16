"""Command line: conch-rpg run | check | sim | export."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from conch_rpg import __version__
from conch_rpg.conch.client import ConchError, HttpConchClient
from conch_rpg.conch.fake import FakeConch
from conch_rpg.config import (
    CampaignConfig,
    ChannelBinding,
    ConchConfig,
    Config,
    ConfigError,
    LLMConfig,
    PromptConfig,
    load_conch_token,
    load_config,
)
from conch_rpg.engine.bot import DMBot
from conch_rpg.llm.providers import MockProvider, build_provider
from conch_rpg.memory.db import connect
from conch_rpg.memory.store import CampaignStore
from conch_rpg.runner import Runner


def _config_path(arg: str | None) -> Path:
    return Path(arg or os.environ.get("CONCH_RPG_CONFIG", "config.toml"))


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(_config_path(args.config))
    if not cfg.campaigns:
        raise ConfigError("no [[campaigns]] configured; nothing to do")
    token = load_conch_token(cfg.conch)
    conch = HttpConchClient(cfg.conch.server, token, timeout=cfg.conch.request_timeout_seconds)
    store = CampaignStore(connect(cfg.database))
    bot = DMBot(cfg, conch, store, build_provider(cfg.llm))
    runner = Runner(bot, cfg.conch.poll_interval_seconds)
    runner.install_signal_handlers()
    try:
        runner.run()
    finally:
        conch.close()
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Validate config and Conch access without answering anything."""
    cfg = load_config(_config_path(args.config))
    print(f"config ok: {len(cfg.campaigns)} campaign(s), channels {cfg.channels or 'none'}")
    print(
        f"llm: {cfg.llm.provider} model={cfg.llm.model} "
        f"{'HOSTED (content leaves this machine)' if cfg.llm.hosted else 'local'}"
    )
    build_provider(cfg.llm)  # fails if a required key is missing
    store = CampaignStore(connect(cfg.database))
    print(f"database ok: {cfg.database}")
    store.conn.close()
    token = load_conch_token(cfg.conch)
    conch = HttpConchClient(cfg.conch.server, token, timeout=cfg.conch.request_timeout_seconds)
    ok = True
    try:
        me = conch.whoami()
        print(f"conch ok: signed in as {me.name!r} (#{me.id}, {me.kind})")
        if me.kind != "agent":
            print("  PROBLEM: this credential is a human's; issue one for an agent principal")
            ok = False
        for campaign in cfg.campaigns:
            for b in campaign.channels:
                try:
                    conch.recent_messages(b.channel, 1)
                    members = conch.members(b.channel)
                except ConchError as exc:
                    print(
                        f"  {b.channel}: PROBLEM {exc.status} {exc.code} "
                        "(is the agent a member, with read/post granted in its manifest?)"
                    )
                    ok = False
                    continue
                outsiders = [
                    m.name or f"#{m.principal_id}"
                    for m in members
                    if m.principal_id != me.id and m.principal_id not in campaign.dms
                ]
                if b.mode != "play" and outsiders:
                    print(
                        f"  {b.channel} ({b.mode}): PROBLEM non-DM members can read it: "
                        f"{', '.join(outsiders)}; the bot will refuse to share DM content"
                    )
                    ok = False
                else:
                    print(f"  {b.channel} ({b.mode}): ok, {len(members)} members")
    except ConchError as exc:
        print(f"conch: PROBLEM {exc.status} {exc.code}")
        ok = False
    finally:
        conch.close()
    return 0 if ok else 1


def cmd_export(args: argparse.Namespace) -> int:
    cfg = load_config(_config_path(args.config))
    store = CampaignStore(connect(cfg.database))
    campaign = store.campaign(args.campaign)
    if campaign is None:
        print(f"no campaign {args.campaign!r} in {cfg.database}", file=sys.stderr)
        return 1
    data = {
        "campaign": {"slug": campaign.slug, "name": campaign.name, "ruleset": campaign.ruleset},
        **store.export(campaign.id),
    }
    text = json.dumps(data, indent=2, ensure_ascii=False)
    if args.out == "-":
        print(text)
    else:
        out = Path(args.out)
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"wrote {out} (includes DM-only secrets; mode 0600)")
    return 0


def cmd_sim(args: argparse.Namespace) -> int:
    """A local, offline rehearsal: two DMs and the bot in a fake Conch channel.

    The database is real, so you can quit, start again with the same --db, and
    see that the bot still knows the world.
    """
    if args.config:
        base = load_config(_config_path(args.config))
        llm = base.llm
        prompts = base.prompts
    else:
        llm = LLMConfig(provider="mock", model="mock", endpoint="")
        prompts = PromptConfig()
    if args.mock:
        llm = LLMConfig(provider="mock", model="mock", endpoint="")

    fake = FakeConch()
    alice = fake.add_principal("alice")
    bob = fake.add_principal("bob")
    gm = fake.add_principal("gm", kind="agent")
    fake.add_channel("dm-workshop", [alice, bob, gm])
    campaign = CampaignConfig(
        slug="sim",
        name="Simulator Campaign",
        dms=(alice.id, bob.id),
        channels=(ChannelBinding("dm-workshop", "workshop"),),
    )
    cfg = Config(
        conch=ConchConfig(server="http://sim.invalid", token_file=None),
        database=Path(args.db),
        llm=llm,
        prompts=prompts,
        campaigns=(campaign,),
    )
    store = CampaignStore(connect(cfg.database))
    provider = MockProvider() if llm.provider == "mock" else build_provider(llm)
    bot = DMBot(cfg, fake.client(gm), store, provider)
    bot.start()
    speakers = {"alice": alice, "bob": bob}
    print(f"conch-rpg simulator — database {args.db}, model {llm.provider}:{llm.model}")
    print(
        "Type 'alice: <message>' or 'bob: <message>'. Address the bot with @gm or !rpg. "
        "Ctrl-D quits."
    )
    seen = max((m.id for m in fake.messages("dm-workshop")), default=0)
    for line in sys.stdin:
        who, sep, text = line.partition(":")
        speaker = speakers.get(who.strip().lower())
        if not sep or speaker is None or not text.strip():
            print("  (start the line with 'alice:' or 'bob:')")
            continue
        fake.post("dm-workshop", speaker, text.strip())
        bot.poll_once()
        for m in fake.messages("dm-workshop"):
            if m.id > seen and m.author_id == gm.id:
                print(f"gm ▸ {m.body}\n")
        seen = max(m.id for m in fake.messages("dm-workshop"))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="conch-rpg", description=__doc__)
    parser.add_argument("--version", action="version", version=f"conch-rpg {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="connect to Conch and serve the configured channels")
    p.add_argument("--config", help="config file (default $CONCH_RPG_CONFIG or ./config.toml)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("check", help="validate config and Conch access, then exit")
    p.add_argument("--config")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("sim", help="offline simulator with two DMs and a fake Conch")
    p.add_argument("--config", help="take llm and prompts from this config")
    p.add_argument("--db", default="sim.db", help="database file (default ./sim.db)")
    p.add_argument("--mock", action="store_true", help="use the mock model")
    p.set_defaults(func=cmd_sim)

    p = sub.add_parser("export", help="dump one campaign as JSON (includes DM secrets)")
    p.add_argument("--config")
    p.add_argument("--campaign", required=True)
    p.add_argument("--out", default="-", help="file to write (0600), or - for stdout")
    p.set_defaults(func=cmd_export)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs every request at INFO; a 2-second poll would flood the log.
    logging.getLogger("httpx").setLevel(logging.DEBUG if args.verbose else logging.WARNING)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except ConchError as exc:
        print(f"conch error: {exc.status} {exc.code}", file=sys.stderr)
        return 3

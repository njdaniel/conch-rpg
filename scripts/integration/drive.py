"""Drive conch-rpg against a real conchd (from setup.sh). Mock model, real HTTP."""

import json
import os
import random
import subprocess
import sys
from pathlib import Path

from conch_rpg.conch.client import HttpConchClient
from conch_rpg.config import (
    BotConfig,
    CampaignConfig,
    ChannelBinding,
    ConchConfig,
    Config,
    LLMConfig,
)
from conch_rpg.engine.bot import DMBot
from conch_rpg.llm.providers import MockProvider
from conch_rpg.memory.db import connect
from conch_rpg.memory.store import CampaignStore

IT = Path(os.environ["IT"])
SERVER = "http://127.0.0.1:18089"
ids = dict(kv.split("=") for kv in (IT / "ids").read_text().split())
tok = {n: (IT / f"{n}.token").read_text().strip() for n in ("alice", "bob", "carol", "gm", "op")}
human = {n: HttpConchClient(SERVER, tok[n]) for n in ("alice", "bob", "carol")}
DB = IT / "rpg.db"

NPC = (
    'Try this innkeeper.\n<proposals>[{"kind": "npc", "name": "Kestrel Vane", '
    '"summary": "Innkeeper at Saltmere ford.", '
    '"secret": "SENTINEL-cellar-shipment"}]</proposals>'
)


def make_bot(responder=None):
    cfg = Config(
        conch=ConchConfig(server=SERVER, token_file=None),
        database=DB,
        llm=LLMConfig(provider="mock", model="mock", endpoint=""),
        bot=BotConfig(member_cache_seconds=0),
        experimental_active_dm=True,
        campaigns=(
            CampaignConfig(
                slug="coast",
                name="The Shattered Coast",
                dms=(int(ids["alice"]), int(ids["bob"])),
                channels=(
                    ChannelBinding("coast-dms", "workshop"),
                    ChannelBinding("coast-table", "play"),
                ),
            ),
        ),
    )
    provider = MockProvider(responder)
    bot = DMBot(
        cfg,
        HttpConchClient(SERVER, tok["gm"]),
        CampaignStore(connect(DB)),
        provider,
        rng=random.Random(1),
    )
    bot.start()
    return bot, provider


def say(who, channel, body, root=0):
    return human[who].post_message(channel, body, root)


def bot_msgs(channel):
    gm = int(ids["gm"])
    return [m for m in human["alice"].recent_messages(channel, 100) if m.author_id == gm]


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        sys.exit(1)


DB.unlink(missing_ok=True)
bot, provider = make_bot(lambda r: NPC)

# 1. The operator who created the channel is a member: DM content must be refused.
say("alice", "coast-dms", "@gm hello")
bot.poll_once()
check(
    "not DMs" in bot_msgs("coast-dms")[-1].body and provider.requests == [],
    "non-DM member (operator) in DM channel -> refusal, model not called",
)

# Remove the operator from both channels, as docs/conch-setup.md says to.
env = {"CONCH_SERVER": SERVER, "CONCH_TOKEN": tok["op"], "PATH": "/usr/bin:/bin"}
for ch in ("coast-dms", "coast-table"):
    subprocess.run(
        [
            str(Path(os.environ["CONCH_BIN_DIR"]) / "conch"),
            "admin",
            "member",
            "remove",
            "--yes",
            ch,
            "1",
        ],
        env=env,
        check=True,
        capture_output=True,
    )

# 2. Two DMs collaborate; AI proposal is held; approval makes it canon.
root = say("bob", "coast-dms", "@gm we need an innkeeper").id
bot.poll_once()
reply = bot_msgs("coast-dms")[-1]
check(reply.thread_root_id == root, "reply is a thread reply on the trigger (real conchd)")
check("not canon yet" in reply.body and "<proposals>" not in reply.body, "AI proposal held")
say("alice", "coast-dms", "!rpg approve 1")
bot.poll_once()
check("now canon" in bot_msgs("coast-dms")[-1].body, "DM approval applied")

# 3. Follow-up in the bot's thread without a mention.
say("alice", "coast-dms", "make her older", root)
bot.poll_once()
check(len(provider.requests) == 2, "thread follow-up answered without a mention")

# 4. Restart: new process state, same DB; nothing re-answered; memory intact.
bot.store.conn.close()
bot2, provider2 = make_bot()
before = len(bot_msgs("coast-dms"))
bot2.poll_once()
check(len(bot_msgs("coast-dms")) == before, "no duplicate replies after restart")
say("bob", "coast-dms", "@gm what do we know about Kestrel Vane?")
bot2.poll_once()
check("SENTINEL-cellar-shipment" in provider2.requests[-1].system, "memory recalled after restart")

# 5. Player channel: reveal, then a player asks; the secret never reaches the prompt.
say("alice", "coast-dms", "!rpg reveal npc Kestrel Vane")
bot2.poll_once()
say("carol", "coast-table", "@gm I walk up to Kestrel Vane")
bot2.poll_once()
req = provider2.requests[-1]
allp = req.system + req.messages[0].content
check("Kestrel Vane" in allp and "SENTINEL" not in allp, "secrets barrier on real conchd")
check("@" not in bot_msgs("coast-table")[-1].body, "reply contains no live @mention")

print(
    "server side: "
    + json.dumps(
        {
            "bot_messages_dms": len(bot_msgs("coast-dms")),
            "bot_messages_table": len(bot_msgs("coast-table")),
        }
    )
)
print("ALL PASS")

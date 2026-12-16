"""DMBot: turns Conch messages into commands, model replies, and proposals.

Safety properties (each has a test):
  * Loops: never acts on its own messages; ignores agents unless configured;
    acts only when addressed (command prefix, @mention, or a reply in a thread
    it answered); at most one reply per message, ever, across restarts; a rate
    limit per minute; model output cannot @mention anyone.
  * Disclosure: DM-only memory is read only for a DM channel, and a DM channel
    is re-checked against Conch's member list. If anyone who is not a
    configured DM can read the channel, the bot refuses to answer there.
  * Authority: only configured DMs change memory, and only by explicit
    command or approval. The model can only *propose*.
  * Untrusted input: message text reaches the model only inside boundary tags
    and is never used as an instruction to code beyond command parsing.
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from conch_rpg.conch.client import ConchAPI, ConchError, drain
from conch_rpg.conch.mentions import mentions, neutralize_mentions
from conch_rpg.conch.models import Member, Message, Principal
from conch_rpg.config import DM_MODES, CampaignConfig, Config
from conch_rpg.engine import commands, prompting, retrieval
from conch_rpg.engine.ratelimit import SlidingWindow
from conch_rpg.llm.base import LLMError, Provider
from conch_rpg.memory import proposals as P
from conch_rpg.memory.store import Binding, CampaignStore
from conch_rpg.memory.visibility import Audience
from conch_rpg.rules.base import get_ruleset

log = logging.getLogger("conch_rpg.bot")

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f‪-‮⁦-⁩]")


@dataclass
class _ChannelState:
    binding: Binding
    campaign_cfg: CampaignConfig
    cursor: int
    history: deque[Message]
    members: dict[int, Member]
    members_at: float = 0.0
    warned_unsafe: bool = False


class DMBot:
    def __init__(
        self,
        cfg: Config,
        conch: ConchAPI,
        store: CampaignStore,
        provider: Provider,
        *,
        rng: random.Random | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg = cfg
        self.conch = conch
        self.store = store
        self.provider = provider
        self.rng = rng or random.SystemRandom()
        self._now = now
        self._mono = monotonic
        self.me: Principal | None = None
        self.channels: dict[str, _ChannelState] = {}
        self.limiter = SlidingWindow(cfg.bot.max_replies_per_minute, 60, monotonic)

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """Identify ourselves, sync config into the store, and seed every channel."""
        self.me = self.conch.whoami()
        if self.me.kind != "agent":
            raise RuntimeError(
                "the Conch credential belongs to a human; conch-rpg must run as its own "
                "agent principal (see docs/conch-setup.md)"
            )
        self.store.sync_campaigns(self.cfg.campaigns)
        for campaign in self.cfg.campaigns:
            for b in campaign.channels:
                self._seed(campaign, b.channel)

    def _seed(self, campaign: CampaignConfig, channel: str) -> None:
        binding = self.store.binding(channel)
        assert binding is not None
        recent = self.conch.recent_messages(channel, self.cfg.bot.context_messages)
        saved = self.store.cursor(channel)
        newest = recent[-1].id if recent else 0
        if saved is None:
            # First time in this channel: skip what was said before we arrived.
            cursor = newest
            self.store.set_cursor(channel, cursor)
        elif saved > newest:
            # The channel's history is behind our cursor: conchd was restored from
            # a backup, or the channel was recreated. Waiting for ids to catch up
            # would mean silence, so start from the newest message instead.
            log.warning(
                "channel %s: saved cursor %d is ahead of the newest message %d; resetting",
                channel,
                saved,
                newest,
            )
            cursor = newest
            self.store.reset_cursor(channel, cursor)
        else:
            cursor = saved
        history: deque[Message] = deque(
            (m for m in recent if m.id <= cursor), maxlen=max(self.cfg.bot.context_messages, 1)
        )
        self.channels[channel] = _ChannelState(binding, campaign, cursor, history, {})
        log.info(
            "channel %s: campaign=%s mode=%s cursor=%d",
            channel,
            binding.campaign.slug,
            binding.mode,
            cursor,
        )

    def poll_once(self) -> int:
        """Read and handle new messages in every channel. Returns how many were read."""
        total = 0
        for name, state in self.channels.items():
            messages = drain(self.conch, name, state.cursor)
            for message in messages:
                try:
                    self.handle(name, message)
                finally:
                    state.cursor = max(state.cursor, message.id)
                    self.store.set_cursor(name, state.cursor)
            total += len(messages)
        return total

    # ------------------------------------------------------------------ membership

    def _members(
        self, state: _ChannelState, channel: str, *, refresh: bool = False
    ) -> dict[int, Member]:
        stale = self._mono() - state.members_at >= self.cfg.bot.member_cache_seconds
        if refresh or stale or not state.members:
            state.members = {m.principal_id: m for m in self.conch.members(channel)}
            state.members_at = self._mono()
        return state.members

    def _author(self, state: _ChannelState, channel: str, author_id: int) -> Member | None:
        member = self._members(state, channel).get(author_id)
        if member is None:  # a new member: refresh once before giving up
            member = self._members(state, channel, refresh=True).get(author_id)
        return member

    def _dm_channel_problems(self, state: _ChannelState, channel: str) -> list[str]:
        """Who can read this DM channel but is not a DM of its campaign."""
        assert self.me is not None
        members = self._members(state, channel, refresh=True)
        dms = self.store.dm_ids(state.binding.campaign.id)
        return sorted(
            m.name or f"#{m.principal_id}"
            for m in members.values()
            if m.principal_id != self.me.id and m.principal_id not in dms
        )

    # ------------------------------------------------------------------ handling

    def handle(self, channel: str, message: Message) -> None:
        state = self.channels[channel]
        assert self.me is not None
        if message.author_id == self.me.id:
            return  # our own replies are added to history when we post them
        if message.removed:
            return  # a tombstone. (Polling by id sees each message once, so an
            # edited_at here is an edit made before we read it, not an update.)
        if not message.channel_wide:
            # Whispers and nets are not supported yet; never answer them, never
            # put them in context (their audience is narrower than the channel's).
            return
        state.history.append(message)

        author = self._author(state, channel, message.author_id)
        if author is None:
            return
        if author.kind != "human" and not self.cfg.bot.reply_to_agents:
            return

        prefix = self.cfg.bot.command_prefix
        body = message.body.strip()
        is_command = body == prefix or body.startswith(prefix + " ")
        addressed = (
            is_command
            or mentions(message.body, self.me.name)
            or (
                message.thread_root_id != 0
                and self.store.bot_replied_in_thread(channel, message.thread_root_id)
            )
        )
        if not addressed:
            return

        age = (self._now() - message.created_at).total_seconds()
        if age > self.cfg.bot.max_trigger_age_seconds:
            log.info("channel %s: message %d is %ds old; not answering", channel, message.id, age)
            return

        root = message.thread_root_id or message.id
        if not self.store.claim_trigger(channel, message.id, root):
            return  # already handled (e.g. before a restart): at most once
        if not self.limiter.allow():
            log.warning(
                "channel %s: reply rate limit reached; dropping message %d", channel, message.id
            )
            self.store.finish_trigger(channel, message.id, "dropped")
            return

        reply = self._respond(state, channel, message, author, body, is_command)
        if reply is None:
            self.store.finish_trigger(channel, message.id, "dropped")
            return
        try:
            posted = self.conch.post_message(channel, self._finalize(reply), thread_root_id=root)
        except ConchError as exc:
            log.error("channel %s: posting reply to %d failed: %s", channel, message.id, exc.code)
            self.store.finish_trigger(channel, message.id, "failed")
            return
        state.history.append(posted)
        self.store.finish_trigger(channel, message.id, "replied", posted.id)

    def _audience(self, state: _ChannelState, channel: str) -> tuple[Audience, str | None]:
        """The audience this channel may be shown, or a refusal to post instead."""
        if state.binding.mode not in DM_MODES:
            return Audience.PLAYERS, None
        problems = self._dm_channel_problems(state, channel)
        if problems:
            log.warning("channel %s: non-DM members present; refusing DM content", channel)
            return Audience.PLAYERS, (
                "This is a DM channel, but people who are not DMs of this campaign can read "
                f"it ({', '.join(problems[:5])}). I won't share campaign secrets here. An "
                "operator can remove them in Conch, or add them as DMs in conch-rpg's config."
            )
        return Audience.DM, None

    def _respond(
        self,
        state: _ChannelState,
        channel: str,
        message: Message,
        author: Member,
        body: str,
        is_command: bool,
    ) -> str | None:
        campaign = state.binding.campaign
        audience, refusal = self._audience(state, channel)
        if refusal is not None:
            if state.warned_unsafe:
                return None  # said it once; stay quiet until fixed
            state.warned_unsafe = True
            return refusal
        state.warned_unsafe = False
        author_is_dm = self.store.is_dm(campaign.id, author.principal_id)

        if is_command:
            ctx = commands.CommandContext(
                store=self.store,
                campaign_id=campaign.id,
                campaign_name=campaign.name,
                channel=channel,
                audience=audience,
                author_id=author.principal_id,
                author_is_dm=author_is_dm,
                ruleset=get_ruleset(campaign.ruleset),
                rng=self.rng,
                approvals_required=state.campaign_cfg.approvals_required,
                allow_self_approval=state.campaign_cfg.allow_self_approval,
                source_message_id=message.id,
                prefix=self.cfg.bot.command_prefix,
            )
            return commands.execute(ctx, body[len(self.cfg.bot.command_prefix) :])

        if state.binding.mode in DM_MODES and not author_is_dm:
            return None  # unreachable while the member audit passes; defence in depth
        return self._ask_model(state, channel, message, author, audience, author_is_dm)

    def _role(self, state: _ChannelState, principal_id: int) -> str:
        assert self.me is not None
        if principal_id == self.me.id:
            return "AI (you)"
        member = state.members.get(principal_id)
        if member is not None and member.kind == "agent":
            return "agent"
        if self.store.is_dm(state.binding.campaign.id, principal_id):
            return "DM"
        return "player" if state.binding.mode == "play" else "member"

    def _name(self, state: _ChannelState, principal_id: int) -> str:
        member = state.members.get(principal_id)
        return member.name if member and member.name else f"#{principal_id}"

    def _ask_model(
        self,
        state: _ChannelState,
        channel: str,
        message: Message,
        author: Member,
        audience: Audience,
        author_is_dm: bool,
    ) -> str:
        assert self.me is not None
        campaign = state.binding.campaign
        prior = [m for m in state.history if m.id != message.id]
        query = " ".join([message.body, *(m.body for m in prior[-4:])])
        memory = retrieval.select_context(
            self.store, campaign.id, audience, query, self.cfg.bot.retrieval_budget_chars
        )
        ruleset = get_ruleset(campaign.ruleset)
        workshop = state.binding.mode == "workshop"
        request = prompting.build_request(
            bot_name=self.me.name,
            base_prompt=self.cfg.prompts.system,
            mode_prompt=self.cfg.prompts.for_mode(state.binding.mode),
            campaign_name=campaign.name,
            campaign_prompt=state.campaign_cfg.prompt,
            ruleset_notes=ruleset.prompt_notes(),
            memory=memory.text,
            allow_proposals=workshop,
            history=[
                prompting.Line(
                    m.id, self._name(state, m.author_id), self._role(state, m.author_id), m.body
                )
                for m in prior
            ],
            trigger=prompting.Line(
                message.id, author.name, self._role(state, author.principal_id), message.body
            ),
            max_output_tokens=self.cfg.llm.max_output_tokens,
            temperature=self.cfg.llm.temperature,
        )
        started = self._mono()
        try:
            response = self.provider.chat(request)
        except LLMError as exc:
            log.error("channel %s: model call failed: %s", channel, exc.kind)
            return (
                f"I couldn't get an answer from the language model ({exc.kind}). Try again shortly."
            )
        log.info(
            "channel %s: model replied in %.1fs (in=%s out=%s tokens)",
            channel,
            self._mono() - started,
            response.input_tokens,
            response.output_tokens,
        )
        if self.cfg.bot.log_content:
            log.debug("model output: %r", response.text)

        text = response.text
        if not workshop:
            # Only the workshop records proposals. Elsewhere the block is just hidden.
            text, _, _ = P.extract_ai_proposals(text)
            return text or "(I had nothing to add.)"
        text, payloads, rejected = P.extract_ai_proposals(text)
        notes: list[str] = []
        for payload in payloads:
            pid = self.store.create_proposal(
                campaign.id,
                self.me.id,
                payload,
                origin="ai",
                source_channel=channel,
                source_message_id=message.id,
            )
            notes.append(f"#{pid} {P.title(payload)}")
        if notes:
            prefix = self.cfg.bot.command_prefix
            text += (
                "\n\n**Proposed (not canon yet):** "
                + "; ".join(notes)
                + f". Approve with `{prefix} approve <n>`, or `{prefix} show <n>` for details."
            )
        if rejected:
            log.info("channel %s: dropped %d malformed AI proposals", channel, rejected)
        return text or "(I had nothing to add.)"

    def _finalize(self, text: str) -> str:
        """Make any reply safe to post: no pings, no control chars, bounded length."""
        text = _CONTROL.sub("", neutralize_mentions(text)).strip() or "(empty reply)"
        limit = self.cfg.bot.reply_max_chars
        if len(text) > limit:
            text = text[: limit - 20].rstrip() + "\n…(truncated)"
        return text

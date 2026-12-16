"""Deterministic chat commands (`!rpg ...`). No model is involved.

Authority comes from config, never from chat: a command that changes campaign
memory needs (a) the author to be a configured DM of the campaign and (b) the
channel to be a DM channel (workshop or assistant mode) whose members are all
DMs. In a players' channel only read-only, player-safe commands work.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass

from conch_rpg.memory import proposals as P
from conch_rpg.memory.store import CampaignStore, Proposal, StoreError
from conch_rpg.memory.visibility import Audience
from conch_rpg.rules.base import RulesError, Ruleset

MAX_LIST = 25


@dataclass(frozen=True)
class CommandContext:
    store: CampaignStore
    campaign_id: int
    campaign_name: str
    channel: str
    audience: Audience  # what this channel may be shown
    author_id: int
    author_is_dm: bool
    ruleset: Ruleset
    rng: random.Random
    approvals_required: int
    allow_self_approval: bool
    source_message_id: int
    prefix: str


class CommandError(Exception):
    """A refusal shown to the person, verbatim."""


Handler = Callable[[CommandContext, str], str]


def _split_content(rest: str) -> tuple[str, str]:
    if "::" not in rest:
        raise CommandError("separate the content with `::`, e.g. `propose npc Name :: summary`")
    head, body = rest.split("::", 1)
    return head.strip(), body.strip()


def _kind_name(head: str, *, optional: bool = False) -> tuple[str, str] | None:
    head = head.strip()
    if not head:
        if optional:
            return None
        raise CommandError(
            f"name a kind and a name, e.g. `npc Kestrel Vane` (kinds: {', '.join(P.ENTITY_KINDS)})"
        )
    parts = head.split(maxsplit=1)
    kind = parts[0].lower()
    if kind not in P.ENTITY_KINDS:
        raise CommandError(f"unknown kind {parts[0]!r}; one of {', '.join(P.ENTITY_KINDS)}")
    if len(parts) < 2:
        raise CommandError(f"give the {kind} a name")
    return kind, parts[1].strip()


def _id(text: str) -> tuple[int, str]:
    parts = text.strip().lstrip("#").split(maxsplit=1)
    if not parts or not parts[0].isdigit():
        raise CommandError("give a proposal number, e.g. `approve 12`")
    return int(parts[0]), (parts[1] if len(parts) > 1 else "")


def _require_dm(ctx: CommandContext) -> None:
    if not ctx.author_is_dm:
        raise CommandError("only this campaign's DMs can do that")
    if ctx.audience is not Audience.DM:
        raise CommandError("that only works in the DMs' private channel")


def _propose(ctx: CommandContext, payload: dict[str, object]) -> str:
    try:
        pid = ctx.store.create_proposal(
            ctx.campaign_id,
            ctx.author_id,
            payload,
            source_channel=ctx.channel,
            source_message_id=ctx.source_message_id,
        )
    except P.ProposalError as exc:
        raise CommandError(str(exc)) from exc
    proposal = ctx.store.proposal(ctx.campaign_id, pid)
    assert proposal is not None
    return (
        f"Proposed #{pid}: {proposal.title}. Not canon yet — "
        f"`{ctx.prefix} approve {pid}` or `{ctx.prefix} reject {pid}`."
    )


# ---------------------------------------------------------------- handlers


def cmd_help(ctx: CommandContext, rest: str) -> str:
    p = ctx.prefix
    lines = [
        f"**Conch RPG** — campaign *{ctx.campaign_name}*. Mention me to talk; commands:",
        f"`{p} roll 3d6+2` · `{p} canon [kind]` · `{p} lore <kind> <name>` · `{p} status`",
    ]
    if ctx.audience is Audience.DM:
        lines += [
            "DM commands (this channel):",
            f"`{p} propose <kind> <name> :: <summary>` · `{p} secret <kind> <name> :: <text>` · "
            f"`{p} fact <kind> <name> :: <text>`",
            f"`{p} relate <kind> <name> > <kind> <name> :: <relation>` · "
            f"`{p} timeline <when> :: <text>`",
            f"`{p} proposals` · `{p} show <n>` · `{p} approve <n> [note]` · "
            f"`{p} reject <n> [reason]` · `{p} revise <n> :: <new text>`",
            f"`{p} reveal <kind> <name>` · `{p} session start [title]` · `{p} session end` · "
            f"`{p} summary <session> :: <text>` · `{p} event [dm:] <text>`",
            f"Kinds: {', '.join(P.ENTITY_KINDS)}. Nothing I suggest is canon until a DM approves.",
        ]
    return "\n".join(lines)


def cmd_status(ctx: CommandContext, rest: str) -> str:
    counts = ctx.store.counts(ctx.campaign_id)
    session = ctx.store.current_session(ctx.campaign_id)
    running = f"session {session['number']} running" if session else "no session running"
    if ctx.audience is Audience.PLAYERS:
        n = len(ctx.store.entities(ctx.campaign_id, Audience.PLAYERS))
        return f"*{ctx.campaign_name}* — {n} known things in the world; {running}."
    return (
        f"*{ctx.campaign_name}* (ruleset `{ctx.ruleset.name}`) — {counts['entities']} canon "
        f"entities, {counts['facts']} facts, {counts['pending']} pending proposals, "
        f"{counts['sessions']} sessions; {running}."
    )


def cmd_roll(ctx: CommandContext, rest: str) -> str:
    try:
        return ctx.ruleset.roll(rest or "3d6", ctx.rng).describe()
    except RulesError as exc:
        raise CommandError(str(exc)) from exc


def cmd_canon(ctx: CommandContext, rest: str) -> str:
    kind = rest.strip().lower() or None
    if kind and kind not in P.ENTITY_KINDS:
        raise CommandError(f"unknown kind; one of {', '.join(P.ENTITY_KINDS)}")
    entities = ctx.store.entities(ctx.campaign_id, ctx.audience, kind)
    if not entities:
        return "Nothing in canon yet." if kind is None else f"No {kind} in canon yet."
    lines = [
        f"- [{e.kind}] **{e.name}**"
        + (" (hidden from players)" if e.visibility == "dm" and ctx.audience is Audience.DM else "")
        + (f" — {e.summary[:120]}" if e.summary else "")
        for e in entities[:MAX_LIST]
    ]
    more = f"\n…and {len(entities) - MAX_LIST} more" if len(entities) > MAX_LIST else ""
    return "Canon:\n" + "\n".join(lines) + more


def cmd_lore(ctx: CommandContext, rest: str) -> str:
    kn = _kind_name(rest)
    assert kn
    entity = ctx.store.find_entity(ctx.campaign_id, ctx.audience, *kn)
    if entity is None:
        return f"I don't know of a {kn[0]} called {kn[1]}."
    from conch_rpg.engine.retrieval import render_entity

    facts = [f for f in ctx.store.facts(ctx.campaign_id, ctx.audience) if f.entity_id == entity.id]
    return render_entity(entity, facts, ctx.audience)


def cmd_propose(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    head, summary = _split_content(rest)
    kn = _kind_name(head)
    assert kn
    return _propose(
        ctx,
        {
            "op": "upsert_entity",
            "kind": kn[0],
            "name": kn[1],
            "summary": summary,
            "visibility": "dm",
        },
    )


def _fact(ctx: CommandContext, rest: str, visibility: str) -> str:
    _require_dm(ctx)
    head, text = _split_content(rest)
    kn = _kind_name(head, optional=True)
    entity = {"kind": kn[0], "name": kn[1]} if kn else None
    return _propose(
        ctx, {"op": "add_fact", "entity": entity, "text": text, "visibility": visibility}
    )


def cmd_secret(ctx: CommandContext, rest: str) -> str:
    return _fact(ctx, rest, "dm")


def cmd_fact(ctx: CommandContext, rest: str) -> str:
    return _fact(ctx, rest, "players")


def cmd_relate(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    head, relation = _split_content(rest)
    if ">" not in head:
        raise CommandError("use `relate <kind> <name> > <kind> <name> :: <relation>`")
    left, right = head.split(">", 1)
    a, b = _kind_name(left), _kind_name(right)
    assert a and b
    kind, _, description = relation.partition("|")
    return _propose(
        ctx,
        {
            "op": "add_relationship",
            "from": {"kind": a[0], "name": a[1]},
            "to": {"kind": b[0], "name": b[1]},
            "kind": kind.strip(),
            "description": description.strip(),
            "visibility": "dm",
        },
    )


def cmd_timeline(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    when, text = _split_content(rest)
    return _propose(ctx, {"op": "add_timeline", "when": when, "text": text, "visibility": "dm"})


def _describe(p: Proposal) -> str:
    who = "AI" if p.origin == "ai" else f"principal {p.author_id}"
    payload = p.payload
    lines = [f"#{p.id} [{p.status}] {p.title} — by {who}"]
    for key in ("summary", "text", "description", "secret"):
        if payload.get(key):
            label = "secret (DM only)" if key == "secret" else key
            lines.append(f"  {label}: {payload[key]}")
    for key, value in (payload.get("details") or {}).items():
        lines.append(f"  {key.replace('_', ' ')}: {value}")
    return "\n".join(lines)


def cmd_proposals(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    pending = ctx.store.proposals(ctx.campaign_id, "pending", limit=MAX_LIST)
    if not pending:
        return "No pending proposals."
    return "Pending proposals:\n" + "\n".join(
        f"- #{p.id} {p.title}" + (" (AI)" if p.origin == "ai" else "") for p in pending
    )


def cmd_show(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    pid, _ = _id(rest)
    p = ctx.store.proposal(ctx.campaign_id, pid)
    if p is None:
        raise CommandError(f"there is no proposal #{pid} in this campaign")
    return _describe(p)


def _vote(ctx: CommandContext, rest: str, vote: str) -> str:
    _require_dm(ctx)
    pid, note = _id(rest)
    try:
        status, approvals = ctx.store.vote(
            ctx.campaign_id,
            pid,
            ctx.author_id,
            vote,
            required=ctx.approvals_required,
            allow_self=ctx.allow_self_approval,
            note=note,
        )
    except StoreError as exc:
        raise CommandError(str(exc)) from exc
    p = ctx.store.proposal(ctx.campaign_id, pid)
    assert p is not None
    if status == "approved":
        return f"Approved #{pid}: {p.title} is now canon."
    if status == "rejected":
        return f"Rejected #{pid}: {p.title}."
    return f"Recorded your approval of #{pid} ({approvals} of {ctx.approvals_required} needed)."


def cmd_approve(ctx: CommandContext, rest: str) -> str:
    try:
        return _vote(ctx, rest, "approve")
    except P.ProposalError as exc:
        raise CommandError(f"cannot apply: {exc}") from exc


def cmd_reject(ctx: CommandContext, rest: str) -> str:
    return _vote(ctx, rest, "reject")


def cmd_revise(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    head, text = _split_content(rest)
    pid, _ = _id(head)
    old = ctx.store.proposal(ctx.campaign_id, pid)
    if old is None:
        raise CommandError(f"there is no proposal #{pid} in this campaign")
    payload = dict(old.payload)
    field = {"upsert_entity": "summary", "add_relationship": "description"}.get(
        payload["op"], "text" if payload["op"] != "session_summary" else "summary"
    )
    payload[field] = text
    try:
        new_id = ctx.store.supersede(
            ctx.campaign_id,
            pid,
            ctx.author_id,
            payload,
            source_channel=ctx.channel,
            source_message_id=ctx.source_message_id,
        )
    except (StoreError, P.ProposalError) as exc:
        raise CommandError(str(exc)) from exc
    return f"#{pid} replaced by #{new_id} with your revision. `{ctx.prefix} approve {new_id}`?"


def cmd_reveal(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    kn = _kind_name(rest)
    assert kn
    try:
        entity = ctx.store.reveal(ctx.campaign_id, ctx.author_id, *kn)
    except StoreError as exc:
        raise CommandError(str(exc)) from exc
    return (
        f"{entity.name} is now known to players (its summary and player facts; "
        "secrets and DM notes stay hidden)."
    )


def cmd_session(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    action, _, title = rest.strip().partition(" ")
    try:
        if action == "start":
            number = ctx.store.start_session(
                ctx.campaign_id, P.clean_text(title, "title", limit=P.MAX_NAME, required=False)
            )
            return f"Session {number} started."
        if action == "end":
            number = ctx.store.end_session(ctx.campaign_id)
            return (
                f"Session {number} ended. Record what happened with "
                f"`{ctx.prefix} summary {number} :: ...`."
            )
    except (StoreError, P.ProposalError) as exc:
        raise CommandError(str(exc)) from exc
    raise CommandError("`session start [title]` or `session end`")


def cmd_summary(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    head, text = _split_content(rest)
    if not head.isdigit():
        raise CommandError("`summary <session number> :: <text>`")
    return _propose(ctx, {"op": "session_summary", "session": int(head), "summary": text})


def cmd_event(ctx: CommandContext, rest: str) -> str:
    _require_dm(ctx)
    text = rest.strip()
    visibility = "players"
    if text.lower().startswith("dm:"):
        visibility, text = "dm", text[3:].strip()
    try:
        ctx.store.log_event(ctx.campaign_id, ctx.author_id, text, visibility)
    except P.ProposalError as exc:
        raise CommandError(str(exc)) from exc
    return "Event logged" + (" (DM only)." if visibility == "dm" else ".")


COMMANDS: dict[str, Handler] = {
    "help": cmd_help,
    "status": cmd_status,
    "roll": cmd_roll,
    "canon": cmd_canon,
    "lore": cmd_lore,
    "propose": cmd_propose,
    "secret": cmd_secret,
    "fact": cmd_fact,
    "relate": cmd_relate,
    "timeline": cmd_timeline,
    "proposals": cmd_proposals,
    "show": cmd_show,
    "approve": cmd_approve,
    "reject": cmd_reject,
    "revise": cmd_revise,
    "reveal": cmd_reveal,
    "session": cmd_session,
    "summary": cmd_summary,
    "event": cmd_event,
}


def execute(ctx: CommandContext, text: str) -> str:
    """Run one command line (without the prefix). Always returns text to post."""
    name, _, rest = text.strip().partition(" ")
    if not name:
        return cmd_help(ctx, "")
    handler = COMMANDS.get(name.lower())
    if handler is None:
        return f"Unknown command {name[:30]!r}. Try `{ctx.prefix} help`."
    try:
        return handler(ctx, rest.strip())
    except CommandError as exc:
        return f"Can't do that: {exc}"

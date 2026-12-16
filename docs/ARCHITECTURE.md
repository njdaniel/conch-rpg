# Architecture

## Boundaries

Three independently deployable projects, each owning one thing:

| Project | Owns | conch-rpg's relationship |
|---|---|---|
| **Conch** | identity, permissions, channels, messages, voice | conch-rpg is an *ordinary API client* holding one agent credential. It changes nothing in Conch. |
| **Conch RPG** (this repo) | the AI DM, campaign memory, rulesets | — |
| **Chart Room** (future) | visual tabletop: maps, drawing, tokens, boards | none yet. The seam is campaign memory: a later read-only export or API (see ROADMAP phase 5). |

conch-rpg runs as its own process next to `conchd` (or on another host). `conchd` needs
no change and no new dependency to host it. If conch-rpg stops, Conch is unaffected.

## Components

```
                 ┌───────────────────────── conch-rpg process ─────────────────────────┐
 conchd  ◀─REST─▶│ conch/client   ──▶ engine/bot ──▶ engine/commands ──▶ memory/store  │──▶ SQLite
 (agent          │  (HTTP, poll)        │   │           (deterministic)      ▲          │   (0600)
  credential)    │                      │   └──▶ engine/retrieval ───────────┘          │
                 │                      │          (audience-filtered)                 │
                 │                      └──▶ engine/prompting ──▶ llm/providers ───────│──▶ Ollama / OpenAI-
                 │                               (fixed safety rules,   (no tools)     │    compatible / Anthropic
                 │                                boundary tags)                       │
                 │                      rules/  (dice; ruleset seam)                   │
                 └─────────────────────────────────────────────────────────────────────┘
```

| Module | Responsibility |
|---|---|
| `config.py` | Strict TOML config. The authority for channel bindings, modes and DM rosters. Secrets only from env or 0600 files. |
| `conch/client.py` | The four Conch routes used (whoami, list, post, members). No redirects, no proxy env. |
| `conch/fake.py` | In-memory `conchd` stand-in for tests and `conch-rpg sim`, with conchd's refusals. |
| `conch/mentions.py` | Conch's mention rule, implemented from its spec and checked against Conch's golden table. |
| `engine/bot.py` | Per-message pipeline: filter → trigger → claim → rate limit → audience → command or model → post. |
| `engine/commands.py` | `!rpg …` commands. Pure code; the only path besides approval that writes memory. |
| `engine/retrieval.py` | Chooses which memory goes in a prompt, under a budget. |
| `engine/prompting.py` | Builds the request: fixed safety rules + configurable prompts + memory + tagged transcript. |
| `llm/` | One `Provider` interface; httpx adapters; `MockProvider` for tests. |
| `memory/` | SQLite schema, migrations, the store, proposal validation, audiences. |
| `rules/` | Ruleset interface; `freeform` (dice only). Homebrew goes here. |

## Message pipeline

For each new message in a bound channel (polled with `GET /v2/channels/{c}/messages?after=`):

1. **Filter.** Skip our own messages, tombstones, whispers/nets (not supported yet), and
   agents (unless `reply_to_agents`).
2. **Trigger.** Act only on `!rpg …`, an `@mention` of the bot's Conch name, or a reply in a
   thread the bot already answered. Everything else is just context.
3. **Freshness and once-only.** Drop triggers older than `max_trigger_age_seconds`. Claim the
   message in `triggers` (primary key channel+message); a claimed message is never answered
   again, even after a crash or restart.
4. **Rate limit.** Sliding window per process (`max_replies_per_minute`).
5. **Audience.** A workshop/assistant channel gets the **DM** audience only if Conch's member
   list shows nobody but configured DMs and the bot; otherwise the bot posts one warning and
   refuses DM content. A play channel always gets the **PLAYERS** audience.
6. **Command or model.** Commands run as code. Otherwise retrieval selects memory for that
   audience, the prompt is built, and the model is called (no tools).
7. **Proposals.** In the workshop, a `<proposals>` block in the model output is parsed,
   validated, stored as pending proposals (DM-only) and stripped from the visible reply.
8. **Post.** The reply is sanitized (no `@` pings, no control/bidi characters, length cap) and
   posted as a **thread reply** on the trigger's root.

The cursor advances after each message, so a crash mid-batch re-reads from there; step 3
keeps that from producing duplicate replies.

## Data model

One SQLite file (`memory/db.py` holds the schema; migrations by `PRAGMA user_version`).

| Table | Holds | Visibility |
|---|---|---|
| `campaigns`, `channel_bindings`, `campaign_dms` | synced from config at every start | — |
| `entities` | world, region, location, faction, npc, pc, quest, encounter, item, lore, deity, creature, other — name, summary, details (JSON) | `dm` until a DM runs `reveal` |
| `facts` | lore, secrets, NPC knowledge — optionally about an entity | per fact (`secret` = `dm`) |
| `relationships` | entity ↔ entity (e.g. "is secretly allied with") | per row |
| `timeline` | in-world history | per row |
| `sessions`, `events` | play sessions and what happened | events per row |
| `proposals`, `proposal_votes` | brainstorming awaiting a decision; one vote per DM | DM-only |
| `canon_log` | every change to canon; append-only (triggers refuse UPDATE/DELETE) | DM-only |
| `channel_cursors`, `triggers` | bot bookkeeping | — |

**Isolation** is structural: every content row has `campaign_id`, and entity references are
composite foreign keys `(campaign_id, entity_id)`, so a row cannot point across campaigns.

**Visibility** is filtered in SQL on every read (`Audience.DM` → `dm, players`;
`Audience.PLAYERS` → `players`). A fact about an unrevealed entity is hidden even if the fact
says `players`. When an entity is revealed, players see its summary and player facts —
never its `details` (personality, motivations: DM working notes) or `dm` facts.

### Canon vs brainstorming

Nothing reaches canon except through `CampaignStore.vote()` (approval of a validated
proposal) or `reveal()`. Both write `canon_log` in the same transaction. The model can only
create *pending* proposals, always with `dm` visibility. `approvals_required` (default 1) and
`allow_self_approval` (default true) are per campaign; a single reject rejects.

## Ruleset seam

`rules/base.py` defines `Ruleset` (`roll`, `check`, `prompt_notes`). The model never computes
mechanics: `prompt_notes()` tells it not to, and commands call the ruleset. Only `freeform`
exists (generic dice; every check is the DM's call). No D&D assumptions anywhere. The
homebrew GURPS-inspired system will be a second `Ruleset` once its documents are in hand —
character sheets, skill checks and combat then become code with tests.

## Why polling

`GET /v2/channels/{c}/messages?after=` every 2 s per channel is simple, restart-safe (the
cursor is ours, in SQLite) and needs no WebSocket dependency. The live socket
(`/v2/ws`) is a later optimization; under ADR-023 it is also where Conch will gate what a
profiled bot may see (see DECISIONS OD-1).

## Language

Python 3.12, one runtime dependency (`httpx`). See DECISIONS AD-1 for the evaluation.

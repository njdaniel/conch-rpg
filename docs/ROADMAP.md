# Roadmap

Each phase ships something usable and keeps conch-rpg independently deployable.
Experimental pieces stay behind `[experimental]` flags until promoted.

## Phase 1 — Collaborative workshop (milestone 1) ✅

- Conch REST client as an agent principal; polling with a persistent cursor.
- Workshop and assistant modes in private DM channels; play mode experimental.
- SQLite campaign memory: entities, facts/secrets, relationships, timeline, sessions,
  events; proposals with DM votes; append-only canon log; multi-campaign isolation.
- Audience-filtered retrieval; secrets barrier; DM-channel membership audit.
- Providers: Ollama, OpenAI-compatible, Anthropic, mock. Configurable prompts.
- Loop prevention, at-most-once replies, rate limits, mention neutralization.
- `run`, `check`, `sim`, `export`. CI; unit, scenario and real-`conchd` integration tests.

**Acceptance:** two DMs build a world with the AI in a private Conch channel; after a
restart the AI still knows it. (`tests/test_acceptance.py`; `scripts/integration/`.)

## Phase 2 — Better collaboration and continuity

- AI-drafted structured edits beyond entities (facts, relationships, timeline) via the
  proposal block; `!rpg draft <request>` for a focused proposal.
- Session tooling: `!rpg recap` (model-drafted session summary → proposal), session event
  capture in assistant mode.
- Conch sessions/runs for presence and a visible "thinking" state; cancel via interventions.
- Retrieval upgrade: SQLite FTS5 and optional local embeddings; aliases for entities.
- Per-campaign spend/latency budgets; provider fallback (local → hosted, if consented).

## Phase 3 — Align with Conch's chatbot platform (after ADR-023 is accepted)

- Adopt `conch.bot_profile.v1` (disclosure), the trigger-bound context route and
  server-enforced at-most-once (SB1–SB9); drop the reliance on broad `messages.read`.
- Consider running as a `conch-bots` profile or an extension module per #2956, with
  conch-rpg's memory as the module's own store (OD-2).
- `/v2/ws` live delivery instead of polling.

## Phase 4 — Rules engine (needs the owner's ruleset documents, OD-7)

- Homebrew GURPS-inspired `Ruleset`: attributes, skills, success rolls, modifiers.
- Character sheets as structured data; `!rpg check <pc> <skill> [mod]` resolved by code.
- Combat: initiative/turn order, attacks, defences, damage — code, with tests; the model
  narrates results it is given, never computes them.

## Phase 5 — Active Dungeon Master and table play

- Promote play mode: NPC roleplay with per-NPC voice/knowledge boundaries (each NPC sees
  only what it would know), scene state, player-facing recaps.
- Whisper support with audience-correct context (private player ↔ GM exchanges).
- Chart Room seam: read-only export of locations/tokens/scene state for the visual tabletop.

## Phase 6 — Voice (needs Conch's voice-bot ADR, #2937 / ADR-023 §10)

- Listen in a Conch voice room only when explicitly invited; STT → engine → TTS.
- Distinct synthesized NPC voices (local TTS first).
- Daily-use companion learnings from #2957.

## Deferred

Marketplace packaging (#2956), graphical UIs, payments.

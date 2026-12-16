# Decisions

Two kinds: **AD** — architectural decisions taken for milestone 1 (reversible; listed so
they are not re-litigated by accident), and **OD** — decisions that are the **owner's**,
each with a recommendation. Nothing in an OD is assumed approved.

## Owner decisions (awaiting sign-off)

### OD-1 Run as an unprofiled Conch agent before ADR-023 is accepted

Conch's chatbot design (ADR-023, *Proposed*; design `docs/design/server-chatbots.md`) says
server bots will be **profiled** agents whose content flow `conchd` gates: frames only for
messages that invoke the bot, invoker-bounded context through one route, one reply per
trigger enforced by the server. None of that is built, and ADR-023 says no child issue of
#2915 starts before it is accepted.

conch-rpg does not wait. It is an ordinary **unprofiled** agent, governed by its manifest
alone — which ADR-023 §1.3 explicitly leaves untouched. Consequence: Conch lets it read
**every** channel-wide message in its bound channels, not just invoking ones. conch-rpg
narrows itself (worker-side, like ADR-023's [W] rules): triggers only, per-message
at-most-once, DM-channel membership audit.

*Recommendation:* approve as the interim mode, limited to dedicated private channels. When
SB1–SB9 land, move to a bot profile and the context route (ROADMAP phase 3).

### OD-2 conch-rpg keeps persistent memory; ADR-023 N8 says bots keep none

N8 ("memory: none in phases 1 to 3") applies to `conch-bots`. conch-rpg's purpose is
memory. It stores **DM-approved campaign content, pending proposals, events and session
summaries** — not raw chat transcripts (recent messages are held in RAM only).

*Recommendation:* treat conch-rpg as a separate product with its own, disclosed store (as
#2956's "Conch RPG reference module" implies), not as a `conch-bots` bot. Revisit when
ADR-023 phase 4 (memory, SB13) is designed, so the two don't diverge.

### OD-3 Consent for hosted LLMs

ADR-023 N4 wants per-channel opt-in bound to the provider, plus author vetoes, all enforced
by `conchd` — for profiled bots, later. For conch-rpg today, consent is the operator's
`allow_hosted = true` in config. In a DM channel, secrets then go to the provider.

*Recommendation:* default local (Ollama) as now; for hosted, require the DMs of that
campaign to agree out of band and record it in the campaign's config comment. Decide
whether play channels may ever use a hosted model before players are told.

### OD-4 Disclosure that the bot is an AI

No `conch.bot_profile.v1` yet, so Conch shows conch-rpg as a plain agent.

*Recommendation:* name the agent so it is obvious (`gm-ai`); the model is instructed to say
it is an AI when asked. Adopt the profile when Conch ships it.

### OD-5 Language: Python (see AD-1)

Conch is Go and ADR-023's worker will be Go. conch-rpg is Python. *Recommendation:* approve
Python for conch-rpg; the contract is held by tests (golden mention table, real-`conchd`
integration script), not by sharing `pkg/schema`.

### OD-6 License

Not chosen; the repo is unlicensed (all rights reserved) until you pick. Conch is AGPL-3.0;
conch-rpg copies no Conch code and talks to it only over its network API.

### OD-7 Ruleset documents

Please provide the homebrew GURPS-inspired rules (attributes, skills, success rolls,
modifiers, combat, damage, character sheet). Until then only system-neutral dice exist and
the model is told not to invent mechanics.

### OD-8 Approval policy

Default: one DM approval makes a proposal canon; DMs may approve their own proposals; any
reject rejects. Per campaign: `approvals_required`, `allow_self_approval`. *Recommendation:*
keep the default for a two-DM table; use 2 + no-self for larger groups.

### OD-9 Remote repository

The repo is local (`git init`, no remote). *Recommendation:* create
`github.com/njdaniel/conch-rpg` (private) and push `main`; CI is ready for it.

## Architectural decisions (taken)

### AD-1 Python 3.12, one runtime dependency

Evaluated against Go. **Python** wins for this repo: the LLM, speech (STT/TTS for later
voice) and data tooling is richest there; prototyping speed matters most now; `sqlite3`
and `tomllib` are in the standard library. Costs accepted: no compile-time sharing of
Conch's `pkg/schema` (mitigated by contract tests), and a separate toolchain from Conch.
Runtime dependency: `httpx` only (no vendor LLM SDKs, mirroring ADR-023 N16). Dev: pytest,
ruff, mypy --strict. Packaging: uv.

### AD-2 REST polling client, not MCP, not `conch-adapter`

See docs/conch-integration.md. REST is Conch's primary API; polling with our own cursor is
restart-safe; `conch-adapter` cannot give trustworthy author identity to a subprocess.

### AD-3 Config is the authority; SQLite holds content

Bindings, modes and DM rosters live in the operator's config and are synced on start;
nothing in chat can grant authority.

### AD-4 Canon only through validated, approved proposals

The model never writes canon. Proposals are a closed set of operations validated twice.

### AD-5 Secrets barrier in SQL

Audience filtering in the store, not in prompt instructions.

### AD-6 Worker-side loop controls

At-most-once per message (DB key), triggers only, agents ignored, rate limit, `@`
neutralization — mirroring `conch-adapter` and ADR-023's worker rules.

### AD-7 Deterministic mechanics behind a `Ruleset`

Dice/checks are code; the model is told not to compute them.

### AD-8 Experimental features are opt-in

Play (Active DM) mode requires `[experimental] active_dm = true`, consistent with Conch
#2963's direction (disabled features do nothing).

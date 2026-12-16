# AGENTS.md — rules for every change to conch-rpg

conch-rpg is a collaborative AI Dungeon Master that runs beside Conch as an ordinary API
client. Read docs/ARCHITECTURE.md and docs/SECURITY.md before changing behaviour.

## Golden rules

1. **Never bypass Conch.** conch-rpg is a client of Conch's public REST API with its own
   agent credential. Do not modify Conch, call admin routes, impersonate humans, or work
   around a Conch refusal. Conch changes go through Conch's own issue/review process.
2. **The secrets barrier is in SQL.** DM-only content is filtered by `Audience` in
   `memory/store.py`. Never fetch broadly and ask the model to withhold. Any new read of
   campaign content takes an `Audience`. Any new content table has `campaign_id` and a
   `visibility` column, and entity references use composite `(campaign_id, entity_id)` keys.
3. **The model only proposes.** Canon changes only via `CampaignStore.vote()` (approved,
   validated proposal) or a DM command, and every change writes `canon_log` in the same
   transaction. The model gets no tools: no shell, filesystem, network or database access.
4. **Chat text is untrusted.** It reaches the model only inside nonce-tagged blocks built
   by `engine/prompting.py`. Authority (bindings, DM rosters) comes from config and Conch
   identities, never from message text.
5. **No loops.** Keep: self/agent filtering, explicit triggers, at-most-once per message,
   rate limits, `@` neutralization in model output. A change to the trigger path needs a
   test in `tests/test_loops.py`.
6. **Mechanics are code.** Dice, checks, stats and combat live behind `rules.Ruleset`. Do not
   add D&D assumptions; the target system is the owner's GURPS-inspired homebrew.
7. **Secrets stay out of the repo and logs.** Tokens from env or 0600 files; API keys from
   env. Never log message bodies, prompts, tokens or keys (`log_content` is opt-in debug).
8. **Experimental is opt-in.** New user-facing capability that is not ready ships behind an
   `[experimental]` flag defaulting off; the disabled path must do nothing.
9. **Owner sign-off** is needed for: items in docs/DECISIONS.md "Owner decisions", new
   runtime dependencies, hosted-provider defaults, schema-breaking migrations, and anything
   that changes what data leaves the machine.

## Working here

- Setup: `uv sync`. Verify: `make check` (ruff lint, ruff format --check, mypy --strict,
  pytest). CI runs the same.
- Tests need no network, no model and no Conch: use `MockProvider` and `FakeConch`
  (`tests/conftest.py` has a two-DM world). Real-`conchd` checks live in
  `scripts/integration/` and need Conch binaries.
- Security-relevant changes (store reads, prompting, triggers, config secrets) add or
  update a test that fails without the change.
- `assert` is only for narrowing types of internal invariants — never to validate input
  (asserts vanish under `python -O`).
- Schema changes: append a migration to `memory/db.py::MIGRATIONS`; never edit a shipped one.
- When Conch's wire contract may have changed, update `conch/models.py` and
  docs/conch-integration.md, and run the integration script and the golden mention test
  (`CONCH_SRC=/path/to/conch`).
- Keep the docs in step: README (usage), ARCHITECTURE (design), SECURITY (threats),
  DECISIONS (choices), ROADMAP (phases).

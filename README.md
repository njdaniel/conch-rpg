# Conch RPG

A collaborative AI Dungeon Master that lives in [Conch](https://github.com/njdaniel/conch)
channels. Several human DMs build a campaign world together with the AI in a private
channel; the AI remembers it — across restarts — in a local SQLite database, keeps
approved **canon** apart from **brainstorming**, and never shows DM secrets to players.

> **Status: milestone 1 (prototype).** Text only. Workshop and DM-assistant modes work;
> the Active-DM (narrator) mode is experimental and off by default. No game-system
> mechanics yet beyond dice: the owner's homebrew ruleset will be added once its
> documents are available. See [docs/ROADMAP.md](docs/ROADMAP.md).

```
alice ▸ !rpg propose world The Shattered Coast :: Storm-broken coast of drowned towns,
        ruled by the Tide Council.
gm    ▸ Proposed #1: world: The Shattered Coast. Not canon yet — `!rpg approve 1` …
bob   ▸ !rpg approve 1
gm    ▸ Approved #1: world: The Shattered Coast is now canon.
bob   ▸ @gm we need an innkeeper near the ford, someone with something to hide
gm    ▸ Kestrel Vane runs the Drowned Lantern … (prose)
        **Proposed (not canon yet):** #2 npc: Kestrel Vane. Approve with `!rpg approve <n>` …
alice ▸ !rpg approve 2
        … (restart conch-rpg) …
bob   ▸ @gm what does Kestrel know about the missing shipment?
gm    ▸ (answers from canon, including the DM-only secret — this is the DMs' channel)
```

## What it does

| Mode | Where | What |
|---|---|---|
| **Workshop** | private DM channel | Brainstorm with the AI. Its ideas become *proposals*; only a DM's approval makes them canon. |
| **Assistant** | private DM channel | Fast, terse help during play: recall canon, suggest dialogue and complications. |
| **Play** (experimental) | table channel | Narrates to players using **player-visible** memory only. Opt-in: `[experimental] active_dm = true`. |

- **Persistent campaign memory** (SQLite): worlds, regions, locations, factions, NPCs, PCs,
  quests, encounters, items, lore, relationships, timeline, sessions, events, DM-only
  secrets — and every proposal, vote and change to canon (append-only log).
- **Relevant context, not the whole database:** each prompt gets the entities that match
  the conversation, within a size budget.
- **Interchangeable models:** local Ollama (default), any OpenAI-compatible server
  (llama.cpp, vLLM, LM Studio …), or Anthropic. Hosted providers need explicit consent.
- **Configurable prompts** per deployment, per mode and per campaign; the safety rules
  are fixed and always applied.
- **Deterministic mechanics:** dice are rolled by code (`!rpg roll 3d6+2`), never by the model.

## Install

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
git clone <this repo> conch-rpg && cd conch-rpg
uv sync
uv run conch-rpg --help
```

Try it offline first — a simulated Conch channel with two DMs, `alice` and `bob`:

```sh
uv run conch-rpg sim --mock            # mock model, no network
uv run conch-rpg sim --config config.toml   # your configured model
```

Run it twice with the same `--db` to see the world survive a restart.

## Connect to Conch

1. An operator creates an **agent principal** for the bot, a private channel for the DMs,
   a narrow manifest and a credential — [docs/conch-setup.md](docs/conch-setup.md) has the
   exact commands.
2. Copy [examples/config.toml](examples/config.toml) to `config.toml` (git-ignored), set the
   channel names and the DMs' Conch principal ids, and save the token to a `chmod 600` file.
3. Check, then run:

   ```sh
   uv run conch-rpg check --config config.toml   # validates access and channel membership
   uv run conch-rpg run   --config config.toml
   ```

Talk to it by `@mention`, with `!rpg <command>`, or by replying in a thread it answered.
`!rpg help` lists the commands.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — components, data model, request flow, boundaries
- [docs/SECURITY.md](docs/SECURITY.md) — threat model and the controls that answer it
- [docs/conch-setup.md](docs/conch-setup.md) — operator setup in Conch
- [docs/conch-integration.md](docs/conch-integration.md) — the exact Conch contract used
- [docs/DECISIONS.md](docs/DECISIONS.md) — decisions taken, and those waiting for the owner
- [docs/ROADMAP.md](docs/ROADMAP.md) — phased plan

## Development

```sh
make check     # ruff lint + format check, mypy --strict, pytest
make test      # tests only
```

See [AGENTS.md](AGENTS.md) for the rules every change follows.

## License

MIT — see [LICENSE](LICENSE).

# CLAUDE.md

Follow [AGENTS.md](AGENTS.md): its golden rules apply to every change in this repo.

Quick reference:

- `make check` before declaring work done; `make test` for tests only.
- Offline try-out: `uv run conch-rpg sim --mock`.
- Design: docs/ARCHITECTURE.md. Threats and controls: docs/SECURITY.md.
- Decisions that belong to the owner are listed in docs/DECISIONS.md: do not act on them
  without explicit approval.
- Conch is a separate repo with its own review gates (approval-path, schema-change,
  security-reviewer). Never change it from here.

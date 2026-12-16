# The Conch contract conch-rpg uses

Inspected against Conch `main` at `3da85403` (2026-12-15). Conch is schema-first
(`pkg/schema`); conch-rpg mirrors only what it needs, in `src/conch_rpg/conch/models.py`.

## Routes

| Route | Conch gate | Used for |
|---|---|---|
| `GET /v1/whoami` → `WhoAmIResponseV1 {id, kind, name, role}` | credential | Our id and name (mentions); refuse to run as a human. |
| `GET /v2/channels/{name}/messages?after=&limit=≤100&order=asc` → `ListMessagesResponseV2 {messages, next_after}` | membership + `messages.read` + `read` | Polling. Follow `next_after` until 0. |
| `GET /v2/channels/{name}/messages?order=desc&limit=N` | same | Seeding cursor and context at start. |
| `POST /v2/channels/{name}/messages` `{body, thread_root_id?}` → `201 {message: MessageV2}` | membership + `messages.post` + `post` | Replies, always as thread replies. |
| `GET /v1/channels/{name}/members` → `{members: [ChannelMemberV1 {principal_id, name, kind}]}` | membership | Author kind (human/agent) and the DM-channel audit. |

Errors are `Error {code, message, retry_after_seconds?}`, with `Retry-After` on 429.
A non-member gets `404 channel_not_found`. Threads are one level deep; a reply takes its
root's audience.

`MessageV2` fields used: `id`, `channel_id`, `author_id`, `created_at`, `body`,
`thread_root_id`, `audience` (non-null → whisper/net: ignored), `removed` (tombstone:
ignored), `edited_at`. Unknown fields are tolerated (Conch adds fields additively).

## Rules mirrored

- **Mentions:** `schema.Mentions` (`pkg/schema/mention.go`). Reimplemented from its spec
  (Conch is AGPL-3.0; no code copied). `CONCH_SRC=/path/to/conch pytest tests/test_mentions.py`
  checks it against Conch's golden table `pkg/schema/testdata/rules/mentions.json`
  (136/136 pass at the commit above).
- **Reference-adapter policies** (`internal/adapter`): self-filter, humans-only by default,
  reply caps, backlog fast-forward on first start, never widening a scoped reply.

## Not used, deliberately

- **MCP** (`/mcp`): REST is the primary API and avoids an MCP client dependency.
- **`conch-adapter`**: its subprocess mode runs a command per reply and passes only a
  flattened prompt, without trustworthy author identity, which conch-rpg needs to tell DMs
  from players. ADR-023 also chose "share libraries, not a binary" with it.
- **Sessions/runs/interventions** (presence and cancel): useful later (ROADMAP phase 2);
  they need `sessions.manage` and `runs.manage`, which the minimal manifest omits.
- **`/v2/ws`**: polling suffices for now.
- **Whispers and nets**: conch-rpg ignores them until an audience-correct design exists
  (ADR-023 N9 excludes nets for the same reason).

## Testing against a real conchd

`scripts/integration/` starts a disposable `conchd` (binaries you build from Conch) on port
18089 with a scratch data dir, provisions principals, and drives conch-rpg through the
milestone scenarios over real HTTP. See its README.

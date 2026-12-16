# Security model

conch-rpg feeds untrusted chat text to a language model and holds campaign secrets. This
page lists what it protects, from whom, and how. Each control named here has a test.

## Assets

1. **DM-only content**: secrets, unrevealed entities, DM notes, proposals.
2. **The Conch agent credential**: it can read and post in the bound channels.
3. **LLM provider keys** (hosted providers only).
4. **Campaign integrity**: canon changes only when a DM decides.

## Actors

| Actor | Can | Cannot (by design) |
|---|---|---|
| Configured DM | command, approve, talk to the AI in DM channels | change bindings or the DM roster from chat |
| Player in a play channel | talk to the AI; read-only commands (`roll`, `canon`, `lore`) | see DM content; run DM commands |
| Anyone else in a bound channel | be read as context | trigger DM content: a DM channel with them in it is refused |
| Another bot/agent | — | trigger replies (ignored unless `reply_to_agents`) |
| The model | produce text and *pending* proposals | run code, read files, use the network, write canon, @mention anyone |

## Controls

**Disclosure (the secrets barrier).** DM-only rows are never read for a player audience: the
filter is in SQL, so they cannot reach a player-facing prompt or reply. Tests put a unique
sentinel in a secret and in an entity's details and assert it is absent from the *entire*
player-facing request — not that the model declined to say it. (Idea from `dnd-helper`.)

**DM channel audit.** Before any DM content is used in a workshop/assistant channel, the
bot reads the channel's member list from Conch. Anyone who is not a configured DM (or the
bot) — including the operator who created the channel — makes the bot refuse and say why,
once. `conch-rpg check` reports the same problem before you start.

**Authority from config only.** Bindings, modes and DM rosters come from the operator's
config file, re-synced on every start. Identities come from Conch (`author_id`), never from
message text.

**Untrusted input.** Messages enter the prompt only inside tags carrying a per-request random
nonce; text shaped like the tags is scrubbed. Fixed safety rules precede any configurable
prompt and cannot be overridden by config. The model has no tools. Its proposals are parsed
by code, schema-validated (kinds, lengths, control and bidi characters), capped at 5, forced
to DM-only visibility, and wait for a DM. Prompt injection is *bounded*, not solved: a
participant can still steer the model's prose in a channel they can read.

**Loops and spam.** Own messages and agents ignored; explicit triggers only; one reply per
message ever (database-enforced); stale triggers dropped; per-minute cap; model output has
every `@` replaced by `＠` (U+FF20), so it cannot ping people or wake bots; replies capped in
length; failed posts are not retried.

**Credentials.** The Conch token comes from `$CONCH_RPG_TOKEN` or a file that must not be
group/world readable. Provider keys come from a named environment variable. Neither is
logged or placed in errors. HTTP clients follow no redirects and ignore proxy variables.
Endpoints with userinfo, query or fragment are refused.

**Hosted processing is opt-in.** Any provider whose endpoint is not a loopback/private
literal address (or Anthropic) is "hosted": config must say `allow_hosted = true`, and
hosted endpoints must use https. In a DM channel the prompt includes secrets, so they go to
that provider.

**Logs** hold ids, codes and timings — not message text or prompts (`log_content` is off by
default).

**Experimental features are opt-in.** Play mode needs `[experimental] active_dm = true`.

## Known limitations and residual risk

- **Not a Conch "profiled bot" yet.** ADR-023's server-side gate (frames only for invoking
  messages, invoker-bounded context, disclosure profile) is not built. Under its manifest
  conch-rpg can read every channel-wide message in its bound channels, so a compromised
  conch-rpg host sees all of them. Bind only dedicated channels. (DECISIONS OD-1.)
- **Audit-to-post window.** The DM-channel member check runs just before each reply; a
  member added in the seconds between the check and the post would see that one reply.
  Conch's planned server-side gate (ADR-023's seqlock) closes this; conch-rpg cannot.
- **One process per database.** Config is synced into the database on start; two
  processes with different configs must not share a database file.
- **No server-side disclosure** that the agent is an AI until `conch.bot_profile.v1` exists.
  Name the agent so it is obvious (e.g. `gm-ai`). (OD-5.)
- **Plaintext at rest.** The SQLite file holds secrets unencrypted (mode 0600). Back it up as
  you would the DMs' notes. `conch-rpg export` writes 0600 files that include secrets.
- **Conch stores the bot's replies.** Replies in a DM channel may quote secrets; they are as
  private as that Conch channel and its server backups.
- **In-memory rate limit** resets on restart. Set a `messages.post` rate limit in the agent's
  manifest as the server-side backstop (docs/conch-setup.md).
- **The model can be wrong.** It can contradict canon or invent facts; replies label
  suggestions, and nothing it says becomes canon without a DM.
- **A play channel's own text** (what players say there) is sent to the model as context
  when the bot is addressed. With a hosted provider that is an outbound flow players should
  be told about.

## Reporting

Report security problems privately to the repository owner rather than in a public issue.

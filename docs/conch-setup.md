# Setting up conch-rpg in Conch

conch-rpg is an ordinary Conch API client acting as its own **agent principal**. An
operator sets it up once with `conch admin`; nothing in `conchd` changes. These steps were
run against a `conchd` built from Conch `main` (Dec 2026).

```sh
umask 077
export CONCH_SERVER=http://127.0.0.1:8080
export CONCH_TOKEN=$(cat operator.token)      # an operator's credential

# 1. A private channel for the DMs (and one per extra mode, if wanted)
conch admin channel create coast-dms

# 2. The bot's agent principal. Make its name say it is an AI.
conch admin principal create --kind agent gm-ai          # note its id, e.g. 5

# 3. Membership: the DMs and the bot. Nobody else.
conch admin member add coast-dms <alice-id>
conch admin member add coast-dms <bob-id>
conch admin member add coast-dms 5
#    The operator who created the channel is a member of it. Unless the operator is
#    one of the campaign's DMs, remove them, or conch-rpg will refuse DM content there:
conch admin member remove --yes coast-dms <operator-id>

# 4. A narrow manifest: read and post in that channel only, with a post rate limit.
conch admin manifest put 5 <<'EOF'
{
  "display_name": "gm-ai", "tier": "C",
  "capabilities": ["messages.read", "messages.post"],
  "channels": [{"channel_id": <coast-dms channel id>, "permissions": ["read", "post"]}],
  "rate_limits": [{"capability": "messages.post", "max": 20, "window_seconds": 60}]
}
EOF

# 5. A credential for the bot, straight into a private file.
mkdir -p ~/.config/conch-rpg
conch admin credential issue 5 --label conch-rpg > ~/.config/conch-rpg/agent.token
chmod 600 ~/.config/conch-rpg/agent.token
```

Keep the manifest's `display_name` the same as the principal's name: people mention the
bot by that name, and conch-rpg recognises mentions of the name `GET /v1/whoami` returns.

The manifest grants no approvals, sessions, runs, files, whispers, nets or admin
capabilities; conch-rpg uses none of them. Add a channel grant (and membership) for each
further channel you bind in `config.toml`.

Find principal ids with `conch admin principal list`. Put the DMs' ids in the campaign's
`dms = [...]`.

Then:

```sh
conch-rpg check --config config.toml
```

It signs in, checks that each bound channel is readable, and lists anyone in a DM channel
who is not a configured DM.

## Revoking

`conch admin credential revoke <credential-id>` (or `principal disable 5`) stops the bot at
once; conch-rpg exits on the resulting 401. Campaign memory is untouched.

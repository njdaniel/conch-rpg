#!/usr/bin/env bash
# Start a disposable conchd on 127.0.0.1:18089 in $IT (a scratch dir) and provision
# the principals the driver uses. Called by run.sh; do not point it at a real server.
set -euo pipefail
umask 077
: "${CONCH_BIN_DIR:?set CONCH_BIN_DIR to a directory holding conchd and conch}"
: "${IT:?}"
BIN=$CONCH_BIN_DIR
DATA=$IT/data
export CONCH_SERVER=http://127.0.0.1:18089
rm -rf "$DATA" && mkdir -p "$DATA"
"$BIN/conchd" bootstrap-operator --data "$DATA" --name op --members restricted > "$IT/op.token" 2>"$IT/bootstrap.log"
"$BIN/conchd" serve --data "$DATA" --listen 127.0.0.1:18089 --no-web > "$IT/conchd.log" 2>&1 &
echo $! > "$IT/conchd.pid"
for _ in $(seq 50); do curl -fs "$CONCH_SERVER/v1/whoami" -H "Authorization: Bearer $(cat "$IT/op.token")" >/dev/null && break; sleep 0.2; done
export CONCH_TOKEN=$(cat "$IT/op.token")
C="$BIN/conch"
$C admin channel create coast-dms >/dev/null
$C admin channel create coast-table >/dev/null
alice=$($C admin principal create --kind human alice --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["principal"]["id"])')
bob=$($C admin principal create --kind human bob --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["principal"]["id"])')
carol=$($C admin principal create --kind human carol --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["principal"]["id"])')
gm=$($C admin principal create --kind agent gm --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["principal"]["id"])')
$C admin credential issue "$alice" --label alice > "$IT/alice.token"
$C admin credential issue "$bob" --label bob > "$IT/bob.token"
$C admin credential issue "$carol" --label carol > "$IT/carol.token"
$C admin credential issue "$gm" --label conch-rpg > "$IT/gm.token"
for p in "$alice" "$bob" "$gm"; do $C admin member add coast-dms "$p"; done
for p in "$alice" "$carol" "$gm"; do $C admin member add coast-table "$p"; done >/dev/null
dms_id=1      # the first two channels of a fresh server
table_id=2
$C admin manifest put "$gm" >/dev/null <<EOF
{
  "display_name": "gm", "tier": "C",
  "capabilities": ["messages.read", "messages.post"],
  "channels": [
    {"channel_id": $dms_id, "permissions": ["read", "post"]},
    {"channel_id": $table_id, "permissions": ["read", "post"]}
  ],
  "rate_limits": [{"capability": "messages.post", "max": 20, "window_seconds": 60}]
}
EOF
echo "alice=$alice bob=$bob carol=$carol gm=$gm dms=$dms_id table=$table_id" | tee "$IT/ids"

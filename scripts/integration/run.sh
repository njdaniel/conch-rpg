#!/usr/bin/env bash
# conch-rpg against a real, disposable conchd. Needs conchd and conch binaries built
# from Conch (e.g. `go build -o /tmp/conch-bin/ ./cmd/conchd ./cmd/conch` in a Conch
# checkout). Uses port 18089 and a temporary data directory; touches nothing else.
#
#   CONCH_BIN_DIR=/tmp/conch-bin scripts/integration/run.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export IT=$(mktemp -d)
cleanup() { [ -f "$IT/conchd.pid" ] && kill "$(cat "$IT/conchd.pid")" 2>/dev/null || true; rm -rf "$IT"; }
trap cleanup EXIT
bash "$here/setup.sh"
uv run --project "$here/../.." python "$here/drive.py"

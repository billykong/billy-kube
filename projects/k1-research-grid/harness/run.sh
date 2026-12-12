#!/usr/bin/env bash
# Runs harness/run.py against the grid cluster only. Arguments are passed on.
set -euo pipefail
# shellcheck source-path=SCRIPTDIR source=../scripts/lib.sh
. "$(dirname "$0")/../scripts/lib.sh"
k1_kubeconfig
exec 9>"$CACHE_DIR/k1-run.lock"
flock -n 9 || { log "another run is using the grid"; exit 1; }
exec python3 "$K1_DIR/harness/run.py" "$@"

#!/usr/bin/env bash
# Builds the backtest image and puts it and the data on the grid's real node.
# Runs nothing there. Get the data first: data.py fetch, then data.py extract.
set -euo pipefail
# shellcheck source-path=SCRIPTDIR source=../scripts/lib.sh
. "$(dirname "$0")/../scripts/lib.sh"
image=billy-kube/backtest:dev
symbols=$CACHE_DIR/itch/symbols
[ -s "$symbols/manifest.json" ] || { log "no data in $symbols (run data.py)"; exit 1; }
docker build -q -t "$image" "$K1_DIR/backtest"
kind load docker-image "$image" --name "$K1_CLUSTER"
docker exec "$K1_CLUSTER-worker" sh -c 'rm -rf /data/itch && mkdir -p /data/itch'
docker cp -q "$symbols/." "$K1_CLUSTER-worker:/data/itch"
docker exec "$K1_CLUSTER-worker" chmod -R a+rX /data/itch
log "image and data are on $K1_CLUSTER-worker"

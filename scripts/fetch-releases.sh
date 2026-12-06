#!/usr/bin/env bash
# Download the `data` Release assets of both dogfood datasets into data/<repo>/.
# Needs `gh` (authenticated; in CI set GH_TOKEN). Run from anywhere; paths resolve from the repo root.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
for repo in harga-pangan bps-wilayah; do
  mkdir -p "$ROOT/data/$repo"
  gh release download data --repo "v0rein/$repo" --dir "$ROOT/data/$repo" --clobber
done

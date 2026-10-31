#!/usr/bin/env bash
# Exports the upstream UI's DPS preset builds to a directory (default: build/upstream-presets).
# Needs upstream's node_modules and generated TypeScript (tools/build.sh --ui does both).
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
out=${1:-$root/build/upstream-presets}
# Upstream's SIML rotation files are compiled by Go when the UI loads them.
export PATH="$HOME/.cache/gopath/bin:$HOME/.local/share/go/bin:$PATH"
export GOTOOLCHAIN=auto GOMODCACHE="${GOMODCACHE:-$HOME/.cache/go-mod}" GOPATH="${GOPATH:-$HOME/.cache/gopath}" GOFLAGS=-mod=mod
rm -rf "$out"
mkdir -p "$out"
cd "$root/upstream"
PRESET_EXPORT_DIR=$(realpath "$out") npx vitest run --config "$root/tools/presets/vitest.config.mts" --reporter=dot
echo "Exported $(($(ls "$out" | wc -l) - 1)) builds to $out"

#!/usr/bin/env bash
# Moves upstream/ to the latest wowsims/forever master (or the commit given), rebuilds, and reports what changed
# for the arena: upstream preset changes against the presets the profiles came from, and every profile's
# legality and DPS against the previous check. Nothing is committed; review the report, then commit the
# submodule bump (and `arena/profiles.py drift build/upstream-presets --accept` once the preset changes are
# understood).
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
target=${1:-origin/master}

if [[ -n $(git -C upstream status --porcelain --untracked-files=no) ]]; then
	echo "upstream/ has local changes to tracked files; the arena runs upstream unmodified" >&2
	exit 1
fi
before=$(git -C upstream rev-parse HEAD)
git -C upstream fetch --quiet origin
git -C upstream checkout --quiet --detach "$target"
after=$(git -C upstream rev-parse HEAD)
echo "upstream: ${before:0:10} -> ${after:0:10}"
if [[ $before != "$after" ]]; then
	git -C upstream log --oneline --no-merges --max-count=40 "$before..$after"
	if ! git -C upstream diff --quiet "$before" "$after" -- sim/register_all.go; then
		echo "upstream's spec registration changed; engine/register.go repeats it:" >&2
		git -C upstream diff "$before" "$after" -- sim/register_all.go >&2
	fi
fi

# Profiles are checked against the engine they ran on before the update, so the DPS changes below are upstream's.
if [[ ! -f build/profile-check.json && -x build/arena-sim ]]; then
	python3 arena/profiles.py check >/dev/null || true
fi

tools/build.sh --ui
tools/presets/export.sh "$root/build/upstream-presets"

echo
echo "== Upstream preset changes for the profiles =="
python3 arena/profiles.py drift build/upstream-presets
echo
echo "== Profiles on the new engine (legality, DPS over 1000 fights, change since the last check) =="
python3 arena/profiles.py check

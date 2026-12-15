#!/usr/bin/env bash
# Sets up a fresh clone: checks the tools the arena needs, fetches the pinned simulator, builds
# build/arena-sim and runs one short simulation. Safe to run again; it skips what is already done.
#   tools/setup.sh
# Needs git, Python 3.11+, and Go (installed into ~/.local/share/go when missing, for Linux and macOS).
# Node.js and npm are needed when no protoc is installed, and for Pi, which runs headless agents.
# Run state goes to FOREVER_ARENA_STATE (default ~/.cache/forever-arena).
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
state=${FOREVER_ARENA_STATE:-$HOME/.cache/forever-arena}
fail() { echo "setup: $*" >&2; exit 1; }

command -v git >/dev/null || fail "git is missing"
command -v python3 >/dev/null || fail "python3 is missing (3.11 or newer)"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || fail "Python 3.11 or newer is needed, found $(python3 -V)"
python3 -c 'import numpy' 2>/dev/null || echo "note: numpy is missing; only tools/forevergear-weights.py needs it (pip install numpy)"

export PATH="$HOME/.local/share/go/bin:$PATH"
if ! command -v go >/dev/null; then
	case "$(uname -s)" in Linux) os=linux ;; Darwin) os=darwin ;; *) fail "install Go from https://go.dev/dl/ (Windows: run the arena inside WSL)" ;; esac
	case "$(uname -m)" in x86_64|amd64) arch=amd64 ;; arm64|aarch64) arch=arm64 ;; *) fail "install Go from https://go.dev/dl/" ;; esac
	version=$(curl -fsSL 'https://go.dev/VERSION?m=text' | head -1)
	echo "installing $version into ~/.local/share/go"
	mkdir -p "$HOME/.local/share"
	curl -fsSL "https://go.dev/dl/$version.$os-$arch.tar.gz" | tar -xz -C "$HOME/.local/share"
fi
if ! command -v protoc >/dev/null && ! command -v npm >/dev/null; then
	fail "install protoc, or Node.js 20+ with npm (upstream's npm protoc package is used instead)"
fi

if [ ! -f upstream/go.mod ]; then
	echo "fetching the pinned WoWSims Forever simulator into upstream/"
	git submodule update --init --depth 1 upstream || git submodule update --init upstream
fi
tools/build.sh

python3 - "$root" <<'EOF'
import json, subprocess, sys, tempfile
from pathlib import Path
root = Path(sys.argv[1])
request = json.loads((root / 'profiles/warrior_fury.json').read_text())['request']
request.setdefault('simOptions', {})['iterations'] = 200
with tempfile.TemporaryDirectory() as folder:
    path, out = Path(folder) / 'request.json', Path(folder) / 'result.json'
    path.write_text(json.dumps(request))
    subprocess.run([str(root / 'build/arena-sim'), 'sim', '--request', str(path), '--output', str(out), '--threads', '2'], check=True)
    dps = json.loads(out.read_text())['raidMetrics']['dps']['avg']
print(f'engine works: warrior_fury simulates at {dps:.0f} DPS (200 fights)')
EOF

mkdir -p "$state/runs"
if command -v pi >/dev/null; then
	echo "pi $(pi --version 2>/dev/null) found: headless rounds can run on any model it lists (pi --list-models)"
else
	echo "pi is not installed; headless rounds need it: npm install -g --ignore-scripts @earendil-works/pi-coding-agent"
	echo "  (or curl -fsSL https://pi.dev/install.sh | sh), then run pi once and /login to a model provider"
fi
echo "state folder: $state"
echo "dashboard: tools/dashboard.sh, then open http://127.0.0.1:8767/"
echo "next: python3 arena/search.py --list, and docs/running-rounds.md"

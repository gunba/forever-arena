#!/usr/bin/env bash
# Serves the arena dashboard at http://127.0.0.1:PORT/ for the runs under FOREVER_ARENA_STATE
# (default ~/.cache/forever-arena).
#   tools/dashboard.sh [--port N]             in the foreground (default port 8767)
#   tools/dashboard.sh --install [--port N]   as the systemd user service arena-dashboard (Linux), started now and at login
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
state=${FOREVER_ARENA_STATE:-$HOME/.cache/forever-arena}
install=0 port=8767
while [ $# -gt 0 ]; do
	case "$1" in
		--install) install=1 ;;
		--port) port=$2; shift ;;
		*) echo "usage: tools/dashboard.sh [--install] [--port N]" >&2; exit 2 ;;
	esac
	shift
done
mkdir -p "$state/runs"
if [ "$install" = 0 ]; then
	cd "$root"
	exec env PYTHONDONTWRITEBYTECODE=1 FOREVER_ARENA_STATE="$state" python3 -u arena/dashboard.py --runs "$state/runs" --port "$port"
fi
command -v systemctl >/dev/null || { echo "systemd is missing: run tools/dashboard.sh in a terminal instead" >&2; exit 1; }
unit=$HOME/.config/systemd/user/arena-dashboard.service
mkdir -p "$(dirname "$unit")"
cat > "$unit" <<EOF
[Unit]
Description=Forever arena dashboard

[Service]
Type=simple
WorkingDirectory=$root
ExecStart=$(command -v python3) -u arena/dashboard.py --runs $state/runs --port $port
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=FOREVER_ARENA_STATE=$state
Restart=on-failure
RestartSec=3
MemoryMax=1G
CPUWeight=10

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now arena-dashboard.service
echo "dashboard running at http://127.0.0.1:$port/ (systemctl --user status arena-dashboard)"

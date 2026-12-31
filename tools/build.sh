#!/usr/bin/env bash
# Builds build/arena-sim from the pinned upstream checkout without changing any tracked upstream file:
# the generated protobuf code and node_modules it writes are ignored by upstream's own .gitignore.
#   tools/build.sh          engine only
#   tools/build.sh --ui     also the TypeScript protos and node_modules the preset exporter needs
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
export PATH="$HOME/.cache/gopath/bin:$HOME/.local/share/go/bin:$PATH"
export GOTOOLCHAIN=auto GOMODCACHE="${GOMODCACHE:-$HOME/.cache/go-mod}" GOPATH="${GOPATH:-$HOME/.cache/gopath}" GOFLAGS=-mod=mod
cd "$root/upstream"
# Installs upstream's npm packages when there are none or its lock file is newer than the last install.
npm_packages() {
	[ -f node_modules/.package-lock.json ] && [ ! package-lock.json -nt node_modules/.package-lock.json ] || npm ci --ignore-scripts --no-audit --no-fund
}
if ! command -v protoc-gen-go >/dev/null; then
	go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.10
fi
protoc=(protoc)
if ! command -v protoc >/dev/null; then
	# Without a system protoc, upstream's npm protoc package (which fetches the binary) generates the Go code too.
	npm_packages
	protoc=(npx --no-install protoc)
fi
if [ ! -f sim/core/proto/api.pb.go ] || [ -n "$(find proto -newer sim/core/proto/api.pb.go -name '*.proto')" ]; then
	"${protoc[@]}" -I=./proto --go_opt=Mgoogle/protobuf/descriptor.proto=google.golang.org/protobuf/types/descriptorpb \
		--go_out=./sim/core ./proto/*.proto
fi
if [ "${1:-}" = "--ui" ]; then
	npm_packages
	mkdir -p ui/generated/proto
	npx --no-install protoc --ts_opt generate_dependencies --ts_out ui/generated/proto --proto_path proto proto/api.proto
	npx --no-install protoc --ts_out ui/generated/proto --proto_path proto proto/test.proto
	npx --no-install protoc --ts_out ui/generated/proto --proto_path proto proto/ui.proto
	# readonly: upstream's go.mod is not always tidy, and the arena never rewrites it.
	GOFLAGS=-mod=readonly go run ./tools/database/gen_db -gen=go-to-ts
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
	echo "upstream has tracked changes; the arena runs upstream unmodified" >&2
	git status --short --untracked-files=no >&2
	exit 1
fi
cd "$root/engine"
go build -tags with_db -o "$root/build/arena-sim" .
# build/db.json is upstream's database with the items the engine adds (engine/items/*.json, see extraitems.go) that
# upstream lacks, so the Python tools read the items the engine simulates.
python3 - "$root" <<'EOF'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
db = json.loads((root / 'upstream/assets/database/db.json').read_text())
known = {item['id'] for item in db['items']}
for path in sorted((root / 'engine/items').glob('*.json')):
    db['items'] += [item for item in json.loads(path.read_text())['items'] if item['id'] not in known]
(root / 'build/db.json').write_text(json.dumps(db))
EOF
echo "built $root/build/arena-sim from upstream $(git -C "$root/upstream" rev-parse --short HEAD)"

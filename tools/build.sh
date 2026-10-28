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
if ! command -v protoc-gen-go >/dev/null; then
	go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.10
fi
if [ ! -f sim/core/proto/api.pb.go ] || [ -n "$(find proto -newer sim/core/proto/api.pb.go -name '*.proto')" ]; then
	protoc -I=./proto --go_opt=Mgoogle/protobuf/descriptor.proto=google.golang.org/protobuf/types/descriptorpb \
		--go_out=./sim/core ./proto/*.proto
fi
if [ "${1:-}" = "--ui" ]; then
	[ -d node_modules ] || npm ci --ignore-scripts --no-audit --no-fund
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
echo "built $root/build/arena-sim from upstream $(git -C "$root/upstream" rev-parse --short HEAD)"

#!/usr/bin/env bash
# Build the Claude Desktop bundle: dist/haralson-<version>.mcpb
#
# The bundle is packed from a staging folder holding a fixed list of files,
# never from the checkout itself, so a local .env or backups/ cannot end up
# inside something that gets published.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
version="$(sed -n 's/^  "version": "\(.*\)",$/\1/p' "$root/manifest.json" | head -n 1)"
[ -n "$version" ] || { echo "could not read the version from manifest.json" >&2; exit 1; }

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT

mkdir -p "$stage/src" "$root/dist"
cp "$root/manifest.json" "$root/pyproject.toml" "$root/README.md" "$stage/"
cp "$root/src/server.py" "$stage/src/"

out="$root/dist/haralson-$version.mcpb"
rm -f "$out"
npx --yes @anthropic-ai/mcpb@latest pack "$stage" "$out"
echo "built $out"

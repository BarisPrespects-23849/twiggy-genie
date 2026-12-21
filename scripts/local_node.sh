#!/usr/bin/env bash
# Install the Node.js version pinned in .node-version into ./.tools (gitignored), verified against the
# official SHASUMS256.txt, without touching any global Node. Prints the bin directory to put on PATH:
#
#   PATH="$(scripts/local_node.sh):$PATH" tools/mcp-inspector/node_modules/.bin/mcp-inspector --cli ...
#
# Idempotent: re-running reuses the verified install.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
version="v$(tr -d '[:space:]' < "$root/.node-version")"
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) platform=darwin-arm64 ;;
  Darwin-x86_64) platform=darwin-x64 ;;
  Linux-x86_64) platform=linux-x64 ;;
  Linux-aarch64) platform=linux-arm64 ;;
  *) echo "unsupported platform: $(uname -s)-$(uname -m)" >&2; exit 1 ;;
esac
name="node-$version-$platform"
dest="$root/.tools/$name"

if [[ ! -x "$dest/bin/node" ]]; then
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  base="https://nodejs.org/dist/$version"
  curl -fsSL --proto "=https" --tlsv1.2 "$base/SHASUMS256.txt" -o "$tmp/SHASUMS256.txt"
  curl -fsSL --proto "=https" --tlsv1.2 "$base/$name.tar.gz" -o "$tmp/$name.tar.gz"
  expected="$(awk -v f="$name.tar.gz" '$2 == f {print $1}' "$tmp/SHASUMS256.txt")"
  actual="$(shasum -a 256 "$tmp/$name.tar.gz" | awk '{print $1}')"
  if [[ -z "$expected" || "$expected" != "$actual" ]]; then
    echo "checksum mismatch for $name.tar.gz" >&2
    exit 1
  fi
  mkdir -p "$root/.tools"
  tar -xzf "$tmp/$name.tar.gz" -C "$root/.tools"
  echo "installed $name (sha256 verified)" >&2
fi
"$dest/bin/node" --version >&2
echo "$dest/bin"

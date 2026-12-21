#!/usr/bin/env bash
# Commit only if the staged changes pass the secret scan. Arguments go to `git commit` unchanged:
#
#   scripts/commit.sh -m "Add something"
set -u
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
"$repo/scripts/secret_scan.sh" --staged || { echo "commit: not committed" >&2; exit 1; }
exec git commit "$@"

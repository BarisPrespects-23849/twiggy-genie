#!/usr/bin/env bash
# Fail-closed secret scan. Exit 0 only when gitleaks actually ran and found nothing.
#
#   scripts/secret_scan.sh             # the staged changes (before a commit)
#   scripts/secret_scan.sh --history   # every reachable commit
#
# Any other outcome is a failure: leaks found, gitleaks missing, the config missing, a crash, a signal or
# an unknown option. The decision is gitleaks' own exit status, never a match on its output. Use
# scripts/commit.sh to commit, so the scan always gates the commit. Nothing here touches git config.
#
# GITLEAKS_BIN and GITLEAKS_CONFIG override the binary and the config (the tests use them).
set -u

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bin="${GITLEAKS_BIN:-gitleaks}"
config="${GITLEAKS_CONFIG:-$repo/.gitleaks.toml}"
mode="${1:---staged}"

fail() {
  echo "secret-scan: FAILED: $1" >&2
  exit 1
}

command -v "$bin" >/dev/null 2>&1 || fail "gitleaks not found ($bin); install it, nothing was scanned"
[ -f "$config" ] || fail "config not found: $config"

case "$mode" in
  --staged) "$bin" git --pre-commit --staged --config "$config" --redact --no-banner ;;
  --history) "$bin" git --config "$config" --redact --no-banner --log-opts="--all" ;;
  *) fail "unknown option '$mode' (use --staged or --history)" ;;
esac
status=$?

[ "$status" -eq 0 ] || fail "gitleaks exited with status $status (leaks found or the scan did not complete)"
echo "secret-scan: clean ($mode)"

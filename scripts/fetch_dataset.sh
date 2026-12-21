#!/usr/bin/env bash
# Download the official twiggy_genie_v1 dataset and install it at the repo root, verified.
#
# The dataset is not committed to this repository (no redistribution permission yet).
# Get the download URL from the competition brief ("Dataset" section), then run:
#
#   scripts/fetch_dataset.sh "<dataset zip URL>"          # or: DATASET_URL=... scripts/fetch_dataset.sh
#
# Every file is checked against scripts/dataset.sha256 before anything is installed, so a changed
# or tampered dataset is refused rather than silently seeded. Re-running is safe: an existing,
# verified copy is left as is; pass --force to replace it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SUMS="$ROOT/scripts/dataset.sha256"
TARGET="$ROOT/twiggy_genie_v1"

FORCE=0
URL="${DATASET_URL:-}"
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    *) URL="$arg" ;;
  esac
done

if command -v sha256sum >/dev/null 2>&1; then CHECK=(sha256sum --check --quiet)
else CHECK=(shasum -a 256 --check --quiet); fi

if [[ -d "$TARGET" && $FORCE -eq 0 ]]; then
  if (cd "$ROOT" && "${CHECK[@]}" "$SUMS"); then
    echo "Dataset already present and verified at twiggy_genie_v1/. Use --force to replace it."
    exit 0
  fi
  echo "twiggy_genie_v1/ exists but does not match scripts/dataset.sha256. Re-run with --force." >&2
  exit 1
fi

if [[ -z "$URL" ]]; then
  echo "Usage: scripts/fetch_dataset.sh <dataset zip URL from the competition brief> [--force]" >&2
  exit 2
fi

if [[ "$URL" != https://* ]]; then
  echo "Refusing a non-HTTPS dataset URL." >&2
  exit 2
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "Downloading dataset..."
curl -fsSL --proto "=https" --tlsv1.2 --max-time 120 -o "$WORK/dataset.zip" "$URL"
unzip -q "$WORK/dataset.zip" -d "$WORK/extracted"

echo "Verifying checksums..."
(cd "$WORK/extracted" && "${CHECK[@]}" "$SUMS") || {
  echo "Checksum mismatch: the downloaded dataset differs from the version this code was built for." >&2
  exit 1
}

rm -rf "$TARGET"
mv "$WORK/extracted/twiggy_genie_v1" "$TARGET"
echo "Installed and verified: twiggy_genie_v1/ (6 files). Next: cd backend && uv run python -m app.seed"

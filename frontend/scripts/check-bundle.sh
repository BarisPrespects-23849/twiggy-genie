#!/bin/sh
# Builds what would be deployed and proves that no prototype route and no sample data is in it.
set -eu
cd "$(dirname "$0")/.."
unset TWIGGY_PROTOTYPE
next build
found=0
for marker in "Copper Ladle" "Ananya" "R901" "D9001" "q_sample" "Sample data" "/prototype"; do
  # A marker that is not in the prototype any more would make this check pass for nothing.
  grep -rqF "$marker" src/fixtures src/app/prototype || { echo "Marker '$marker' is out of date" >&2; exit 1; }
  if grep -rlF "$marker" .next --include='*.js' --include='*.json' --include='*.html' --include='*.rsc' --exclude-dir=cache --exclude-dir=dev; then
    echo "Sample data in the production build: '$marker'" >&2
    found=1
  fi
done
[ "$found" = 0 ] && echo "The production build holds no prototype route and no sample data."
exit "$found"

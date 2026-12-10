#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/layout/out"
GDS="fft256_stream.gds"

[[ -f "$OUT/$GDS" ]] || { echo "error: $OUT/$GDS is missing" >&2; exit 1; }

digest() {
    klt stats --geometry-digest --format json "$1" \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["geometry_digest"])'
}

COMMITTED="$(digest "$OUT/$GDS")"
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/fft256-pnr-regenerated.XXXXXX")"
mv "$OUT" "$SCRATCH/committed"
restore() {
    [[ -d "$OUT" ]] && mv "$OUT" "$SCRATCH/run"
    mv "$SCRATCH/committed" "$OUT"
}
trap restore EXIT

"$ROOT/layout/run.sh"

REGENERATED="$(digest "$OUT/$GDS")"
sha256sum "$SCRATCH/committed/$GDS" "$OUT/$GDS"
echo "committed geometry digest:   $COMMITTED"
echo "regenerated geometry digest: $REGENERATED"
echo "the regenerated run is kept in $SCRATCH/run"

if [[ "$REGENERATED" != "$COMMITTED" ]]; then
    echo "error: the regenerated stream does not reproduce the committed geometry" >&2
    exit 1
fi
echo "reproduced: the regenerated stream has the committed stream's geometry digest"

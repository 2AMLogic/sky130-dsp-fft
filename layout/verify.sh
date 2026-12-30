#!/usr/bin/env bash
# Reproducibility check: re-run the flow into a scratch directory and compare
# the regenerated stream's geometry digest with the committed one. Forwards
# --submit-only / --attach STAGE_DIR to run.sh, so the second batch job can
# also be collected from a later session; the regenerated run is kept under
# FFT256_PNR_VERIFY_DIR (default: a fixed name under $TMPDIR).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/layout/out"
GDS="fft256_stream.gds.gz"
SCRATCH="${FFT256_PNR_VERIFY_DIR:-${TMPDIR:-/tmp}/fft256-pnr-regenerated}"

[[ -f "$OUT/$GDS" ]] || { echo "error: $OUT/$GDS is missing" >&2; exit 1; }

digest() {
    klt stats --geometry-digest --format json "$1" \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["geometry_digest"])'
}

# Attach reuses an already submitted job, so check that stage's input too.
if [[ "${1:-}" == --attach && -n "${2:-}" ]] &&
        ! cmp -s "$2/netlist.v" "$ROOT/netlist/fft256_stream.sky130_fd_sc_hd.v"; then
    echo "error: verification requires a stage with the committed input netlist" >&2
    exit 2
fi
FFT256_PNR_NETLIST='' FFT256_PNR_OUT="$SCRATCH/run" "$ROOT/layout/run.sh" "$@"

if [[ "${1:-}" == --submit-only ]]; then
    echo "once that job ends, collect and compare it with: layout/verify.sh --attach STAGE_DIR"
    exit 0
fi

COMMITTED="$(digest "$OUT/$GDS")"
REGENERATED="$(digest "$SCRATCH/run/$GDS")"
sha256sum "$OUT/$GDS" "$SCRATCH/run/$GDS"
echo "committed geometry digest:   $COMMITTED"
echo "regenerated geometry digest: $REGENERATED"
echo "the regenerated run is kept in $SCRATCH/run"

if [[ "$REGENERATED" != "$COMMITTED" ]]; then
    echo "error: the regenerated stream does not reproduce the committed geometry" >&2
    exit 1
fi
echo "reproduced: the regenerated stream has the committed stream's geometry digest"

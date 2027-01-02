#!/usr/bin/env bash
# Reproducibility check: re-run the flow into a scratch directory and compare
# the regenerated stream with the one the record selects, which is the stream
# item 2 of manifests/sky130-dsp-fft.json attests (layout/revision.py preflight).
#
#   selected stream tracked in Git   the two geometry digests must be equal; the
#                                    stream must be the one HEAD holds
#   selected stream in the store     the regenerated raw stream must have the
#                                    SHA-256 and size of the selected manifest
#                                    entry: byte for byte, whatever its
#                                    geometry. Nothing is fetched; the store
#                                    is not contacted (issue #371).
#
# Either way the rerun counts only if its response reports a completed route of
# the netlist the selected stream was routed from, as committed beside that
# stream, and if the record still selects that stream when the job has ended.
#
# Forwards --submit-only / --attach STAGE_DIR to run.sh, so the second batch
# job can also be collected from a later session. Attach requires the selection
# saved by verify.sh --submit-only in that stage. The regenerated run is kept
# under FFT256_PNR_VERIFY_DIR (default: a fixed name under $TMPDIR). The rerun
# is a scratch collection: it stores nothing and writes nothing in the checkout.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRATCH="${FFT256_PNR_VERIFY_DIR:-${TMPDIR:-/tmp}/fft256-pnr-regenerated}"
# Keep the same paths for preflight, collection and comparison even if a
# symlink such as "latest" is redirected while the job runs.
RUN="$(realpath -m -- "$SCRATCH/run")"
stage=()
if [[ "${1:-}" == --attach && -n "${2:-}" ]]; then
    stage=("$(realpath -m -- "$2")")
    set -- --attach "${stage[0]}"
fi
SELECTION="$(python3 "$ROOT/layout/revision.py" preflight "${stage[@]}")"
FFT256_PNR_NETLIST='' FFT256_PNR_SCRATCH=1 FFT256_PNR_OUT="$RUN" \
    FFT256_PNR_SELECTION="$SELECTION" "$ROOT/layout/run.sh" "$@"

if [[ "${1:-}" == --submit-only ]]; then
    echo "once that job ends, collect and compare it with: layout/verify.sh --attach STAGE_DIR"
    exit 0
fi
echo "the regenerated run is kept in $RUN"
python3 "$ROOT/layout/revision.py" compare "$SELECTION" "$RUN"

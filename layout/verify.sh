#!/usr/bin/env bash
# Reproducibility check: re-run the flow into a scratch directory and compare
# the regenerated stream with the one the record selects, which is the stream
# item 2 of manifests/sky130-dsp-fft.json attests (layout/revision.py selected).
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
# job can also be collected from a later session; the regenerated run is kept
# under FFT256_PNR_VERIFY_DIR (default: a fixed name under $TMPDIR). The rerun
# is a scratch collection: it stores nothing and writes nothing in the checkout.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NETLIST="$ROOT/netlist/fft256_stream.sky130_fd_sc_hd.v"
SCRATCH="${FFT256_PNR_VERIFY_DIR:-${TMPDIR:-/tmp}/fft256-pnr-regenerated}"

sha256() { sha256sum <"$1" | cut -d' ' -f1; }

# Read once: the checks before the job and the comparison after it must be about
# one selection, whatever the checkout holds by then.
SELECTION="$(python3 "$ROOT/layout/revision.py" selected)"
WANT_NETLIST="$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["netlist_sha256"])' "$SELECTION")"

# run.sh routes the netlist in the checkout, and --attach reuses a job already
# submitted. Stop before launching or waiting for a job that cannot count; what
# it did route is read from its response afterwards.
if [[ "$(sha256 "$NETLIST")" != "$WANT_NETLIST" ]]; then
    echo "error: the selected stream was routed from a netlist with SHA-256 $WANT_NETLIST, which $NETLIST is not" >&2
    exit 2
fi
if [[ "${1:-}" == --attach && -n "${2:-}" && "$(sha256 "$2/netlist.v")" != "$WANT_NETLIST" ]]; then
    echo "error: verification requires a stage with the selected stream's input netlist" >&2
    exit 2
fi
FFT256_PNR_NETLIST='' FFT256_PNR_SCRATCH=1 FFT256_PNR_OUT="$SCRATCH/run" "$ROOT/layout/run.sh" "$@"

if [[ "${1:-}" == --submit-only ]]; then
    echo "once that job ends, collect and compare it with: layout/verify.sh --attach STAGE_DIR"
    exit 0
fi
echo "the regenerated run is kept in $SCRATCH/run"
python3 "$ROOT/layout/revision.py" compare "$SELECTION" "$SCRATCH/run"

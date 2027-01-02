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
# the expected netlist.
#
# Forwards --submit-only / --attach STAGE_DIR to run.sh, so the second batch
# job can also be collected from a later session; the regenerated run is kept
# under FFT256_PNR_VERIFY_DIR (default: a fixed name under $TMPDIR). The rerun
# is a scratch collection: it stores nothing and writes nothing in the checkout.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GDS="fft256_stream.gds.gz"
NETLIST="$ROOT/netlist/fft256_stream.sky130_fd_sc_hd.v"
SCRATCH="${FFT256_PNR_VERIFY_DIR:-${TMPDIR:-/tmp}/fft256-pnr-regenerated}"

selected() { python3 "$ROOT/layout/revision.py" selected --field "$1"; }
STORAGE="$(selected storage)"
STREAM="$(selected path)"

digest() {
    klt stats --geometry-digest --format json "$1" \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["geometry_digest"])'
}

sha256() { sha256sum <"$1" | cut -d' ' -f1; }

case "$STORAGE" in
    git) WANT_NETLIST="$(sha256 "$NETLIST")" ;;
    store)
        # The revision's summary names the netlist it was routed from. run.sh
        # routes the committed netlist, so stop before a job is spent on one
        # the selected revision was not routed from.
        WANT_NETLIST="$(selected netlist_sha256)"
        if [[ "$(sha256 "$NETLIST")" != "$WANT_NETLIST" ]]; then
            echo "error: the selected revision was routed from a netlist with SHA-256 $WANT_NETLIST, which $NETLIST is not" >&2
            exit 2
        fi
        ;;
    *)
        echo "error: layout/revision.py selected answered storage '$STORAGE'" >&2
        exit 1
        ;;
esac

# Attach reuses an already submitted job, so check that stage's input too. This
# saves waiting for a job that cannot count; what the job routed is read from
# its response below.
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
python3 "$ROOT/layout/revision.py" routed "$SCRATCH/run" "$WANT_NETLIST"

if [[ "$STORAGE" == store ]]; then
    # The scratch collection is gzip-compressed; compare reads the stream in it.
    python3 "$ROOT/layout/revision.py" compare "$SCRATCH/run/$GDS"
    exit
fi

# The job may have taken hours: the reference must still be the committed one.
selected storage >/dev/null
COMMITTED="$(digest "$ROOT/$STREAM")"
REGENERATED="$(digest "$SCRATCH/run/$GDS")"
sha256sum "$ROOT/$STREAM" "$SCRATCH/run/$GDS"
echo "committed geometry digest:   $COMMITTED"
echo "regenerated geometry digest: $REGENERATED"

if [[ "$REGENERATED" != "$COMMITTED" ]]; then
    echo "error: the regenerated stream does not reproduce the committed geometry" >&2
    exit 1
fi
echo "reproduced: the regenerated stream has the committed stream's geometry digest"

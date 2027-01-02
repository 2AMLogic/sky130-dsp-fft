#!/usr/bin/env bash
# Route the item-1 netlist on the Spot batch fleet (one `heavy`-image job) and
# collect the routed stream, the P&R response and the as-built netlist into
# layout/out/.
#
#   layout/run.sh                 submit, then block until the job ends
#   layout/run.sh --submit-only   submit and exit at once; the stage directory
#                                 is kept and its path printed
#   layout/run.sh --attach DIR    wait for the job --submit-only launched from
#                                 DIR, then collect
#
# The route can outlast a session, so a session that cannot wait it out
# submits with the second form and a later one collects with the third.
#
# A stream larger than 5 MB as produced is not committed (issue #371): it goes
# to the artifact store with `klt artifact put` (KLT_ARTIFACT_BROKER), and the
# directory collected into holds its manifest and a summary instead; see
# layout/revision.py and layout/README.md, "Streams over 5 MB". Compressing
# it first does not change that. A stream within the limit is collected
# gzip-compressed, as before. A failed upload leaves the destination as it was.
#
#   FFT256_PNR_OUT=DIR            collect into DIR instead of layout/out. A
#                                 directory that holds a run is never written
#                                 again: a new route of the design is a new
#                                 revision, layout/revisions/NAME
#   FFT256_PNR_SCRATCH=1          scratch collection (verify.sh sets it):
#                                 nothing is stored or published
#   FFT256_CAPACITY_WAIT_S=N      wait up to N seconds for fleet capacity at
#                                 launch, overriding the request's
#                                 batch.capacity_wait_s
#   FFT256_PNR_NETLIST=FILE       trial route of FILE instead of the committed
#                                 netlist (issue #349); set FFT256_PNR_OUT
#                                 outside layout/out and layout/revisions.
#                                 --attach remembers it. A trial publishes
#                                 nothing either.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${FFT256_PNR_OUT:-$ROOT/layout/out}"
TOP="fft256_stream"
GDS="$TOP.gds.gz"
ASBUILT="$TOP.asbuilt.v"
MODE="${1:-}"
STAGE=""
COMMITTED_NETLIST="$ROOT/netlist/fft256_stream.sky130_fd_sc_hd.v"
NETLIST="${FFT256_PNR_NETLIST:-$COMMITTED_NETLIST}"
TRIAL=false
[[ -z "${FFT256_PNR_NETLIST:-}" ]] || TRIAL=true
SCRATCH=false
[[ -z "${FFT256_PNR_SCRATCH:-}" ]] || SCRATCH=true
COLLECT_MODE=direct
CAPACITY_ARGS=()
if [[ -n "${FFT256_CAPACITY_WAIT_S:-}" ]]; then
    CAPACITY_ARGS=(--wait-for-capacity "$FFT256_CAPACITY_WAIT_S")
fi

usage() {
    echo "usage: $0 [--submit-only | --attach STAGE_DIR]" >&2
    exit 2
}

check_out() {
    local kept
    OUT="$(realpath -m -- "$OUT")"
    if [[ "$TRIAL" == true || "$SCRATCH" == true ]]; then
        for kept in out revisions; do
            kept="$(realpath -m -- "$ROOT/layout/$kept")"
            if [[ "$OUT/" == "$kept/"* ]]; then
                echo "error: set FFT256_PNR_OUT outside layout/out and layout/revisions for a trial or scratch run" >&2
                exit 2
            fi
        done
    fi
    if [[ -e "$OUT" && -n "$(ls -A "$OUT")" ]]; then
        echo "error: $OUT already holds a run, which is kept; collect a new revision into its own directory with FFT256_PNR_OUT" >&2
        exit 1
    fi
}

collect() {
    local run="$STAGE/.klt/place-and-route" root storage=git publishing=false
    check_out
    root="$(realpath -m -- "$ROOT")"
    # Only a route of the committed netlist collected inside the checkout can
    # become a committed revision, so only there does the stream's size decide
    # where it is held. Trials and scratch runs are compared, not committed.
    if [[ "$TRIAL" == false && "$SCRATCH" == false && "$OUT/" == "$root/"* ]]; then
        publishing=true
        storage="$(python3 "$ROOT/layout/revision.py" storage "$run/$TOP.gds")"
    fi
    case "$storage" in
        store)
            # Writes $OUT in one rename, and only once the upload has succeeded.
            python3 "$ROOT/layout/revision.py" publish "$STAGE" "$OUT" --mode "$COLLECT_MODE"
            echo "gds: $OUT/$TOP.gds (held in the artifact store and ignored by Git)"
            ;;
        git)
            mkdir -p "$OUT"
            # gzip without a name or timestamp in the header, so the container
            # is as reproducible as the stream; KLayout and klt read it directly.
            cp "$run/$TOP.gds" "$OUT/$TOP.gds"
            gzip -n "$OUT/$TOP.gds"
            cp "$run/$TOP.v" "$OUT/$ASBUILT"
            cp "$STAGE/response.json" "$OUT/pnr_response.json"
            echo "gds: $OUT/$GDS"
            ;;
        *)
            echo "error: layout/revision.py storage answered '$storage'" >&2
            exit 1
            ;;
    esac
    echo "netlist: $OUT/$ASBUILT"
    echo "response: $OUT/pnr_response.json"
    if [[ "$publishing" == true &&
            "$(python3 "$ROOT/layout/revision.py" storage "$OUT/$ASBUILT")" == store ]]; then
        echo "note: $OUT/$ASBUILT is also over the 5 MB limit as produced; this collector stores the stream only (issue #371)" >&2
    fi
}

case "$MODE" in
    "") ;;
    --submit-only) ;;
    --attach)
        [[ -n "${2:-}" ]] || usage
        STAGE="$(realpath -m -- "$2")"
        [[ -f "$STAGE/.klt/place-and-route/par-submit.json" ]] || {
            echo "error: $STAGE/.klt/place-and-route/par-submit.json is missing; pass the stage directory --submit-only printed" >&2
            exit 2
        }
        if [[ -f "$STAGE/trial-output" ]]; then
            TRIAL=true
            OUT="${FFT256_PNR_OUT:-$(<"$STAGE/trial-output")}"
        elif ! cmp -s "$STAGE/netlist.v" "$COMMITTED_NETLIST"; then
            # Stages predating trial-output still carry their submitted input.
            TRIAL=true
        fi
        ;;
    *) usage ;;
esac
check_out

if [[ "$MODE" == --attach ]]; then
    COLLECT_MODE=attach
    cd "$STAGE"
    klt place-and-route pnr_request.json --backend batch \
        --attach .klt/place-and-route/par-submit.json \
        --format json >"$STAGE/response.json"
    collect
    echo "stage: $STAGE (kept; its .klt/place-and-route/openroad-logs/ holds the engine logs)"
    exit 0
fi

# The batch backend uploads the request's directory, so the netlist must sit
# inside it: stage the request and a copy of the netlist in a scratch dir.
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/fft256-pnr-stage.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
cp "$NETLIST" "$STAGE/netlist.v"
python3 - "$ROOT/layout/pnr_request.json" "$STAGE/pnr_request.json" <<'PY'
import json, sys
req = json.load(open(sys.argv[1]))
req["netlist"] = "netlist.v"
json.dump(req, open(sys.argv[2], "w"), indent=2)
PY

cd "$STAGE"
if [[ "$MODE" == --submit-only ]]; then
    klt place-and-route pnr_request.json --backend batch \
        --submit-only "${CAPACITY_ARGS[@]}" --format json >"$STAGE/submit.json"
    trap - EXIT
    if [[ "$TRIAL" == true ]]; then
        printf '%s\n' "$OUT" > "$STAGE/trial-output"
    fi
    python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); print("job:", d["job_id"])' "$STAGE/submit.json"
    echo "stage: $STAGE"
    exit 0
fi

klt place-and-route pnr_request.json --backend batch \
    "${CAPACITY_ARGS[@]}" --format json >"$STAGE/response.json"

collect

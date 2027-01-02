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
#                                 directory that holds a run, on disk or in
#                                 Git, is never written again: a new route of
#                                 the design is a new revision,
#                                 layout/revisions/NAME. --submit-only saves
#                                 it, so --attach needs it only to collect
#                                 elsewhere.
#   FFT256_PNR_SCRATCH=1          scratch collection (verify.sh sets it):
#                                 nothing is stored or published. Like a trial,
#                                 the stage remembers this on --attach.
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

# klt installs artifacts in the stage on every attach. Lock its directory
# before opening response.json and keep the descriptor until the shell exits,
# including while collect reads, measures and copies the installed files.
lock_stage() {
    exec {stage_lock}<"$STAGE"
    flock -n "$stage_lock" || {
        echo "error: cannot lock $STAGE; retry when the other submission or attachment finishes" >&2
        exit 1
    }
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
    python3 "$ROOT/layout/revision.py" available "$OUT"
}

collect() {
    local args=(--mode "$COLLECT_MODE")
    check_out
    [[ "$TRIAL" == false && "$SCRATCH" == false ]] || args+=(--scratch)
    # Fills $OUT in one rename, after any upload has succeeded.
    python3 "$ROOT/layout/revision.py" collect "$STAGE" "$OUT" "${args[@]}"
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
        lock_stage
        if [[ -f "$STAGE/trial-output" ]]; then
            TRIAL=true
            OUT="${FFT256_PNR_OUT:-$(<"$STAGE/trial-output")}"
        elif [[ -f "$STAGE/scratch-output" ]]; then
            SCRATCH=true
            OUT="${FFT256_PNR_OUT:-$(<"$STAGE/scratch-output")}"
        elif [[ -f "$STAGE/verification.json" ]]; then
            # A missing destination cannot turn a verification into a revision.
            SCRATCH=true
        elif [[ -f "$STAGE/revision-output" ]]; then
            # A route of the design stays one however the checkout has changed:
            # as a trial its stream would escape the size rule. collect checks
            # the staged input against the commit.
            if [[ "$TRIAL" == true || "$SCRATCH" == true ]]; then
                echo "error: $STAGE was submitted as a route of the design; unset FFT256_PNR_NETLIST and FFT256_PNR_SCRATCH" >&2
                exit 2
            fi
            OUT="${FFT256_PNR_OUT:-$(<"$STAGE/revision-output")}"
        elif [[ "$TRIAL" == false && "$SCRATCH" == false ]] && ! cmp -s "$STAGE/netlist.v" "$COMMITTED_NETLIST"; then
            # A stage that saved no mode could be an old trial or a route of an
            # earlier design. Do not guess.
            echo "error: $STAGE does not say how it was submitted and its netlist is not the checkout's; to collect it as a trial set FFT256_PNR_NETLIST=$STAGE/netlist.v and FFT256_PNR_OUT" >&2
            exit 2
        fi
        ;;
    *) usage ;;
esac
check_out

if [[ "$MODE" == --attach ]]; then
    COLLECT_MODE=attach
    cd "$STAGE"
    # klt merges what it receives into this directory. Move an earlier attach's
    # files out first, or one that this attach does not deliver would pass for
    # new. Only the latest set is kept.
    python3 "$ROOT/layout/revision.py" set-aside "$STAGE"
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
    # Keep the stage private until its local instructions are saved. Write
    # them after klt uploads the request directory.
    lock_stage
    klt place-and-route pnr_request.json --backend batch \
        --submit-only "${CAPACITY_ARGS[@]}" --format json >"$STAGE/submit.json"
    if [[ "$TRIAL" == true ]]; then
        printf '%s\n' "$OUT" > "$STAGE/trial-output"
    elif [[ "$SCRATCH" == true ]]; then
        printf '%s\n' "$OUT" > "$STAGE/scratch-output"
        if [[ -n "${FFT256_PNR_SELECTION:-}" ]]; then
            printf '%s\n' "$FFT256_PNR_SELECTION" > "$STAGE/verification.json"
        fi
    else
        printf '%s\n' "$OUT" > "$STAGE/revision-output"
    fi
    trap - EXIT
    python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); print("job:", d["job_id"])' "$STAGE/submit.json"
    echo "stage: $STAGE"
    exit 0
fi

klt place-and-route pnr_request.json --backend batch \
    "${CAPACITY_ARGS[@]}" --format json >"$STAGE/response.json"

collect

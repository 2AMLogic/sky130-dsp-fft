#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REQUEST="$ROOT/layout/drc-request.json"
REPORT="$ROOT/layout/drc-report.json"
STREAM="$ROOT/layout/out/fft256_stream.gds.gz"
MODE="${1:-}"
# The client that produced the committed report. The released 0.10.0 client
# rejects the request's `omit_deck_output` and `portable_paths` fields.
KLT_REV=850f437d96a1011726072993f0ee7bde29f06bc7
KLT=(uvx --from "git+https://github.com/2AMLogic/klayout-tools@$KLT_REV" klt)
BATCH_TIMEOUT_S=3400
CAPACITY_ARGS=()
if [[ -n "${FFT256_DRC_CAPACITY_WAIT_S:-}" ]]; then
    CAPACITY_ARGS=(--wait-for-capacity "$FFT256_DRC_CAPACITY_WAIT_S")
fi
TIMEOUT_ARGS=(--batch-timeout-s "${FFT256_DRC_BATCH_TIMEOUT_S:-$BATCH_TIMEOUT_S}")

usage() {
    cat >&2 <<EOF
usage: $0              run layout/drc-request.json on the batch fleet; collect layout/drc-report.json
       $0 --check      re-hash the stream and deck layout/drc-report.json names
env: FFT256_DRC_CAPACITY_WAIT_S=N   override the request's batch.capacity_wait_s
     FFT256_DRC_BATCH_TIMEOUT_S=N   bound the runner's klt drc at N seconds
EOF
    exit 2
}

case "$MODE" in
    "") ;;
    --check) ;;
    *) usage ;;
esac

if [[ "$MODE" == --check ]]; then
    "${KLT[@]}" drc "$STREAM" --check "$REPORT" --format text
    exit
fi

[[ -f "$STREAM" ]] || { echo "error: $STREAM is missing" >&2; exit 1; }
rc=0
"${KLT[@]}" drc "$REQUEST" --backend batch --batch-root "$ROOT/layout" \
    "${CAPACITY_ARGS[@]}" "${TIMEOUT_ARGS[@]}" --format text >/dev/null || rc=$?
case "$rc" in
    0|3|4) exit "$rc" ;;
    *) echo "error: klt drc exited $rc; $REPORT was not rewritten" >&2; exit "$rc" ;;
esac

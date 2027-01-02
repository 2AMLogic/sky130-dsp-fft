#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# The stream item 2 of the block manifest selects. A revision under
# layout/revisions has its request and report beside its stream.
SELECTED="$(python3 "$ROOT/layout/revision.py" selected --field path)"
STREAM="$ROOT/$SELECTED"
REPORT="$ROOT/layout/drc-report.json"
[[ "${SELECTED%/*}" == layout/out ]] || REPORT="${STREAM%/*}/drc-report.json"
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
usage: $0              run layout/drc-request.json on the batch fleet; collect ${REPORT#"$ROOT"/}
       $0 --check      re-hash the stream and deck ${REPORT#"$ROOT"/} names
Both read the stream the block manifest selects ($SELECTED).
One the artifact store holds is first fetched and verified with klt artifact get
(klt on PATH, KLT_ARTIFACT_BROKER).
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

python3 "$ROOT/layout/revision.py" fetch >/dev/null
if [[ "$MODE" == --check ]]; then
    "${KLT[@]}" drc "$STREAM" --check "$REPORT" --format text
    exit
fi

REQUEST="$(cd "$ROOT" && python3 layout/revision.py request layout/drc-request.json)"
TREE="$ROOT"
if ! git -C "$ROOT" ls-files --error-unmatch -- "$SELECTED" >/dev/null 2>&1; then
    # klt uploads tracked files only, and Git does not hold this stream. Give it
    # a throwaway repository with the request's inputs at the same paths. klt
    # refuses an upload over 64 MiB uncompressed (layout/README.md, "Replay").
    TREE="$(mktemp -d "${TMPDIR:-/tmp}/fft256-drc-tree.XXXXXX")"
    trap 'rm -rf "$TREE"' EXIT
    for file in "$SELECTED" "$REQUEST" layout/drc-negctl.gds layout/drc-rule-categories.txt; do
        install -D -m 644 "$ROOT/$file" "$TREE/$file"
    done
    git -C "$TREE" init -q
    git -C "$TREE" add -f -- .
fi
rc=0
"${KLT[@]}" drc "$TREE/$REQUEST" --backend batch --batch-root "$TREE/layout" \
    "${CAPACITY_ARGS[@]}" "${TIMEOUT_ARGS[@]}" --format text >/dev/null || rc=$?
case "$rc" in
    0|3|4)
        [[ "$TREE" == "$ROOT" ]] || cp "$TREE/${REPORT#"$ROOT"/}" "$REPORT"
        exit "$rc"
        ;;
    *) echo "error: klt drc exited $rc; $REPORT was not rewritten" >&2; exit "$rc" ;;
esac

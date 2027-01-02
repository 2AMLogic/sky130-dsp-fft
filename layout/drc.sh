#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
# The stream item 2 of the block manifest selects when this starts; every later
# step refuses another. Only the historical route, whose request is the template,
# keeps its report here. Any other has its request and report beside its stream.
SELECTION="$(python3 layout/revision.py selected)"
STREAM="$(python3 layout/revision.py field "$SELECTION" path)"
REPORT=layout/drc-report.json
[[ "$STREAM" == layout/out/fft256_stream.gds.gz ]] || REPORT="${STREAM%/*}/drc-report.json"
MODE="${1:-}"
# The client that produced the committed report. The released 0.10.0 client
# rejects the request's `omit_deck_output` and `portable_paths` fields.
KLT_REV=850f437d96a1011726072993f0ee7bde29f06bc7
KLT_SPEC="git+https://github.com/2AMLogic/klayout-tools@$KLT_REV"
# The first release whose batch runner fetches a layout named by URL and SHA-256.
KLT_URL_SPEC="klayout-tools==0.10.18"
UPLOAD_LIMIT_BYTES=67108864  # klt's cap on the files of one batch job
STREAM_URL="${FFT256_DRC_STREAM_URL:-}"
BATCH_TIMEOUT_S=3400
CAPACITY_ARGS=()
if [[ -n "${FFT256_DRC_CAPACITY_WAIT_S:-}" ]]; then
    CAPACITY_ARGS=(--wait-for-capacity "$FFT256_DRC_CAPACITY_WAIT_S")
fi
TIMEOUT_ARGS=(--batch-timeout-s "${FFT256_DRC_BATCH_TIMEOUT_S:-$BATCH_TIMEOUT_S}")

usage() {
    cat >&2 <<EOF
usage: $0              run layout/drc-request.json on the batch fleet; collect $REPORT
       $0 --check      re-hash the stream and deck $REPORT names
Both read the stream the block manifest selects ($STREAM).
One the artifact store holds is first fetched and verified with klt artifact get
(klt on PATH, KLT_ARTIFACT_BROKER).
env: FFT256_DRC_STREAM_URL=URL      public copy of the uncompressed selected stream
                                    for the runner to download, pinned to its
                                    SHA-256; required for one over 64 MiB
     FFT256_DRC_CAPACITY_WAIT_S=N   override the request's batch.capacity_wait_s
     FFT256_DRC_BATCH_TIMEOUT_S=N   bound the runner's klt drc at N seconds
EOF
    exit 2
}

case "$MODE" in
    "") ;;
    --check) ;;
    *) usage ;;
esac

python3 layout/revision.py fetch "$SELECTION" >/dev/null
if [[ "$MODE" == --check ]]; then
    python3 layout/revision.py bound "$REPORT" "$SELECTION"
    uvx --from "$KLT_SPEC" klt drc "$STREAM" --check "$REPORT" --format text
    exit
fi

INPUTS=(layout/drc-negctl.gds layout/drc-rule-categories.txt)
if [[ -n "$STREAM_URL" ]]; then
    KLT_SPEC="$KLT_URL_SPEC"
elif (( $(stat -c %s "$STREAM") > UPLOAD_LIMIT_BYTES )); then
    echo "error: $STREAM is over the 64 MiB a batch job can upload; publish it uncompressed and set" \
        "FFT256_DRC_STREAM_URL (layout/README.md, \"Replay\")" >&2
    exit 1
else
    INPUTS+=("$STREAM")
fi
REQUEST="$(python3 layout/revision.py request layout/drc-request.json "$SELECTION" ${STREAM_URL:+--url "$STREAM_URL"})"

# klt uploads the tracked files of a repository. Give it a throwaway one with the
# request's inputs at the same paths: Git may not hold this stream, and the report
# is written there, so nothing is published before it is checked.
TREE="$(mktemp -d "${TMPDIR:-/tmp}/fft256-drc-tree.XXXXXX")"
trap 'rm -rf "$TREE"' EXIT
for file in "$REQUEST" "${INPUTS[@]}"; do
    install -D -m 644 "$file" "$TREE/$file"
done
git -C "$TREE" init -q
git -C "$TREE" add -f -- .
rc=0
uvx --from "$KLT_SPEC" klt drc "$TREE/$REQUEST" --backend batch --batch-root "$TREE/layout" \
    "${CAPACITY_ARGS[@]}" "${TIMEOUT_ARGS[@]}" --format text >/dev/null || rc=$?
case "$rc" in
    0|3|4)
        python3 layout/revision.py bound "$TREE/$REPORT" "$SELECTION"
        mv -f "$TREE/$REPORT" "$REPORT"
        exit "$rc"
        ;;
    *) echo "error: klt drc exited $rc; $REPORT was not rewritten" >&2; exit "$rc" ;;
esac

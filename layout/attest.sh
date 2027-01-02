#!/usr/bin/env bash
# Re-attest the stream item 2 of the block manifest selects: re-run the
# attestation's checks (readable, top cell, grid) on the stream's bytes and
# compare them with the committed envelope (`klt signoff --attest 2 --check`).
#
# A stream the artifact store holds is first fetched and verified with
# `klt artifact get` (`klt` on PATH, KLT_ARTIFACT_BROKER); without it this
# stops. CI has no store access and runs `layout/revision.py custody` instead.
#
#   FFT256_ATTEST_KLT=KLT   check with KLT instead of the release or commit the
#                           envelope says it was minted with (fetched with uvx)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

[[ $# -eq 0 ]] || { echo "usage: $0" >&2; exit 2; }
SELECTION="$(python3 layout/revision.py selected)"
ATTESTATION="$(python3 layout/revision.py field "$SELECTION" attestation)"
STREAM="$(python3 layout/revision.py fetch "$SELECTION")"
if [[ -n "${FFT256_ATTEST_KLT:-}" ]]; then
    KLT=("$FFT256_ATTEST_KLT")
else
    SPEC="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["provenance"]["klt_reinstall_spec"])' "$ATTESTATION")"
    KLT=(uvx --from "$SPEC" klt)
fi
"${KLT[@]}" signoff --attest 2 --input "$STREAM" --check "$ATTESTATION"

#!/bin/sh
# T1 item 4 (LVS clean): the routed stream against its as-built gate-level
# netlist (issue #19).
#
# Tool versions used for the committed report (also recorded in the report's
# provenance):
#   klayout-tools 0.10.12 (PyPI release); the 0.10.0 that grades the verdict
#     record did not finish this request (see lvs/README.md)
#   KLayout 0.30.14 (the klayout wheel that build resolves)
#   PDK: sky130A, open_pdks f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7 (the
#     revision verification/toolchain.json pins), resolved from $PDK_ROOT
#     (default ~/.ciel)
#
# Run from anywhere; the script cds to the repository root. Two forms:
#
#   FFT256_LVS_FORCE=1 ./lvs/run.sh  # fresh compare from an evidence checkout
#   ./lvs/run.sh --check            # re-hash the cited inputs, library and deck
#
# The fresh compare is one single-threaded KLayout run: about 47 minutes on a
# GitHub-hosted runner. Both signal and power must match to publish a report.
# Each failing report is kept in its own scratch directory for diagnosis.
#
# The stream is the one item 2 of the block manifest selects when this starts. A
# report is checked or published only if it is of that stream and its as-built
# netlist and the record still selects them. For the historical route,
# layout/out/fft256_stream.gds.gz, the request and report are the ones in this
# directory. For any other the as-built netlist, request and report are the ones
# beside its stream; if the artifact store holds the stream, both forms first
# fetch and verify it (`klt` on PATH, KLT_ARTIFACT_BROKER) and stop if they cannot.
set -eu
cd "$(dirname "$0")/.."

SELECTION=$(python3 layout/revision.py selected)
STREAM=$(python3 layout/revision.py field "$SELECTION" path)
REPORT=lvs/fft256_stream.lvs.report.json.gz
[ "$STREAM" = layout/out/fft256_stream.gds.gz ] || REPORT="${STREAM%/*}/${REPORT##*/}"
PIN="klayout-tools==0.10.12"
export PDK_ROOT="${PDK_ROOT:-$HOME/.ciel}"

if [ "${1:-}" = "--check" ]; then
    python3 layout/revision.py fetch "$SELECTION" > /dev/null
    python3 layout/revision.py bound "$REPORT" "$SELECTION"
    # Name the inputs: klt would otherwise re-hash whichever files the report names.
    exec uvx --from "$PIN" klt lvs --check "$REPORT" --layout "$STREAM" \
        --reference "${STREAM%/*}/fft256_stream.asbuilt.v" --format json
fi

if [ -e "$REPORT" ] && [ "${FFT256_LVS_FORCE:-0}" != 1 ]; then
    echo "error: $REPORT exists; move it aside or set FFT256_LVS_FORCE=1" >&2
    exit 1
fi

python3 layout/revision.py fetch "$SELECTION" > /dev/null
REQUEST=$(python3 layout/revision.py request lvs/fft256_stream.lvs.request.json "$SELECTION")

tmpdir=$(mktemp -d lvs/.run-lvs.XXXXXX)
candidate="$tmpdir/${REPORT##*/}"
cleanup() {
    rm -rf "$tmpdir"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

rc=0
uvx --from "$PIN" klt lvs "$REQUEST" --progress --format json -o "$candidate" > /dev/null || rc=$?

# klt's exit status can be 0 even when the power verdict is not a match.
if [ "$rc" -eq 0 ]; then
    python3 -I - "$candidate" <<'PY' || rc=$?
import gzip
import json
import sys

try:
    with gzip.open(sys.argv[1], "rt", encoding="utf-8") as handle:
        report = json.load(handle)
    signal = report.get("status")
    power = report.get("power_connectivity", {}).get("status")
except (AttributeError, EOFError, OSError, ValueError) as exc:
    sys.exit(f"error: cannot read LVS verdicts: {exc}")

if (signal, power) != ("match", "match"):
    print(f"error: LVS requires two matches (signal={signal!r}, power={power!r})", file=sys.stderr)
    sys.exit(3)
PY
fi
[ "$rc" -ne 0 ] || python3 layout/revision.py bound "$candidate" "$SELECTION" || rc=$?

if [ "$rc" -ne 0 ]; then
    if [ -f "$candidate" ]; then
        trap - EXIT
        echo "error: LVS failed (exit $rc); report kept at $candidate" >&2
    else
        echo "error: LVS failed (exit $rc) without writing a report" >&2
    fi
    exit "$rc"
fi

if [ "${FFT256_LVS_FORCE:-0}" = 1 ]; then
    mv -f "$candidate" "$REPORT"
else
    # Publish atomically if another run has not already created the report.
    ln "$candidate" "$REPORT"
fi
echo "klt lvs: signal and power match -> $REPORT"

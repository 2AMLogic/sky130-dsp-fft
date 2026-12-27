#!/bin/sh
# T1 item 4 (LVS clean): the routed stream against its as-built gate-level
# netlist (issue #19).
#
# Tool versions used for the committed report (also recorded in the report's
# provenance):
#   klayout-tools 0.10.14.dev503+gd9a84cf545e8, installed from that commit --
#     the released 0.10.0 that grades the verdict record did not finish this
#     request in 95 minutes (see lvs/README.md)
#   KLayout 0.30.14 (the klayout wheel that build resolves)
#   PDK: sky130A, open_pdks f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7 (the
#     revision verification/toolchain.json pins), resolved from $PDK_ROOT
#     (default ~/.ciel)
#
# Run from anywhere; the script cds to the repository root. Two forms:
#
#   ./lvs/run.sh             # fresh compare -> lvs/fft256_stream.lvs.report.json.gz
#   ./lvs/run.sh --check     # klt lvs --check: re-hash the committed report's
#                            # layout, reference, pin-order library and deck
#
# The fresh compare is one single-threaded KLayout run: about 27 minutes and
# 4 GB on the committed stream. It writes a scratch file first and moves it
# into place only on a verdict (exit 0 or 3); FFT256_LVS_FORCE=1 lets it
# replace a committed report.
set -eu
cd "$(dirname "$0")/.."

REQUEST=lvs/fft256_stream.lvs.request.json
REPORT=lvs/fft256_stream.lvs.report.json.gz
PIN="klayout-tools@git+https://github.com/2AMLogic/klayout-tools@d9a84cf545e8617409ac61b563fec90c0d23fd11"
export PDK_ROOT="${PDK_ROOT:-$HOME/.ciel}"

if [ "${1:-}" = "--check" ]; then
    exec uvx --from "$PIN" klt lvs --check "$REPORT" --format json
fi

if [ -e "$REPORT" ] && [ "${FFT256_LVS_FORCE:-0}" != 1 ]; then
    echo "error: $REPORT exists; move it aside or set FFT256_LVS_FORCE=1" >&2
    exit 1
fi

tmpdir=$(mktemp -d lvs/.run-lvs.XXXXXX)
cleanup() {
    rm -rf "$tmpdir"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

rc=0
uvx --from "$PIN" klt lvs "$REQUEST" --progress --format json \
    -o "$tmpdir/$(basename "$REPORT")" > "$tmpdir/stdout.json" \
    || rc=$?

# 0 = match, 3 = mismatch (a verdict either way); anything else is no verdict.
if [ "$rc" -ne 0 ] && [ "$rc" -ne 3 ]; then
    echo "error: klt lvs exited $rc (no verdict); the committed report is unchanged" >&2
    exit "$rc"
fi
mv -f "$tmpdir/$(basename "$REPORT")" "$REPORT"
echo "klt lvs: exit $rc -> $REPORT"
exit "$rc"

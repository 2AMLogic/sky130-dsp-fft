#!/bin/sh
# Pre-route STA evidence for the clock-constrained gate-level netlist
# (issue #165), the successor of run-sta.sh's baseline: one 16-corner
# `klt sta` request over netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v.
# The request carries the three signoff corners and the full shipped set,
# so there is no second signoff-only request; timing/compare-sta.py reads
# both views from the one report and checks it against the baseline.
#
# Tool versions are run-sta.sh's: klayout-tools 0.9.2 (uvx), OpenROAD from
# $PATH, the PDK revision verification/toolchain.json pins.
#
# Run from anywhere; the script cds to the repository root because klt sta
# resolves its scratch dir under the cwd (klayout-tools#5753):
#
#   ./timing/run-sta-clk20ns.sh
#
# Freshness of the report is by re-run until klt sta grows --check/--rerun
# (klayout-tools#5841).
set -eu
cd "$(dirname "$0")/.."

tmpdir=$(mktemp -d timing/.run-sta-clk20ns.XXXXXX)
cleanup() {
    rm -rf "$tmpdir"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

report_tmp="$tmpdir/fft256.clk20ns.sta.report.json"

uvx --from "klayout-tools==0.9.2" klt sta timing/fft256.clk20ns.sta.request.json \
    --format json > "$report_tmp"

mv -f "$report_tmp" timing/fft256.clk20ns.sta.report.json

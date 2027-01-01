#!/bin/sh
# OpenSTA path probe over a gate-level netlist (issue #165).
#
# `klt sta` reports one worst path per corner, and on this design that path
# is the global enable net, which hides every other limiting path. This
# script loads a netlist the way the `klt sta` Tcl does (liberty, LEF,
# Verilog, ideal 20 ns clock on `clk`, no I/O delays, no wire-load override,
# no parasitics) and prints, per corner, the worst setup path of each
# endpoint class (enable pins, reorder-buffer write data, multiplier and
# stage register data) and the max-capacitance violators, an electrical
# check `klt sta` does not run.
#
#   timing/probe-paths.sh [netlist]      default: the clk20ns netlist
#   PROBE_DETAIL=1 ...                   also print each worst path in full
#   PROBE_CORNERS="c1 c2 ..."            default: the three signoff corners
#   PROBE_BLOCKS=1 ...                   also the worst path into each stage
#                                         and multiplier, plus the register
#                                         stages reached from the twiddle input
#   PROBE_THROUGH="pin ..."              also the worst path through each of
#                                         these pins, e.g. _37_/X, the gate
#                                         that forms `en` (issue #374)
#
# Needs an `openroad` on PATH and the sky130A PDK at the revision pinned in
# verification/toolchain.json, under $PDK_ROOT (default ~/.ciel). The
# endpoint patterns name this design's hierarchy (u_core, u_ro, u_m*, u_s*).
# The variables the Tcl script reads carry the OPENROAD_ prefix because the
# docker `openroad` wrapper forwards only PLATFORM_DIR and OPENROAD_* by name
# (klayout-tools#3821); any other name is invisible inside the container.
set -eu
cd "$(dirname "$0")/.."

netlist=${1:-netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v}
case $netlist in /*) ;; *) netlist="$PWD/$netlist" ;; esac
corners=${PROBE_CORNERS:-"ss_100C_1v60 tt_025C_1v80 ff_n40C_1v95"}
detail=${PROBE_DETAIL:-0}
blocks=${PROBE_BLOCKS:-0}
through=${PROBE_THROUGH:-}
pdk_root=${PDK_ROOT:-"$HOME/.ciel"}
revision=$(python3 -c "import json; print(json.load(open('verification/toolchain.json'))['pdk']['revision'])")
libdir="$pdk_root/ciel/sky130/versions/$revision/sky130A/libs.ref/sky130_fd_sc_hd"

mkdir -p .klt
stage=$(mktemp -d "$PWD/.klt/probe-paths.XXXXXX")
out="$stage/probe.out"
cleanup() {
    rm -rf "$stage"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

status=0
for corner in $corners; do
    echo "PROBE_CORNER	$corner" >>"$out"
    OPENROAD_FFT_PROBE_NETLIST="$netlist" OPENROAD_FFT_PROBE_LIBDIR="$libdir" \
        OPENROAD_FFT_PROBE_CORNER="$corner" OPENROAD_FFT_PROBE_DETAIL="$detail" \
        OPENROAD_FFT_PROBE_BLOCKS="$blocks" OPENROAD_FFT_PROBE_THROUGH="$through" \
        openroad -no_init -exit timing/probe-paths.tcl >>"$out" 2>&1 || status=$?
done

if [ "$detail" = 1 ] || [ "$status" -ne 0 ]; then
    cat "$out"
else
    grep '^PROBE_CORNER\|^PROBE_PATH\|^PROBE_BLOCK\|^PROBE_STAGE\|^PROBE_THROUGH' "$out"
    awk '/^PROBE_CORNER/{corner=$2; next} /^PROBE_CAP_BEGIN/{n=0; split("", top); next} \
         /^PROBE_CAP_END/{printf "PROBE_CAP\t%s\t%d\n", corner, n; for (i=1; i<=n && i<=3; i++) print "  " top[i]; next} \
         corner!="" && /\(VIOLATED\)/{n++; if (n<=3) top[n]=$0}' "$out"
fi
exit "$status"

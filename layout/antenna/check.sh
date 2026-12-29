#!/usr/bin/env bash
# Per-pin antenna report of a routed DEF, without re-routing anything.
#
#   layout/antenna/check.sh ROUTED.def OUT.rpt
#
# Run it where `openroad` can see both paths (a containerised openroad mounts
# the working directory and /tmp, and does not pass the environment through).
# PDK_LIB overrides the sky130_fd_sc_hd library directory.
set -euo pipefail
[[ $# -eq 2 ]] || { echo "usage: $0 ROUTED.def OUT.rpt" >&2; exit 2; }
def="$(realpath "$1")"
rpt="$(realpath -m "$2")"
lib="${PDK_LIB:-${PDK_ROOT:-$HOME/.ciel}/sky130A/libs.ref/sky130_fd_sc_hd}"
[[ "$def" != "$rpt" ]] || { echo "error: OUT.rpt is the input DEF" >&2; exit 2; }
# No report from an earlier run may survive a failed one.
rm -f "$rpt"
work="$(mktemp -d "$(dirname "$rpt")/.antenna-check.XXXXXX")"
trap 'rm -rf "$work"' EXIT
cat >"$work/check.tcl" <<TCL
read_lef {$lib/techlef/sky130_fd_sc_hd__nom.tlef}
read_lef {$lib/lef/sky130_fd_sc_hd.lef}
read_def {$def}
check_antennas -verbose -report_file {$work/report}
puts "===DONE==="
TCL
rc=0
openroad -no_init -exit "$work/check.tcl" 2>&1 | tee "$work/log" || rc=$?
# openroad -exit can return 0 after a Tcl error, so require the end marker.
if [[ $rc -ne 0 || ! -f "$work/report" ]] || ! grep -qx '===DONE===' "$work/log"; then
    echo "error: antenna check did not complete (openroad exit $rc); no report written" >&2
    exit 1
fi
mv "$work/report" "$rpt"

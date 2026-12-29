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
tcl="$(mktemp "${TMPDIR:-/tmp}/antenna-check.XXXXXX.tcl")"
trap 'rm -f "$tcl"' EXIT
cat >"$tcl" <<TCL
read_lef {$lib/techlef/sky130_fd_sc_hd__nom.tlef}
read_lef {$lib/lef/sky130_fd_sc_hd.lef}
read_def {$def}
check_antennas -verbose -report_file {$rpt}
TCL
openroad -no_init -exit "$tcl"

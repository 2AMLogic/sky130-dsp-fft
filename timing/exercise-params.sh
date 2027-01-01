#!/bin/sh
# Bounded generator-parameter experiment under the 20 ns clock target. The
# RTL is generated from one parameter file into a scratch directory,
# synthesized with the sources order, corner and target of
# synth/fft256.clk20ns.synth.json under klayout-tools==0.9.0
# (KLT_SYNTH_VERSION overrides; KLT_SYNTH_CORNER maps in another liberty
# corner), compared by cell count, flops and area with the two committed
# reports, and its netlist is probed by timing/probe-paths.sh at the three
# signoff corners. The scratch directory is removed; nothing is kept unless
# KEEP_NETLIST=FILE names where to copy the mapped netlist (issue #349).
#
#   timing/exercise-params.sh PARAMS_FILE [LABEL]
#
# LABEL names the experiment's row of the comparison table (default: the
# parameter file's name). timing/exercise-4mult.sh runs the
# complex_mult=4mult experiment through it with a printed parameter file;
# the pipeline=2 experiment (issue #286) is
#   timing/exercise-params.sh rtl/params/fft256.pipeline2.params
set -eu
cd "$(dirname "$0")/.."

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    echo "usage: timing/exercise-params.sh PARAMS_FILE [LABEL]" >&2
    exit 2
fi
params=$1
label=${2:-$(basename "$1")}
corner=${KLT_SYNTH_CORNER:-tt_025C_1v80}
case $params in /*) ;; *) params="$PWD/$params" ;; esac

klt="uvx --from klayout-tools==${KLT_SYNTH_VERSION:-0.9.0} klt"
mkdir -p .klt
stage=$(mktemp -d "$PWD/.klt/exercise-params.XXXXXX")
cleanup() {
    rm -rf "$stage"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

python3 -m rtl.gen "$params" "$stage/gen" >/dev/null
mkdir "$stage/wrapper"
cp rtl/wrapper/fft256_stream.sv "$stage/wrapper/"
python3 - synth/fft256.clk20ns.synth.json "$stage/synth.json" "$corner" "$stage/gen" <<'PY'
import json, os, sys
request = json.load(open(sys.argv[1]))
wrapper = request["sources"][0].rsplit("/", 1)[1]
# The generated files in name order, which is the committed request's order.
# They are read from the scratch directory because the set depends on the
# parameters: a core without a stall port has no fft_enreg.v (issue #374).
request["sources"] = ["wrapper/%s" % wrapper] + [
    "gen/%s" % name for name in sorted(os.listdir(sys.argv[4]))]
request["pdk"]["corner"] = sys.argv[3]
json.dump(request, open(sys.argv[2], "w"), indent=2)
PY

$klt synthesize "$stage/synth.json" --format json >"$stage/synth.report.json"
netlist=$(python3 -c "import json, sys; print(json.load(open(sys.argv[1]))['netlist_path']['path'])" "$stage/synth.report.json")
cp "$netlist" "$stage/netlist.v"
if [ -n "${KEEP_NETLIST:-}" ]; then
    cp "$stage/netlist.v" "$KEEP_NETLIST"
fi

python3 - "$stage/synth.report.json" synth/fft256.synth.report.json synth/fft256.clk20ns.synth.report.json "$label" <<'PY'
import json, sys
rows = []
for path, label in zip(sys.argv[1:4], (sys.argv[4], "3mult pipeline=1, no target",
                                       "3mult pipeline=1, 20 ns target")):
    d = json.load(open(path))
    cells = d["instance_counts_by_type"]
    flops = sum(n for cell, n in cells.items()
                if cell.endswith(("__dfxtp_1", "__edfxtp_1")))
    rows.append("%-30s %6d cells  %6d flops  %.4f um2  %.4f um2 sequential  %d cell types" % (
        label, d["instance_count"], flops, d["area_um2"], d["sequential_area_um2"], len(cells)))
print("\n".join(rows))
d = json.load(open(sys.argv[1]))
print("netlist sha256", d["netlist_sha256"])
print("mapped in", d["provenance"]["deck"]["name"], "for a",
      d["clock_targets"]["delay_target_ps"], "ps target via",
      d["clock_targets"]["delay_target_basis"])
PY
timing/probe-paths.sh "$stage/netlist.v"

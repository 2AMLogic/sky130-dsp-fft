#!/bin/sh
# Bounded generator-parameter experiment for issue #165: the ruled schedule
# (rtl/params/fft256.params) with complex_mult=4mult, the other multiplier
# mapping the generator has. 3mult puts three adders in front of its three
# multipliers; 4mult drops them for a fourth multiplier.
#
#   timing/exercise-4mult.sh              timing leg: generate, synthesize, probe
#   timing/exercise-4mult.sh --params     print the experiment's parameter file
#
# Timing leg: the RTL is generated into a scratch directory, synthesized
# with the sources order, corner and 20 ns target of
# synth/fft256.clk20ns.synth.json under klayout-tools==0.9.0
# (KLT_SYNTH_VERSION overrides), and probed by timing/probe-paths.sh at the
# three signoff corners. Nothing is kept; the scratch directory is removed.
# Functional leg (bit-exact against the model), with the printed file:
#   timing/exercise-4mult.sh --params > /tmp/fft256.4mult.params
#   GEN_EXACT_PARAMS=/tmp/fft256.4mult.params make -C verification gen-exact
set -eu
script=$(cd "$(dirname "$0")" && pwd)/$(basename "$0")
cd "$(dirname "$0")/.."

if [ "${1:-}" = --params ]; then
    sed 's/^complex_mult=3mult$/complex_mult=4mult/' rtl/params/fft256.params
    exit 0
fi

klt="uvx --from klayout-tools==${KLT_SYNTH_VERSION:-0.9.0} klt"
mkdir -p .klt
stage=$(mktemp -d "$PWD/.klt/exercise-4mult.XXXXXX")
cleanup() {
    rm -rf "$stage"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

"$script" --params >"$stage/fft256.4mult.params"
python3 -m rtl.gen "$stage/fft256.4mult.params" "$stage/gen" >/dev/null
mkdir "$stage/wrapper"
cp rtl/wrapper/fft256_stream.sv "$stage/wrapper/"
python3 - synth/fft256.clk20ns.synth.json "$stage/fft256.4mult.synth.json" <<'PY'
import json, sys
request = json.load(open(sys.argv[1]))
names = [s.rsplit("/", 1)[1] for s in request["sources"]]
request["sources"] = ["wrapper/%s" % names[0]] + ["gen/%s" % n for n in names[1:]]
json.dump(request, open(sys.argv[2], "w"), indent=2)
PY

$klt synthesize "$stage/fft256.4mult.synth.json" --format json >"$stage/fft256.4mult.synth.report.json"
netlist=$(python3 -c "import json, sys; print(json.load(open(sys.argv[1]))['netlist_path']['path'])" "$stage/fft256.4mult.synth.report.json")
cp "$netlist" "$stage/netlist.v"

python3 - "$stage/fft256.4mult.synth.report.json" synth/fft256.synth.report.json synth/fft256.clk20ns.synth.report.json <<'PY'
import json, sys
rows = []
for path, label in zip(sys.argv[1:], ("complex_mult=4mult, 20 ns target", "3mult, no target", "3mult, 20 ns target")):
    d = json.load(open(path))
    cells = d["instance_counts_by_type"]
    rows.append("%-30s %6d cells  %.4f um2  %.4f um2 sequential  %d cell types" % (
        label, d["instance_count"], d["area_um2"], d["sequential_area_um2"], len(cells)))
print("\n".join(rows))
d = json.load(open(sys.argv[1]))
print("netlist sha256", d["netlist_sha256"])
print("clock target", d["clock_targets"]["delay_target_ps"], "ps via", d["clock_targets"]["delay_target_basis"])
PY
timing/probe-paths.sh "$stage/netlist.v"

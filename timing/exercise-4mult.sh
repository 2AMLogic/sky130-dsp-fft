#!/bin/sh
# Bounded generator-parameter experiment for issue #165: the ruled schedule
# (rtl/params/fft256.params) with complex_mult=4mult, the other multiplier
# mapping the generator has. 3mult puts three adders in front of its three
# multipliers; 4mult drops them for a fourth multiplier.
#
#   timing/exercise-4mult.sh              timing leg: generate, synthesize, probe
#   timing/exercise-4mult.sh --params     print the experiment's parameter file
#
# Timing leg: timing/exercise-params.sh on the printed file: the RTL is
# generated into a scratch directory, synthesized with the sources order,
# corner and 20 ns target of synth/fft256.clk20ns.synth.json under
# klayout-tools==0.9.0, and probed by timing/probe-paths.sh at the three
# signoff corners. Nothing is kept.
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

mkdir -p .klt
params=$(mktemp "$PWD/.klt/fft256.4mult.params.XXXXXX")
trap 'rm -f "$params"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

"$script" --params >"$params"
timing/exercise-params.sh "$params" "complex_mult=4mult, 20 ns target"

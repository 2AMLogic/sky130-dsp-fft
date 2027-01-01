# rtl

Generated FFT RTL plus the project's own Apache-2.0 generator.

- `gen/`: stdlib-only Python generator for a streaming radix-2² single-path
  delay feedback FFT (architecture: `spec/decisions/0004-fft-architecture-survey.md`).
- `params/fft256.params`: the committed parameter file.
- `params/fft256.pipeline2.params`: the same schedule at `pipeline=2`, the
  opt-in setting of issue #286 (below); nothing committed is generated from it.
- `params/fft256.pipeline3.params`: the same schedule with a split accumulator
  in each twiddle multiplier (issue #288).
- `params/fft256.pipeline4.params`: `pipeline=3` plus registered
  butterfly-stage controls (issue #321).
- `generated/`: committed generator output. **Never hand-edit it**; change a
  parameter, the generator, or a wrapper, then regenerate.
- `regen.sh`: `rtl/regen.sh [PARAMS]` rebuilds `generated/` (default
  `params/fft256.params`).
- `wrapper/fft256_stream.sv`: hand-written valid/ready streaming wrapper (not generated).

## Usage

```sh
rtl/regen.sh                                   # regenerate rtl/generated
python3 -m rtl.gen rtl/params/fft256.params /tmp/out   # any params file, from the repo root
python3 -m unittest rtl.gen.tests.test_gen     # tests (Icarus/Yosys steps skip if absent)
```

Output is deterministic: equal parameter files give byte-identical files. Every
emitted file starts with `// SPDX-License-Identifier: Apache-2.0`, then a line
with the sha256 of the parameter file. A test fails if `generated/` differs
from a fresh regeneration.

## Parameter file

`key=value` lines, `#` comments, lists comma-separated. Every key is required;
unknown, duplicate or invalid keys exit non-zero with a message naming the key.
This schema is the contract with the model (#31); keep key names stable.

| Key | Values | Meaning |
|---|---|---|
| `size` | power of 4, 4..1024 | FFT points (8 and 32 are rejected: no radix-2 tail stage) |
| `architecture` | `r22sdf` | only choice |
| `direction` | `forward` | inverse is not implemented |
| `input_width`, `output_width` | 4..32 | bits per I and Q; output ≤ last stage width |
| `stage_widths` | list, 2·log4(size) entries, each ≤ 32 | data width after each radix-2 stage (and its twiddle multiplier); non-decreasing from `input_width`; the bit-accurate model in `sim/` holds no wider stage |
| `twiddle_width` | 6..24 | signed twiddle bits, 2 integer bits |
| `complex_mult` | `3mult`, `4mult` | multiplier form |
| `rounding` | `convergent`, `truncate` | final reduction (multiplier reductions are always convergent; `truncate` is floor) |
| `output_order` | `natural`, `bitrev` | `natural` adds a ping-pong reorder buffer (2·size words) |
| `pipeline` | 0, 1, 2, 3, 4 | 0 omits butterfly and multiplier output registers. At 1, 2 and 3 each butterfly takes one register clock and each twiddle multiplier takes 1, 3 and 4 enabled clocks, respectively. Setting 3 splits each product accumulation across two clocks. Setting 4 is setting 3 with each butterfly's `phase` and `half` controls registered, at the same latency. |
| `stall` | 0, 1 | `en` port gating every register. With the port, the stage and multiplier registers take `en` through the enable distribution below |

`stage_widths` and `twiddle_width` in `params/fft256.params` are **placeholders**
until the model study (#31) selects them. The generator makes no accuracy,
overflow, area, latency or timing claim; there is no saturation, so an
undersized `stage_widths` wraps.

## Top-level interface

`fft<size>(clk, rst, [en], in_re, in_im, out_re, out_im, out_valid)`. Synchronous
active-high `rst`; frame 0 starts at the first enabled clock after reset
(one sample per clock, no frame markers or ready; `wrapper/fft256_stream.sv` adds them).
`out_valid` goes high with the first output sample and stays high. The final
reduction drops `stage_widths[-1] - output_width` LSBs, so output is scaled by
2^-(that). Tests check structure, determinism and a loose double-precision DFT
agreement in Icarus; bit-exact checking needs the model (#31).

## Latency and multiplier stages

`out_valid` follows the first input by the sum of the enabled clocks a sample
passes: for the 256-point core, 255 delay-line clocks, 8 stage registers, the
3 twiddle multipliers, and in natural order the 256-clock reorder buffer and
the output register. The first valid output for each registered setting is
counted in accepted inputs from reset.

| Setting | Enabled clocks per multiplier | Natural order | Bit-reversed order |
|---|---:|---:|---:|
| `pipeline=1` (spec Latency row) | 1 | 523 | 267 |
| `pipeline=2` | 3 | 529 | 273 |
| `pipeline=3` | 4 | 532 | 276 |
| `pipeline=4` | 4 | 532 | 276 |

The generator carries each setting through the
stage timing constants of the top (`idx*`, `midx*`, `cw` and the `out_valid`
count), so every sample, its twiddle and its phase controls stay aligned
under `en`.

`pipeline=2` registers the twiddle ROM to complex multiplier path (issue
#286), the deepest combinational path at `pipeline=1`: each `fft_cmul`
registers its operands (the twiddle and the sample it multiplies, together),
then its products, then its rounded result as before. The arithmetic, the
product widths and the single combined rounding of a multiplier that absorbs
a stage drop are the `pipeline=1` core's, so the model is unchanged and the
bit-exact checks pass as they are. `params/fft256.pipeline2.params` carries
the setting on the schedule of record; its pre-route datapath timing is in
`timing/README.md`. It is opt-in: `rtl/generated` and the committed netlists
stay at `pipeline=1`, whose emission is byte for byte what it was before the
setting existed.

`pipeline=3` computes the three-product schedule's operand sums and difference
at the input register so the next clock can be spent on multiplication.
After the product register, the upper and lower halves of each real and
imaginary sum or difference are calculated in parallel. The lower register
keeps one extra bit. The last stage applies that carry or borrow to the upper
half, joins the two halves, then rounds once, including any stage-width drop.
Both multiplier schedules accept one sample per enabled clock.

`pipeline=4` removes the counter decode from the butterfly clock (issue #321).
At 0 to 3 each stage forms `idx<i> = cnt - arrival` and uses its bits as
`phase` and `half` in the same clock. At 4 the generator decodes `cnt` one
count early (`idx<i>_next`) and holds the two bits in registers (`ph<i>`,
`hf<i>`) that share the counter's enable and reset. Each reset value is the
decode of count 0, so a register equals the decode it replaces on every clock,
and no sample moves: latency is that of `pipeline=3`. The stage, multiplier,
reorder and rounding modules are those of `pipeline=3`; only the top differs.
A stage-input register for the multiplier 5 to stage 6 path was measured and
not adopted (`timing/README.md`). `gen-unit` checks the emission of every
setting, file by file, against recorded hashes; the section below says which
files issue #374 changed.

`make -C verification gen-exact` covers both output orders, both multiplier
schedules and directed near-limit and rounding-tie inputs.
`make -C verification fft-bench` checks the four natural-order latencies
above and frame markers through back-pressure and reset.

## Enable distribution (issue #374)

With a stall port (`stall=1`) one `en` net used to drive the enable pin of
every stage and multiplier flop: 9,612 pins in the 256-point core, on the
worst setup path at every signoff corner. The generator now emits
`fft_enreg.v` and places those registers behind it:

- `fft_eninv` is one inverter in a module of its own, marked
  `keep_hierarchy`.
- `fft_enreg` is an enabled register. It takes the enable inverted, and each
  group of at most 32 of its flops inverts it again for itself.
- `fft_sdf_stage` inverts `en` once for every 32 register groups of its
  delay lines and output registers. `fft_cmul` inverts it once; its registers
  are at most 22 groups.

`en` reaches each of these flops through two inverters. `GROUP` in
`gen/emit.py` limits each branch inverter to 32 group inverters and each
group inverter to 32 flops. The load on the root `en` depends on the
configuration. The default 256-point core has 18 branch inverters and 312
group inverters. After mapping, the root drives 18 branch inputs and 8 other
pins, also within the 32-pin bound. With `params/fft1024.params`, the
elaborated core has 47 branch inputs on `en` alone.

The inverters are module instances because Yosys maps each module on its
own. Written as logic inside one module, two inverters in series reduce to
the net they replace. `keep_hierarchy` holds the module boundary if a flow
flattens before it optimizes, and `keep` on each instance stops cell sharing.
A flow that honours neither can still merge the tree, so the bound is checked
on the mapped netlist rather than assumed:

```sh
python3 timing/enable_fanout.py <netlist> --bound 32
```

What does not change: the port list, the top module, `fft_reorder`,
`fft_rnd` and `fft_twrom` (byte for byte), the wrapper, the arithmetic and
the latency. The tree is combinational and restores the enable's polarity,
so every register still loads on exactly the clocks where `en` is high: the
handshake equations below, the behavior under input gaps, output stalls and
mid-frame reset, the frame markers and the first valid output (523 accepted
inputs at `pipeline=1`) are what they were. No spec row changes, so there is
no decision record. `en` still feeds the reorder buffer's write decode and the top's
counter and output register directly, 8 pins after mapping. A core without a
stall port (`stall=0`) has no enable net: it emits no `fft_enreg.v` and its
text is byte for byte what it was. At `pipeline=0` the multiplier has no
register in use and keeps its text. `gen-unit` simulates both register texts
against each other.

Only the default parameter file was mapped for this change
(`timing/README.md` has the counts, the cost and the slack). The opt-in
`pipeline` settings use the same modules and were not mapped again, so their
numbers in `timing/README.md` describe the emission before it.

## Streaming wrapper and netlist

`wrapper/fft256_stream.sv` (`fft256_stream`) drives the core's `en` stall port
from a valid/ready handshake: `in_ready = out_ready | ~core_valid`,
`en = in_valid & in_ready`, `out_valid = core_valid & in_valid`, with
`out_first` / `out_last` marking samples 0 / 255 of each output frame. Input
frames are delimited by sample count from reset; there is no flush, so the last
frame leaves the pipeline only while more input is accepted. The register-bus
wrapper is not here (tied to FIR coefficient load). Checks:
`make -C verification lint-wrapper fft-bench fft-bench-negctl`.

Two gate-level netlists of the current RTL are committed, both from
`klt synthesize` under klayout-tools 0.9.0 (top `fft256_stream`,
`sky130_fd_sc_hd`, liberty corner `tt_025C_1v80`, flops only, no SRAM
macros):

| Request | Clock target | Report | Netlist |
|---|---|---|---|
| `synth/fft256.synth.json` | none | `synth/fft256.en32.synth.report.json` | `netlist/fft256_stream.en32.sky130_fd_sc_hd.v` |
| `synth/fft256.clk20ns.synth.json` | 20 ns | `synth/fft256.en32.clk20ns.synth.report.json` | `netlist/fft256_stream.en32.clk20ns.sky130_fd_sc_hd.v` |

Regenerate a pair, and check it, with (the second pair likewise):

```sh
uvx --from "klayout-tools==0.9.0" klt synthesize synth/fft256.synth.json --format json > synth/fft256.en32.synth.report.json
cp synth/.klt/synthesize/<run_id>/fft256_stream_synth.v netlist/fft256_stream.en32.sky130_fd_sc_hd.v
# freshness: cheap (hashes only) or full re-run (Yosys + PDK)
uvx --from "klayout-tools==0.9.0" klt synthesize synth/fft256.synth.json --check synth/fft256.en32.synth.report.json --netlist netlist/fft256_stream.en32.sky130_fd_sc_hd.v --skip-deck
uvx --from "klayout-tools==0.9.0" klt synthesize synth/fft256.synth.json --check synth/fft256.en32.synth.report.json --rerun --netlist netlist/fft256_stream.en32.sky130_fd_sc_hd.v
```

klt 0.9.0 stops Yosys after 300 s and has no option to raise that; on a
loaded host the run can hit it and has to be repeated. The cheap check
compares `provenance.input.content_hash`, whose value changed after 0.10.0 on
klayout-tools main (klayout-tools#9738), so check the pairs with 0.9.0 to
0.10.0. Item 1 is re-attested locally, not in CI.

**The two earlier pairs describe the RTL before issue #374** and are kept
unchanged: `netlist/fft256_stream.sky130_fd_sc_hd.v` with
`synth/fft256.synth.report.json` (no clock target; written by a development
build, `0.8.1.dev1315`, and reproduced byte for byte by 0.9.0), and
`netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v` with
`synth/fft256.clk20ns.synth.report.json` and its mapping script
`synth/fft256.clk20ns.synth.ys` (issue #165). Their reports record the hashes
of the sources they were mapped from, so `--check` against the current tree
reads them as drifted, by design. The first of them is still the input of the
committed route, and so of the layout, LVS, ERC and gate-level
functional-verification requests; `manifests/README.md` lists what describes
which RTL.

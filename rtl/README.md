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
| `stall` | 0, 1 | `en` port gating every register |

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
not adopted (`timing/README.md`). Settings 0 to 3 emit byte for byte what they
did at `c892f98`, which `gen-unit` checks against recorded hashes.

`make -C verification gen-exact` covers both output orders, both multiplier
schedules and directed near-limit and rounding-tie inputs.
`make -C verification fft-bench` checks the four natural-order latencies
above and frame markers through back-pressure and reset.

## Streaming wrapper and netlist

`wrapper/fft256_stream.sv` (`fft256_stream`) drives the core's `en` stall port
from a valid/ready handshake: `in_ready = out_ready | ~core_valid`,
`en = in_valid & in_ready`, `out_valid = core_valid & in_valid`, with
`out_first` / `out_last` marking samples 0 / 255 of each output frame. Input
frames are delimited by sample count from reset; there is no flush, so the last
frame leaves the pipeline only while more input is accepted. The register-bus
wrapper is not here (tied to FIR coefficient load). Checks:
`make -C verification lint-wrapper fft-bench fft-bench-negctl`.

The committed gate-level netlist `netlist/fft256_stream.sky130_fd_sc_hd.v` is
the output of `klt synthesize` on `synth/fft256.synth.json` (top
`fft256_stream`, `sky130_fd_sc_hd`, liberty corner `tt_025C_1v80`, no clock
target). Regenerate it, and the report that records its hashes, with:

```sh
klt synthesize synth/fft256.synth.json --format json > synth/fft256.synth.report.json
cp synth/.klt/synthesize/<run_id>/fft256_stream_synth.v netlist/fft256_stream.sky130_fd_sc_hd.v
# freshness: cheap (hashes only) or full re-run (Yosys + PDK, about 2 minutes)
klt synthesize synth/fft256.synth.json --check synth/fft256.synth.report.json --netlist netlist/fft256_stream.sky130_fd_sc_hd.v --skip-deck
klt synthesize synth/fft256.synth.json --check synth/fft256.synth.report.json --rerun --netlist netlist/fft256_stream.sky130_fd_sc_hd.v
```

Flops only, no SRAM macros. The netlist freshness check needs a `klt` whose
`synthesize` has `--check` and `--skip-deck` (newer than the 0.8.0 pin used by
`signoff.yml`), so item 1 is re-attested locally, not in CI.

The clock-constrained netlist `netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v`
is the output of `klt synthesize` on `synth/fft256.clk20ns.synth.json`, the
same request with `constraints.clock_period_ns: 20` (issue #165; what the
target did is in `timing/README.md`). It sits beside the unconstrained pair,
which layout, gate-level functional verification and the Storage row's
evidence still cite. Same recipe, written under klayout-tools 0.9.0:

```sh
uvx --from "klayout-tools==0.9.0" klt synthesize synth/fft256.clk20ns.synth.json --format json > synth/fft256.clk20ns.synth.report.json
cp synth/.klt/synthesize/<run_id>/fft256_stream_synth.v netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v
uvx --from "klayout-tools==0.9.0" klt synthesize synth/fft256.clk20ns.synth.json --check synth/fft256.clk20ns.synth.report.json --netlist netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v --skip-deck
```

The unconstrained netlist above was written by a development build
(`0.8.1.dev1315`); 0.9.0 reproduces it byte for byte. The cheap check compares
`provenance.input.content_hash`, whose value changed after 0.10.0 on
klayout-tools main (klayout-tools#9738), so check both pairs with 0.9.0 to
0.10.0.

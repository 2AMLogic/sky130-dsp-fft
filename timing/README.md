# timing — pre-route STA evidence (issues #158 and #165)

`klt sta` (verilog mode) reports over committed gate-level netlists, both on
the ruled growth schedule (`stage_widths=17..24`, `twiddle_width=16`; decision
0006 confirmed the placeholder widths, so the RTL did not change):

- **Baseline** (issue #158): `netlist/fft256_stream.sky130_fd_sc_hd.v`,
  mapped with no clock target. `timing/fft256.sta.report.json` covers the
  three signoff corners and `timing/fft256.sta.all-corners.report.json` all 16
  shipped corners. A first reading and a tool probe.
- **Successor** (issue #165): `netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v`,
  the same RTL mapped under a 20 ns clock target.
  `timing/fft256.clk20ns.sta.report.json` is one 16-corner request; the three
  signoff rows are read from it.

**Both netlists, and every section from here to "Pre-placement repair retry",
describe the RTL before issue #374.** That issue changed the generated core
(the stall enable is distributed through a bounded inverter tree) and is
measured in the [last section](#enable-distribution-in-the-generated-core-issue-374),
on successor netlists. The earlier sections are kept as recorded; no
`klt sta` report exists for the successors.

Neither record is timing closure: the 50 MHz target is missed at every
signoff corner on both netlists. Freshness of the reports is by re-run until
`klt sta` grows `--check`/`--rerun` (klayout-tools#5841).

## Reproduce

Each script cds to the repository root (`klt sta` resolves its scratch dir
under the cwd, klayout-tools#5753):

```
./timing/run-sta.sh                 # baseline: both reports
./timing/run-sta-clk20ns.sh         # successor: its one report (about 4 minutes)
python3 timing/compare-sta.py       # before/after tables from the two all-corner reports
timing/probe-paths.sh               # worst setup path per register-input class; max-capacitance violators
python3 timing/enable_fanout.py     # direct sink pins per enable driver of a mapped netlist (issue #374)
timing/exercise-4mult.sh            # the complex_mult=4mult experiment: generate, synthesize, probe
timing/exercise-params.sh rtl/params/fft256.pipeline2.params   # the pipeline=2 experiment (issue #286)
PROBE_BLOCKS=1 timing/exercise-params.sh rtl/params/fft256.pipeline3.params
```

`PROBE_BLOCKS=1 timing/probe-paths.sh` reports the worst path into each
butterfly and multiplier, then follows each multiplier's twiddle input
through its register stages. `PROBE_DETAIL=1` prints the worst path
of each endpoint class in full. The probe passes its settings to OpenSTA through
`OPENROAD_*` variables, the only ones the docker `openroad` wrapper
klayout-tools installs forwards, so it runs unchanged behind that wrapper.

`compare-sta.py` checks both requests and reports before printing the tables.
Both requests must specify only a 20 ns clock on `clk`. Every corner must
report `constrained` timing with 36 unconstrained I/O endpoints and no
unclocked registers. The checker verifies the netlist hashes and synthesis
targets and matches each reported Liberty name and SHA-256 to the actual
file in the pinned PDK under `$PDK_ROOT` (default `~/.ciel`). The tables under
"Successor results" are its output. Run the regression tests, including the
I/O delay and mismatched-deck negative controls, with
`python3 -m unittest discover -s timing` (no PDK needed for the tests).

Tool versions used for the committed reports (also recorded in the scripts
and in each report's `provenance`):

- klayout-tools **0.9.2** (published release, via `uvx --from
  "klayout-tools==0.9.2"`). Verilog-mode `klt sta` with `pdk.corners` needs
  it — newer than the `klayout-tools==0.8.0` that `signoff.yml` pins for
  `klt signoff`; used for these reports only. The item 1/9/10 attestation
  recipes and their pins are unchanged.
- OpenROAD/OpenSTA **26Q3-1510-g6cb3f2b704** (resolved from `$PATH`).
- PDK: sky130A, open_pdks **f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7** — the
  revision `verification/toolchain.json` pins.
- The successor netlist's synthesis ran under klayout-tools **0.9.0**, the
  item 1 attestation pin (`rtl/README.md`).

## Assumptions the requests carry

- `hdl_toplevel: fft256_stream` (the hand-written streaming wrapper, not the
  generated core top).
- Ideal clock, 20.0 ns (50 MHz target) on the wrapper port `clk`; no clock
  uncertainty (`clock_mode: ideal`, `clock_uncertainty.applied: false`).
- **No input/output delays set** — the 36 wrapper I/O endpoints are
  unconstrained (`constraint_completeness` in each report); every internal
  register is clocked (`unclocked_registers.count: 0`).
- No request sets a wire-load override. The reports record the omitted
  settings as `wire_load_model: null` and `wire_load_mode: null`. The Liberty
  files for all 16 corners declare `Small` in `top` mode as their default.
- The pre-route estimate (`geometry_source: netlist_estimate`) includes no
  extracted placement or routing parasitics.
- The successor request differs from the baseline all-corners request only in
  the netlist it points at. The baseline netlist was mapped with
  `constraints.clock_period_ns: null` (`synth/fft256.synth.json`); the
  successor with `20` (`synth/fft256.clk20ns.synth.json`).

## Baseline results (issue #158)

Every corner below has `timing_status: "constrained"`. Setup is negative at
every corner (design finding, tracked in #165; the 50 MHz target is not
changed); hold is positive at every corner, but only under an ideal clock
with zero skew and no uncertainty, so it says nothing about post-CTS hold.

The negative setup slack is dominated by the unbuffered global enable net
`en` (one `and2_1` driving ~9.6k `edfxtp_1` DE pins, ~31 pF against a
0.0989 pF `max_capacitance`), not by logic depth or the growth schedule. The
slack and fmax values are NLDM extrapolations past the library's
characterized range and no max-cap / max-transition check ran, so treat them
as order-of-magnitude. The verdict is against a pre-route netlist; no
post-route Fmax is claimed.

Signoff corners (`timing/fft256.sta.report.json`):

| corner | worst setup slack | worst hold slack | fmax | setup violations |
|---|---|---|---|---|
| `ss_100C_1v60` (binding) | −427.975 ns | +0.84148 ns | 2.2323 MHz | 42543 |
| `tt_025C_1v80` | −240.615 ns | +0.40030 ns | 3.8371 MHz | 26039 |
| `ff_n40C_1v95` | −153.377 ns | +0.24158 ns | 5.7678 MHz | 26039 |

Worst setup path at the binding corner: `u_core/_311_/Q` →
`u_core/u_ro/_19572_/DE`. Hold violations: 0 at every corner.

All 16 shipped corners, reported not binding
(`timing/fft256.sta.all-corners.report.json`):

| corner | worst setup slack | worst hold slack | fmax |
|---|---|---|---|
| `tt_025C_1v80` | −240.615 ns | +0.40030 ns | 3.8371 MHz |
| `tt_100C_1v80` | −230.003 ns | +0.42305 ns | 4.0000 MHz |
| `ss_100C_1v40` | −605.762 ns | +1.20465 ns | 1.5980 MHz |
| `ss_100C_1v60` | −427.975 ns | +0.84148 ns | 2.2323 MHz |
| `ss_n40C_1v28` | −1880.740 ns | +2.04681 ns | 0.5261 MHz |
| `ss_n40C_1v35` | −1290.890 ns | +1.53684 ns | 0.7628 MHz |
| `ss_n40C_1v40` | −1047.540 ns | +1.29811 ns | 0.9367 MHz |
| `ss_n40C_1v44` | −923.332 ns | +1.15438 ns | 1.0601 MHz |
| `ss_n40C_1v60` | −584.315 ns | +0.78800 ns | 1.6548 MHz |
| `ss_n40C_1v76` | −454.454 ns | +0.60485 ns | 2.1077 MHz |
| `ff_100C_1v65` | −196.963 ns | +0.34361 ns | 4.6091 MHz |
| `ff_100C_1v95` | −148.162 ns | +0.27515 ns | 5.9466 MHz |
| `ff_n40C_1v56` | −284.446 ns | +0.35706 ns | 3.2847 MHz |
| `ff_n40C_1v65` | −237.863 ns | +0.31953 ns | 3.8780 MHz |
| `ff_n40C_1v76` | −197.516 ns | +0.28316 ns | 4.5974 MHz |
| `ff_n40C_1v95` | −153.377 ns | +0.24158 ns | 5.7678 MHz |

The spec Clock row's verification-method cell says "Yosys + OpenROAD STA";
`klt sta` drives OpenSTA (via OpenROAD), so these reports are that method
applied pre-route.

## Clock-constrained synthesis (issue #165)

`synth/fft256.clk20ns.synth.json` is the baseline synthesis request with
`constraints.clock_period_ns: 20`. Its report is
`synth/fft256.clk20ns.synth.report.json`, its netlist
`netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v`, and
`synth/fft256.clk20ns.synth.ys` is the mapping script of the committed run
(the report's `script_path`), kept because the run directory is scratch. The
commands are in `rtl/README.md`; both pairs pass the cheap freshness check
and the full re-run (`--check … --rerun`) under klayout-tools 0.9.0.

| | baseline | clk20ns |
|---|---|---|
| `constraints.clock_period_ns` | `null` | `20` |
| instances | 60715 | 60715 |
| area | 1078566.9312 µm² | 1074427.9616 µm² (−4138.9696, −0.384 %) |
| sequential area | 781969.9712 µm² | 781969.9712 µm² |
| cell types | 151 | 79 |
| flops (`edfxtp_1` + `dfxtp_1`) | 26028 + 19 | 26028 + 19 |
| ABC `stime` critical path (`timing.critical_path_ps`) | 12984.18 ps | 14894.51 ps |
| netlist sha256 | `5a441dc7fa126fbde406230b6f2e489f38d1a288bf9db2a2c649d577dac32185` | `e667b574910429cf82c2449d684e8aa78a6761c8da44af1e6f428e3029ccc304` |

**How the tool applied the target.** `klt synthesize` turns
`clock_period_ns` into a picosecond ABC delay target. The mapping script's
ABC line is

```
tee -q -o <run dir>/fft256_stream_abc.log abc -liberty $PDK_ROOT/…/sky130_fd_sc_hd__tt_025C_1v80.lib -constr <run dir>/fft256_stream_abc.constr -D 20000 -dont_use sky130_fd_sc_hd__lpflow_* -dont_use sky130_fd_sc_hd__probe*
```

and the report records `clock_targets: {delay_target_ps: 20000,
delay_target_basis: "clock_period_ns", per_clock_enforced: false}` and
`timing.delay_target_ps: 20000`. In the ABC log each of the 19 modules runs
`retime -o -D 20000`, `&nf -D 20000`, `buffer`, `upsize -D 20000`,
`dnsize -D 20000`, and `upsize` finds the target already met:

```
ABC: Setting driving cell to be "sky130_fd_sc_hd__buf_1".
ABC: Setting output load to be 5.000000.
…
ABC: Current delay (7213.61 ps) does not exceed the target delay (20000.00 ps). Upsizing is not performed.
ABC: WireLoad = "none"  Gates =    517 (  9.7 %)   Cap =  6.0 ff (  4.6 %)   Area =     3086.71 ( 85.3 %)   Delay =  6890.39 ps  (  7.0 %)
```

The delay `upsize` sees ranges from 1109.33 to 15604.38 ps across the modules,
all under 20000. ABC's timing carries no wire load and a 5 fF load on every
module output (`abc_constr.load_ff`), so it does not see fanout that crosses a
module boundary. It answers the target by *downsizing*: 1219 of the 5577
cells above drive 1 move to drive 0 or 1 (`buf_2` 434 → 1, `buf_4` 166 → 0,
`maj3_2` 261 → 0, `xnor2_2` 43 → 0), the instance count stays 60715, and
ABC's own critical path gets longer, not shorter.

**Control.** The committed baseline report was written by a development build
(`0.8.1.dev1315`). Re-running the baseline request under 0.9.0 reproduces the
committed baseline netlist byte for byte (`netlist_sha256 5a441dc7…`, 60715
instances, 1078566.9312 µm²), so the difference between the two netlists is
the mapping target, not the tool version.

## Successor results: before and after

`timing/fft256.clk20ns.sta.report.json`, every corner `constrained`, read by
`python3 timing/compare-sta.py` against the baseline all-corners report:

| corner | worst setup slack before | after | delta | worst hold slack before | after | setup violations before | after | hold violations before | after | fmax before | after |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `ss_100C_1v60` | −427.975 ns | −427.967 ns | +0.008 ns | +0.84148 ns | +0.84148 ns | 42543 | 42547 | 0 | 0 | 2.2323 MHz | 2.2323 MHz |
| `tt_025C_1v80` | −240.615 ns | −240.616 ns | −0.001 ns | +0.40030 ns | +0.40030 ns | 26039 | 26039 | 0 | 0 | 3.8371 MHz | 3.8371 MHz |
| `ff_n40C_1v95` | −153.377 ns | −153.379 ns | −0.002 ns | +0.24158 ns | +0.24158 ns | 26039 | 26039 | 0 | 0 | 5.7678 MHz | 5.7677 MHz |

The target is still **missed**: setup slack is negative at all three signoff
corners. The binding setup corner is `ss_100C_1v60` (−427.967 ns), the
binding hold corner `ff_n40C_1v95` (+0.24158 ns; hold violations 0 at every
corner). The worst setup path at the binding corner is the baseline's,
`u_core/_311_/Q` → `u_core/u_ro/_19572_/DE`. Across the 16 corners the
mapping target moved the worst setup slack of a corner by −0.002 to +0.026 ns
and fmax by at most 0.0004 MHz.

All 16 shipped corners, reported not binding:

| corner | worst setup slack before | after | delta | worst hold slack before | after | fmax before | after |
|---|---|---|---|---|---|---|---|
| `ss_100C_1v60` | −427.975 ns | −427.967 ns | +0.008 ns | +0.84148 ns | +0.84148 ns | 2.2323 MHz | 2.2323 MHz |
| `tt_025C_1v80` | −240.615 ns | −240.616 ns | −0.001 ns | +0.40030 ns | +0.40030 ns | 3.8371 MHz | 3.8371 MHz |
| `ff_n40C_1v95` | −153.377 ns | −153.379 ns | −0.002 ns | +0.24158 ns | +0.24158 ns | 5.7678 MHz | 5.7677 MHz |
| `ss_n40C_1v28` | −1880.740 ns | −1880.730 ns | +0.010 ns | +2.04681 ns | +2.04681 ns | 0.5261 MHz | 0.5261 MHz |
| `ss_n40C_1v35` | −1290.890 ns | −1290.880 ns | +0.010 ns | +1.53684 ns | +1.53684 ns | 0.7628 MHz | 0.7628 MHz |
| `ss_n40C_1v40` | −1047.540 ns | −1047.530 ns | +0.010 ns | +1.29811 ns | +1.29811 ns | 0.9367 MHz | 0.9367 MHz |
| `ss_n40C_1v44` | −923.332 ns | −923.323 ns | +0.009 ns | +1.15438 ns | +1.15438 ns | 1.0601 MHz | 1.0601 MHz |
| `ss_100C_1v40` | −605.762 ns | −605.744 ns | +0.018 ns | +1.20465 ns | +1.20465 ns | 1.5980 MHz | 1.5981 MHz |
| `ss_n40C_1v60` | −584.315 ns | −584.307 ns | +0.008 ns | +0.78800 ns | +0.78800 ns | 1.6548 MHz | 1.6548 MHz |
| `ss_n40C_1v76` | −454.454 ns | −454.448 ns | +0.006 ns | +0.60485 ns | +0.60485 ns | 2.1077 MHz | 2.1077 MHz |
| `ff_n40C_1v56` | −284.446 ns | −284.442 ns | +0.004 ns | +0.35706 ns | +0.35706 ns | 3.2847 MHz | 3.2847 MHz |
| `ff_n40C_1v65` | −237.863 ns | −237.861 ns | +0.002 ns | +0.31953 ns | +0.31953 ns | 3.8780 MHz | 3.8781 MHz |
| `tt_100C_1v80` | −230.003 ns | −229.977 ns | +0.026 ns | +0.42305 ns | +0.42305 ns | 4.0000 MHz | 4.0004 MHz |
| `ff_n40C_1v76` | −197.516 ns | −197.514 ns | +0.002 ns | +0.28316 ns | +0.28316 ns | 4.5974 MHz | 4.5974 MHz |
| `ff_100C_1v65` | −196.963 ns | −196.945 ns | +0.018 ns | +0.34361 ns | +0.34361 ns | 4.6091 MHz | 4.6094 MHz |
| `ff_100C_1v95` | −148.162 ns | −148.155 ns | +0.007 ns | +0.27515 ns | +0.27515 ns | 5.9466 MHz | 5.9469 MHz |

The worst corner overall is `ss_n40C_1v28` (−1880.730 ns), not a signoff
corner. As for the baseline, the slack and fmax values are NLDM
extrapolations far outside the library's characterized range: they establish
the sign and the order of magnitude of the miss, not its fifth figure.

## What limits the netlist

`klt sta` reports one worst path per corner, and on this design that is
always the global enable net, which hides every other limiting path.
`timing/probe-paths.sh` loads the netlist the way the `klt sta` Tcl does and
asks OpenSTA for the worst setup path of each register-input class
(`PROBE_DETAIL=1` prints each path in full). Worst setup slack in ns at
`ss_100C_1v60` / `tt_025C_1v80` / `ff_n40C_1v95`:

| class (register inputs) | endpoints | baseline | clk20ns |
|---|---|---|---|
| `enable`: `DE` pins of the enabled flops | 26028 | −427.975 / −240.615 / −153.377 | −427.967 / −240.616 / −153.379 |
| `reorder_data`: `D` pins of the reorder-buffer flops | 16384 | −13.139 / +1.032 / +8.462 | −13.810 / +0.662 / +8.207 |
| `datapath`: `D` pins of the multiplier and stage registers | 9612 | −13.292 / +3.445 / +10.240 | −17.532 / +1.853 / +9.510 |

Three different limiters:

1. **The global enable net.** `en = in_valid & in_ready` leaves the wrapper
   as one `and2_1` (`_37_`) whose output OpenSTA sees at fanout 9620 and
   32.17 pF at `ss_100C_1v60` (32.78 pF at tt, 35.00 pF at ff), against the
   cell's 0.10 pF `max_capacitance`. The driver alone is 337.3 ns of the
   445.7 ns arrival. The whole path is five cells long; its length is the
   load, not logic depth.
2. **The reorder buffer's write-data broadcast.** Each of the 32 rounded
   output bits drives the `D` pin of 512 flops: `u_core/u_fre/_30_/Y`, an
   `xnor2_1` with fanout 512 and 0.95 pF against a 0.04 pF limit, is 23.5 ns
   of a 27.1 ns arrival. It passes at tt and ff and fails at ss.
3. **The datapath.** `cnt` → twiddle address → twiddle ROM → complex
   multiplier → rounder → register: 66 cells from `u_core/_329_/Q` to
   `u_core/u_m3/_12446_/D`, 36.95 ns arrival against 19.42 ns required. The
   ROM (5.13 ns) and the multiplier (26.58 ns) share one clock because
   `pipeline=1` is the committed netlist's pipelining (`pipeline=2` is
   measured at the end of this file).

The 20 ns mapping target left the enable class within 0.01 ns and made the
other two slower at every signoff corner (by 0.25 to 4.24 ns): ABC's model
does not see the reorder broadcast's load (it sits behind a module boundary)
and judged the downsized datapath fast enough.

The probe also runs the max-capacitance check that `klt sta` leaves out in
verilog mode (`electrical_checks` is `null` in these reports): 547 driver pins
violate at `ss_100C_1v60` on the clk20ns netlist (546 at tt, 34 at ff; 550 at
ss on the baseline), the two worst being `_37_/X` (32.17 pF against 0.10 pF)
and the reorder write-data drivers (0.95 pF against 0.04 pF).

## Disposition of the miss

A measured miss with this disposition completes the #165 iteration. The
first two limiters are not reachable through a generator parameter or a
wrapper change; the third is, partially:

- **Enable net and reorder broadcast** (the enable net's part of this
  disposition is superseded by issue #374, in the last section: the generator
  can replicate a net inside the core, and now does) are netlist buffering
  problems, not RTL structure. `stall=0` deletes the enable port (and back-pressure)
  rather than splitting its load, `pipeline` does not touch either net, and
  a wrapper cannot replicate a net inside the generated core. The buffering
  exists downstream in the flow: on the baseline netlist, placement with
  `repair_design` and `repair_timing` brought tt to +2.07 ns
  (`layout/README.md`). Pre-route, `klt synthesize` has no such step; the
  gap is filed as klayout-tools#9737.
- **The datapath** needed a register on the ROM → multiplier path, which the
  generator could not express (`pipeline` stopped at 1). Filed as #286, with
  the path and the measurements above; delivered as the `pipeline=2` setting
  and measured in the next section.

The one bounded change inside the existing parameters is the multiplier
mapping, so it was exercised: `complex_mult=4mult` drops the three adders
that `3mult` puts in front of its multipliers.

| | `3mult`, 20 ns target (committed successor) | `4mult`, 20 ns target (experiment) |
|---|---|---|
| instances | 60715 | 65497 (+4782, +7.9 %) |
| area | 1074427.9616 µm² | 1100802.0064 µm² (+2.45 %) |
| sequential area | 781969.9712 µm² | 781969.9712 µm² |
| `datapath` slack at ss / tt / ff | −17.532 / +1.853 / +9.510 ns | −9.438 / +5.467 / +11.284 ns |
| `enable` and `reorder_data` slack | −427.967 / −13.810 ns at ss | unchanged |

Functional result of the same parameter file: 512 samples (two 256-point
frames) bit-exact against the model, zero tolerance
(`GEN_EXACT_PARAMS=… make -C verification gen-exact`). `complex_mult` adds no
register, so latency (523 clocks) and throughput (1 sample per clock) are
unchanged by construction.

`4mult` recovers 8.094 ns of the datapath at the binding corner and still
misses it by 9.438 ns; the overall worst slack does not move. It is recorded
as a measurement, not adopted: production RTL, `rtl/params/fft256.params` and
the baseline pair are unchanged by #165. Reproduce the experiment with
`timing/exercise-4mult.sh` (timing leg) and the functional leg above.

## The registered multiplier path (issue #286)

`pipeline=2` (`rtl/README.md`) makes every `fft_cmul` a three-stage enabled
pipeline: its operands (the twiddle and the sample it multiplies, registered
together), its products, then the rounded result in the output register
`pipeline=1` already had. Stage 1 ends the counter → twiddle address logic →
ROM path at a register. The arithmetic, the product widths and the rounding
are unchanged, and so is the model: `make -C verification gen-exact` matches
it on 512 samples at six `pipeline=2` configurations (both output orders,
sizes 16 to 256, `4mult`, and half bit/stage, whose multipliers absorb a
stage drop) and on the directed reduction stress; the streaming bench passes
its seven tests on fresh `pipeline=2` RTL with the first output at 529
accepted inputs (two clocks per multiplier more than 523). The `pipeline=1`
emission is byte for byte what it was.

Measured like the `4mult` experiment: `timing/exercise-params.sh
rtl/params/fft256.pipeline2.params` derives its request from
`synth/fft256.clk20ns.synth.json` (sources order, `tt_025C_1v80`, 20 ns
target, klayout-tools 0.9.0) and probes the netlist at the three signoff
corners. Nothing is kept; the run is deterministic (netlist sha256
`f1599622…`).

| | `pipeline=1`, 20 ns target (committed successor) | `pipeline=2`, 20 ns target (experiment) |
|---|---|---|
| instances | 60715 | 61022 (+307, +0.51 %) |
| flops (`edfxtp_1` + `dfxtp_1`) | 26047 | 26593 (+546) |
| area | 1074427.9616 µm² | 1086582.1184 µm² (+1.13 %) |
| sequential area | 781969.9712 µm² | 798365.6960 µm² |
| `datapath` slack at ss / tt / ff | −17.532 / +1.853 / +9.510 ns | −9.826 / +6.249 / +12.647 ns |
| `enable` slack at ss / tt / ff | −427.967 / −240.616 / −153.379 ns | −460.995 / −257.519 / −164.539 ns |
| `reorder_data` slack at ss / tt / ff | −13.810 / +0.662 / +8.207 ns | unchanged |

The enable class carries the 546 new enable-gated flops; nothing buffers
that net here (klayout-tools#9737).

`PROBE_BLOCKS=1` on the probe (the committed netlist, then the experiment)
splits the `datapath` class by instance. Worst setup slack per multiplier,
in ns at `ss_100C_1v60`:

| multiplier | `pipeline=1`: its one register stage, fed from the counter through the ROM | `pipeline=2`, stage 1: counter → ROM → operand register | stage 2: operand → product | stage 3: product → accumulator, round, output register |
|---|---|---|---|---|
| `u_m1` (W = 18, products 36 bits) | −13.405 | +9.224 | −0.155 | −7.988 |
| `u_m3` (W = 20, products 38 bits) | −17.532 | +10.214 | −0.625 | −8.550 |
| `u_m5` (W = 22, products 40 bits) | −11.374 | +12.760 | −1.342 | −9.826 |

At `tt_025C_1v80` and `ff_n40C_1v95` every multiplier stage is positive: the
worst of the three multipliers is +14.589 / +16.697 ns in stage 1, +9.617 /
+13.813 ns in stage 2 and +6.249 / +12.647 ns in stage 3. The stages, which
the setting does not touch, move only with the remapping: at `ss_100C_1v60`
the worst path into a stage is −1.860 ns (stage 5, from the counter behind
its phase decode; −1.653 before) and −0.085 ns (multiplier 5's output into
stage 6, unchanged); the other six are positive at every signoff corner.

**What remains.** The path #286 was filed for is gone: nothing from the
counter through a twiddle ROM reaches arithmetic before a register (stage 1:
+9.224 ns or better at the binding corner). The class still misses there by
9.826 ns, on stage 3: the worst path starts at a product register of `u_m5`,
crosses 29 `maj3_1` cells (24.1 ns of its 29.271 ns arrival) and ends in the
rounder's output register -- the accumulator `k1 − k3` / `k1 + k2` on 40-bit
products, then the round, in one clock. Stage 2, the multiplies, is −0.155
to −1.342 ns. Both are carry-propagate adds too long for one clock at that
corner, and mapping there does not rescue them: with
`KLT_SYNTH_CORNER=ss_100C_1v60` the same experiment (netlist sha256
`05c61862…`; ABC's own critical path 23345 ps against its 20000 ps target)
reaches `datapath` −3.633 / +7.758 / +13.068 ns.

So `pipeline=2` is recorded as a measurement and left opt-in, like `4mult`:
production RTL, `rtl/params/fft256.params`, the committed pairs and the
overall worst slack (the enable net) are unchanged. Registers have taken
this multiplier as far as they go at that corner; what remains is arithmetic
depth, the accumulator's carry-propagate add, which needs the add itself
split over clocks (#288). Functional leg of the same parameter file:
`GEN_EXACT_PARAMS=rtl/params/fft256.pipeline2.params make -C verification
gen-exact`.

## Split multiplier accumulator (issue #288)

The opt-in `pipeline=3` configuration registers the upper and lower halves
of the real subtraction and imaginary addition in each twiddle multiplier.
It also registers the three-product schedule's operand sums and difference
before multiplication. Each multiplier takes four enabled clocks. For the
256-point natural-order stream this moves first output from 529 to 532
accepted inputs.

Both rows below use `timing/exercise-params.sh` with `PROBE_BLOCKS=1`,
`synth/fft256.clk20ns.synth.json`, the 20 ns target, and mapping at
`tt_025C_1v80` with klayout-tools 0.9.0 and Yosys 0.67. The probe used
OpenROAD `26Q3-1510-g6cb3f2b704` and the pinned sky130A PDK. Each slack
is the worst setup slack in the pre-route `datapath` class, in ns.

| Setting | `ss_100C_1v60` | `tt_025C_1v80` | `ff_n40C_1v95` | Flops | Area (µm²) |
|---|---:|---:|---:|---:|---:|
| `pipeline=2` | −9.826 | +6.249 | +12.647 | 26,593 | 1,086,582.1184 |
| `pipeline=3` | −1.366 | +10.082 | +14.618 | 26,944 | 1,095,743.4048 |

The `pipeline=3` netlist SHA-256 is
`bae410e7409de5b3c3ff63503c2c7ac20778fe5a40e07e47eaf9ef14a3928f84`.
Across all data pins and startpoints, the slow-corner multiplier slacks
are +1.401 ns (`u_m1`), +1.930 ns (`u_m3`) and +1.093 ns (`u_m5`).
Three butterfly stages still miss 20 ns at that corner. The table gives the
worst path into each.

| Slow-corner datapath miss | Startpoint → endpoint | Slack (ns) |
|---|---|---:|
| Counter into stage 5 | `u_core/_343_/Q` → `u_core/u_s5/_1403_/D` | −1.366 |
| Counter into stage 7 | `u_core/_343_/Q` → `u_core/u_s7/_1397_/D` | −0.233 |
| Multiplier 5 output into stage 6 | `u_core/u_m5/_13843_/Q` → `u_core/u_s6/_1042_/D` | −0.085 |

The additional 351 flops also load the shared enable. Its slow-corner
slack is −469.282 ns, and reorder write-data slack is −13.810 ns.

## Registered stage controls (issue #321)

The opt-in `pipeline=4` setting is `pipeline=3` with each butterfly's `phase`
and `half` held in registers that are loaded from the counter decode one count
early (`rtl/README.md`). First output stays at 532 accepted inputs.

Both columns were run for this comparison with `PROBE_BLOCKS=1
timing/exercise-params.sh` and the tools, corners, request and 20 ns target of
the `pipeline=3` table above; the `pipeline=3` netlist reproduces its recorded
SHA-256. The `pipeline=4` netlist SHA-256 is
`82024f939a71046a0aa4fb2cfb21b52583abed156418a323fee0190d24b53a2c`. All
slacks are pre-route, pin capacitance only, ideal clock, worst setup in ns at
`ss_100C_1v60` / `tt_025C_1v80` / `ff_n40C_1v95`.

| | `pipeline=3` | `pipeline=4` |
|---|---|---|
| `datapath` | −1.366 / +10.082 / +14.618 | −0.085 / +10.744 / +14.626 |
| worst into stage 5 | −1.366 / +10.082 / +14.618 | +0.098 / +10.827 / +15.093 |
| worst into stage 6 | −0.085 / +10.744 / +15.069 | −0.085 / +10.744 / +15.069 |
| worst into stage 7 | −0.233 / +10.498 / +14.803 | +0.526 / +11.048 / +15.155 |
| `enable` | −469.282 / −264.682 / −169.511 | −469.471 / −264.792 / −169.581 |
| `reorder_data` | −13.810 / +0.662 / +8.207 | −13.810 / +0.662 / +8.207 |
| flops | 26,944 | 26,955 (+11) |
| area (µm²) | 1,095,743.4048 | 1,096,072.4704 (+0.03 %) |
| instances | 62,081 | 62,114 |
| first output (accepted inputs) | 532 | 532 |

**One datapath path still misses at `ss_100C_1v60`: multiplier 5's output
into stage 6, by 0.085 ns** (`u_core/u_m5/_13843_/Q` →
`u_core/u_s6/_1042_/D`). The two counter paths, into stages 5 and 7, now
meet 20 ns. Every datapath path meets it at `tt_025C_1v80` and
`ff_n40C_1v95`. The `enable` and `reorder_data` misses are unaffected by this
setting, so the design still does not meet 50 MHz at the slow corner.

The stage 6 path already starts at a register, the multiplier's output
register. It runs down the 23-bit ripple subtraction of the butterfly (the
`maj3_1` chain is most of its 19.510 ns arrival) into the stage's flop. Two
alternatives to leaving it were measured, on the same tools; neither is
adopted.

| Alternative (on top of `pipeline=4`) | `datapath` at ss / tt / ff | Cost | Netlist SHA-256 |
|---|---|---|---|
| register at the stage 6 input (uncommitted prototype; `gen-exact` matched) | −0.085 / +10.744 / +14.626 | 26,998 flops (+43), 1,097,387.4816 µm², one clock of latency | `e66b00ba299883ea181c1394f5594d6090a695a3446f07d489f396e94419d4cf` |
| map at the slow corner (`KLT_SYNTH_CORNER=ss_100C_1v60`, no RTL change) | −0.086 / +10.743 / +14.626 | 26,955 flops, 1,096,094.9920 µm² | `acb1fcf379fdf11d7fe850955f6d65d2c101a80e91453504ca6b2b109132f677` |

The input register only moves the startpoint: the same adder still sits
between two flops, and the slack does not change. Closing the path needs that
addition shortened or split, which this setting does not attempt.

## Pre-placement repair trial (issue #320)

**Result: no `equivalent` verdict, so the repaired netlist supports no slack
claim and nothing is adopted.** `klt synthesize` with
`"preplacement_repair": {"enabled": true}` failed with the equivalence proof
`inconclusive` under a 3600 s limit, and published no repaired netlist. The
committed netlists, reports and requests are unchanged.

All numbers in this section are **pre-route, with pin capacitance only**: no
wire load, no placement, no routing parasitics, ideal clock.

### Setup

Both mappings used the committed RTL, `synth/fft256.clk20ns.synth.json`
(constraints unchanged: `clock_period_ns: 20` only), klayout-tools **0.10.9**
(`uvx`), Yosys **0.67+post**, mapping corner `tt_025C_1v80`, OpenROAD
`26Q3-1510-g6cb3f2b704` and the pinned sky130A PDK. The trial request adds
only the `preplacement_repair` object and rewrites the source paths. Both ran
with `--yosys-timeout-s 3600 --equiv-timeout-s 3600`. Requests and outputs
lived under `.klt/` and are not kept.

| netlist | SHA-256 |
|---|---|
| control (stage off) | `e7dc4f8a9a51772c38635418468c8a73fa24b2c045987e80049d4af15416d952` |
| mapped netlist of the repair run (before repair) | the same `e7dc4f8a…` |
| OpenROAD's flat export of it, before repair (`_preplacement.original.v`) | `88eebc4b37c6d11774755e9889fb0402a545e1564889a37fc193183a1e476840` |
| repaired export, **unproven** (`_preplacement.pending.v`) | `9cadefc112ffe53107281aa288d0116782b2c0b346f40bbfe9810c59945e85fe` |

### Control against the committed klt 0.9.0 netlist

The netlist differs (`e7dc4f8a…` against `e667b574…`; 60462 instances against
60715, 1073478.3008 µm² against 1074427.9616 µm²). Flops are the same
(26028 + 19). The nine class slacks in the clk20ns column of "What limits the
netlist" and the max-capacitance violator counts (547 / 546 / 34) are all
reproduced exactly, so the tool version alone moves none of them.

### Probe readings

`timing/probe-paths.sh <netlist>`, worst setup slack in ns at
`ss_100C_1v60` / `tt_025C_1v80` / `ff_n40C_1v95`. The repaired column is what
the probe reads on the unproven export. It is recorded to size the next step,
**not** as a property of this design.

| class | endpoints (both) | control | repaired export (unproven) |
|---|---|---|---|
| `enable` | 26028 | −427.967 / −240.616 / −153.379 | +7.795 / +13.505 / +15.906 |
| `reorder_data` | 16384 | −13.810 / +0.662 / +8.207 | +13.485 / +16.768 / +18.009 |
| `datapath` | 9612 | −17.532 / +1.853 / +9.510 | −17.532 / +1.853 / +9.510 |

| | control | repaired export (unproven) |
|---|---|---|
| max-capacitance violators, ss / tt / ff | 547 / 546 / 34 | 83 / 0 / 0 |
| instances | 60462 | 61823 (+1361: 1358 `buf_12`, 3 `buf_4`) |
| cell area (Yosys `stat` with the `tt` Liberty) | 1073478.3008 µm² | 1104758.3008 µm² (+31280, +2.91 %) |
| flops (`edfxtp_1` + `dfxtp_1`) | 26028 + 19 | 26028 + 19 |

The enable driver `_37_` is an `and2_1` in the control and an `and2_0` in the
export. The stage repairs at the mapping corner: at `ss_100C_1v60` 83 driver
pins still violate (80 of them under `u_core/u_ro`, largest load 0.09 pF).

The probe on the repair run's mapped netlist, the file a failed or successful
response still treats as the netlist, reproduces the control slacks: the
difference in the readings comes from the repaired file.

### Equivalence

| proof | time limit | verdict |
|---|---|---|
| the stage's own (`klt equiv`, `yosys-sequential`, mapped netlist against export) | 3600 s | `inconclusive`: stage 1 re-ran `equiv_make` 3 times with 58 internal wires dropped as cut points; synthesis exited 1 after 72 min wall clock, mapping included |
| supplementary, outside the stage: the same engine after `flatten -separator /` on the mapped netlist | 3600 s | no verdict: stage 1 ended `process_timeout`; the engine's follow-on register-transition analysis had not returned 89 min after the start, and the run was stopped by hand |

Why the stage's proof cannot succeed here: it flattens the hierarchical mapped
netlist, which names internal objects `u_core._000_`, while OpenROAD's export
names the same object `u_core/_000_`. Signals under `u_core` therefore do not
pair by name. That gap is filed as klayout-tools#11118. The supplementary run
removes that mismatch (`gold` flattened with Yosys `flatten -separator /`,
then `klt equiv` on it and the export) and its stage 1 still did not finish within the limit, so the naming
fix alone may not be enough at this size.

The stage's connectivity and scope checks run before the proof and did not
report a failure, but synthesis publishes no `deltas` or determinism result
when it fails, and structural checks are not an `equivalent` verdict.

## Pre-placement repair retry with klt 0.10.14 (issue #343)

**Result: still no `equivalent` verdict, so there is no slack claim for the
repaired netlist and nothing is adopted.** The naming fix (klayout-tools#11118)
is active, but stage 1 of the proof timed out at 3600 s and the fallback
register-transition proof had not returned when the run was interrupted. The
interruption was the agent session's 2 h cap on a background command, not a klt
limit. No counterexample was reported.

### Setup and commands

As in #320 (same sources, 20 ns clock-only constraints, sky130A
`f6eeac7d…`, mapping at `tt_025C_1v80`, Yosys 0.67+post, OpenROAD
`26Q3-1510-g6cb3f2b704`), with klt **0.10.14** (`06e558f0`) for both runs.
Each request is `synth/fft256.clk20ns.synth.json` with rewritten source paths
plus `"preplacement_repair": {"enabled": false}` (control) or `true` (trial):

```
PDK_ROOT=$HOME/.ciel uvx --from klayout-tools==0.10.14 klt synthesize req.json \
    --pdk sky130A --format json --yosys-timeout-s 3600 --equiv-timeout-s 3600
```

Outputs stayed under `.klt/` and are not kept. The two runs ran concurrently on
a shared 16-CPU host (load average about 11 to 30), so times are not benchmarks.

| netlist | SHA-256 |
|---|---|
| control mapped (exit 0, 5 min 26 s) | `e7dc4f8a9a51772c38635418468c8a73fa24b2c045987e80049d4af15416d952` |
| trial mapped, before repair | `e7dc4f8a9a51772c38635418468c8a73fa24b2c045987e80049d4af15416d952` |
| trial `_preplacement.original.v` | `88eebc4b37c6d11774755e9889fb0402a545e1564889a37fc193183a1e476840` |
| trial `_preplacement.pending.v`, **unproven** | `9cadefc112ffe53107281aa288d0116782b2c0b346f40bbfe9810c59945e85fe` |

All four match #320 (0.10.9). The control also repeats #320's instance count
(60462), area (1073478.3008 µm², `tt` Liberty), nine probe slacks and
max-capacitance counts (547 / 546 / 34). No repaired netlist was published, so
the repaired export was not probed again.

### Equivalence

The stage's request now sets `"flatten_separator": "/"` on both sides.

| step | observed |
|---|---|
| repair and export | done about 6 min after the start |
| stage 1 (`equiv_make`, `equiv_simple`, `equiv_induct`) | process timeout at 3600 s, empty log |
| transition analysis and comparison-circuit build | done in about 7 min: 26047 registers as free inputs, 52130 compared bits |
| transition SAT proof (solver limit 3232 s) | interrupted after about 47 min, no verdict |

From the start of the proof to the interruption was about 1 h 54 min. The
unresolved portion is **all 52130 compared bits** (52094 flip-flop input bits
and 36 output bits): they are posed as one SAT query, so there is no partial
count. A replay of that step alone, on the saved `equiv_seq_transition.ys`,
reached the solver after 36 s with **8436715 variables and 22157142 clauses**.
It had not returned about 11 min after its start, when it was last checked; a
later restart of the agent session stopped it.

To see where stage 1 spends its time, a copy of its script ran under
`timeout 3600 yosys -t -l live.log`. The last completed pass was `clk2fflogic`.
`equiv_simple` had 290505 groups (316910 `$equiv` cells) as input, and at the
limit had attempted 145517 of them (75958 proved, 69558 not). `equiv_induct`
never started.

### Reduced reproducer

This is a separate, reduced case, not the full design. It compares N flip-flops
on one enable with the same circuit behind one `buf_12` per 16 flops. Save as
`gen.py` and run `python3 gen.py 4096`, then
`uvx --from klayout-tools==0.10.14 klt equiv request.json --timeout-s 240 --format json`.

```python
import json, os, sys
n = int(sys.argv[1])
lib = os.path.expanduser("~/.ciel/sky130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib")
for name, buffered in (("gold", False), ("gate", True)):
    v = ["module top(input clk, input a, input b, input d, output q);",
         "  wire en;", "  sky130_fd_sc_hd__and2_1 g(.A(a), .B(b), .X(en));"]
    for i in range(n):
        if buffered and i % 16 == 0:
            v += [f"  wire e{i//16};", f"  sky130_fd_sc_hd__buf_12 buf{i//16}(.A(en), .X(e{i//16}));"]
        de = f"e{i//16}" if buffered else "en"
        v += [f"  wire r{i};", f"  sky130_fd_sc_hd__edfxtp_1 f{i}(.CLK(clk), .D({f'r{i-1}' if i else 'd'}), .DE({de}), .Q(r{i}));"]
    open(f"{name}.v", "w").write("\n".join(v + [f"  assign q = r{n-1};", "endmodule", ""]))
json.dump({"engine": "yosys-sequential",
           **{s: {"sources": [f"{s}.v"], "top": "top", "liberty": lib} for s in ("gold", "gate")}},
          open("request.json", "w"))
```

| N flops | limit per stage | observed |
|---|---|---|
| 256 | 240 s | `equivalent` in stage 1, 4 s |
| 1024 | 240 s | `equivalent` in stage 1, 34 s |
| 2048 | 600 s | `equivalent` in stage 1, 281 s |
| 4096 | 240 s | stage 1 `process_timeout`; transition proof then `equivalent`, 355 s total |

At 4096 a logged replay of stage 1 finished `equiv_simple` at 72 s and was still
in `equiv_induct` at 240 s. So stage 1 grows much faster than the design, while
the transition proof closes this simple case. On the full design it did not
close in the time it had; the reduced case has no datapath logic and does not
show why. The scaling is filed as klayout-tools#11818.

## Enable distribution in the generated core (issue #374)

**Result: on the mapped default design no enable driver has more than 32
sink pins (9,620 before), and the `enable` class meets 20 ns at all three
signoff corners.** The design still misses 50 MHz: `reorder_data` and
`datapath` miss at `ss_100C_1v60` as they did, and neither is this change's
subject.

Every number in this section is **pre-route with an ideal 20 ns clock**: pin
capacitance only, no wire load, no placement or routing parasitics, no I/O
delays. A positive slack here is not a closure claim.

### The change

With a stall port the generator places the stage and multiplier registers
behind `fft_enreg.v`. `en` reaches each of those flops through a branch
inverter and a group inverter, each a kept module instance. Each inverter
drives at most 32 pins. The root also meets that bound in the default
FFT256 mapping (`rtl/README.md`). The wrapper, port list, top module,
reorder buffer and latency are unchanged. The default design uses the
tree because `rtl/params/fft256.params` already specifies `stall=1`.

### Mapping, before and after

Both columns come from the same command, klayout-tools **0.9.0** (`uvx`),
Yosys **0.67+post** (`b8e7da6f`) and the pinned sky130A PDK
(`f6eeac7d…`), mapped at `tt_025C_1v80` under the 20 ns target of
`synth/fft256.clk20ns.synth.json`. klt 0.9.0 has no pre-placement repair
stage, and the request carries no `preplacement_repair` object, so repair is
off. "Before" ran on the tree at `505aad8`, "after" on this change:

```
KEEP_NETLIST=$PWD/.klt/out/<name>.v timing/exercise-params.sh rtl/params/fft256.params
```

The request differs in one line: `sources` gains `fft_enreg.v`. (The script
now lists the generated files it finds, in name order, which is the
request's order.)

| | before (`505aad8`) | after |
|---|---|---|
| netlist SHA-256 | `e667b574910429cf82c2449d684e8aa78a6761c8da44af1e6f428e3029ccc304` | `b24bd38deb170f20e0882629451273489bf77f17489164620563fa4c49a47095` |
| instances | 60715 | 61085 (+370) |
| flops (`edfxtp_1` + `dfxtp_1`) | 26028 + 19 | 26028 + 19 |
| mapped cell area | 1074427.9616 µm² | 1075572.8096 µm² (+1144.8480, +0.107 %) |
| sequential area | 781969.9712 µm² | 781969.9712 µm² |
| cell types | 79 | 76 |
| ABC `stime` critical path | 14894.51 ps | 14894.51 ps |

The "before" run reproduces the committed `clk20ns` netlist byte for byte.
The "after" netlist is committed as
`netlist/fft256_stream.en32.clk20ns.sky130_fd_sc_hd.v`; `klt synthesize` on
the request itself gives the same bytes (`synth/fft256.en32.clk20ns.synth.report.json`).

The 370 added instances are the tree's 330 `inv_1` cells (18 branch and 312
group inverters, 330 × 3.7536 = 1238.6880 µm²) and a net 40 from ABC mapping
the stage and multiplier modules again; that remapped logic is 93.8400 µm²
smaller than it was. No flop is added, removed or changed in type.

The request without a clock target, `synth/fft256.synth.json`, was mapped
the same way for the second committed pair: 61085 instances, 26028 + 19
flops, 1079671.7408 µm² (+1104.8096, +0.102 % on the committed baseline's
1078566.9312), 142 cell types, netlist `964f17739d8e2a134210621a8e928b6f9356f7b8543e78e09538243ef139dcbf`
(`netlist/fft256_stream.en32.sky130_fd_sc_hd.v`). Its "before" is the
committed baseline report; that mapping was not repeated here.

### Direct sink pins per enable driver

```
python3 timing/enable_fanout.py <netlist> --bound 32
```

The script reads the netlist in Yosys against the pinned `tt_025C_1v80`
Liberty. For measurement it clears `keep_hierarchy` on modules and instances
and flattens the design, including whiteboxes, without optimizing. For each
**enable driver** it counts the cell input pins on its net across the whole
hierarchy. A hierarchy port is never a sink.

An enable driver is a cell output or top-level input that the stall inputs
`in_valid` and `out_ready` reach through combinational cells and that reaches
a `DE` pin through combinational cells. This includes the two inputs, the gate
that forms `en`, every inverter behind it and every write-decode gate it feeds.

The checker counts `DE` pins from the library pinout, including tied, open
and omitted connections. `--bound` exits 1 if a driver exceeds the bound, the
stall inputs miss any `DE` pin, or there are no `DE` pins to measure.
`python3 -m unittest discover -s timing` runs the regressions without a PDK.
The flattening tests use Yosys when available.

| | before (`e667b574…`) | after (`b24bd38d…`) |
|---|---|---|
| distinct `DE` pins | 26028 | 26028 |
| `DE` pins the stall inputs reach | 26028 | 26028 |
| enable drivers | 583 | 913 |
| **largest fanout, and its driver** | **9620**, `_37_/X` | **32**, `u_core._264_/Y` |
| sinks of `_37_/X`, the `and2_1` that forms `en` | 9612 `DE`, 6 `nand3_1`, 2 `clkbuf_1` | 18 `inv_1`, 6 `nand3_1`, 2 `clkbuf_1` (26) |
| largest fanout over every driver into a `DE` pin, address registers included | 9620 | 32 |

**The bound is 32 sink pins per enable driver, and the new maximum meets
it.** It is the fanout the design already had everywhere else on these
paths: a reorder-buffer word enable drives the 32 flops of its word, and
`u_core._264_/Y` the 32 output-register flops. 802 of the 913 drivers sit at
exactly 32. The two committed unconstrained netlists count the same way:
9620 on `5a441dc7…`, 32 on `964f1773…`.

The `DE` total does not move because the flops do not: the same 9,612 stage
and multiplier flops are `edfxtp_1` cells whose `DE` pin was on `_37_/X` and
is now on a group inverter. The 16,384 reorder flops and the 32
output-register flops were reached through the write decode and `_264_`
before and are reached the same way now. The 330 new drivers are the
replacement drivers: 18 branch inverters on `_37_/X` (5, 3, 2, 1, 1, 1, 1, 1
for the eight stages and one per multiplier) and 312 group inverters.

The count is taken on the mapped netlist, so a replica that synthesis merged
would not be in it: the 330 inverters are 330 cells. A generator test
(`gen-unit`) makes the same count before mapping, on the elaborated design,
where each inverter must drive at most 32 flops or inverters. Both counts
need Yosys, which the CI runner does not install: there `gen-unit` checks
the emitted text and the Icarus comparison, and skips the elaborated count
with a reason. The mapped count is a local check.

### Setup slack by class, before and after

`timing/probe-paths.sh <netlist>` on the two 20 ns mappings above, OpenROAD
`26Q3-1510-g6cb3f2b704`. Worst setup slack in ns at `ss_100C_1v60` /
`tt_025C_1v80` / `ff_n40C_1v95`:

| class | endpoints before | after | before | after |
|---|---|---|---|---|
| `enable` | 26028 | 26028 | −427.967 / −240.616 / −153.379 | +6.605 / +12.987 / +15.451 |
| `reorder_data` | 16384 | 16384 | −13.810 / +0.662 / +8.207 | −13.810 / +0.662 / +8.207 |
| `datapath` | 9612 | 9612 | −17.532 / +1.853 / +9.510 | −17.963 / +1.602 / +9.445 |
| worst path through `_37_/X` (`PROBE_THROUGH=_37_/X`) | | | −427.967 / −240.616 / −153.379 | +13.459 / +16.591 / +17.792 |
| max-capacitance violators | | | 547 / 546 / 34 | 548 / 545 / 33 |

**No path is missing and none changed class.** The probe's filters did not
need a change: `enable` is every `DE` pin of a register, wherever it sits;
`reorder_data` and `datapath` match instances under `u_core/u_ro`,
`u_core/u_m*` and `u_core/u_s*`, and a flop that moved into an `fft_enreg`
instance (`u_core/u_s0/u_sr_re/…`, `u_core/u_m1/g_oreg.u_o_im/…`) is still
under its stage or multiplier. The three endpoint counts are the control's.
The probe gained one optional report, `PROBE_THROUGH`, because the class's
worst path is no longer the one through the enable gate; on the control it
returns the `enable` row exactly.

What the classes show now:

- **`enable`.** The worst path no longer touches `en`. It runs from the
  sample counter through the reorder buffer's write-address decode
  (`u_core/_329_/Q` → `u_core/u_ro/_29720_/DE`). The worst path through the
  enable gate ends in the same decode (`u_core/_311_/Q` →
  `u_core/u_ro/_19864_/DE`) with 13.459 ns to spare at the slow corner.
  `_37_/X` is off the max-capacitance list at all three corners (it was the
  worst violator at 32.17 pF against 0.10 pF), and no inverter of the tree
  is on it (`PROBE_DETAIL=1` prints the whole list).
- **`reorder_data`** is unchanged to the picosecond. Its write-data broadcast
  is the worst max-capacitance violator now, as it was the second worst.
- **`datapath` is 0.431 ns worse at the slow corner**, and the worst
  endpoint moved from multiplier 3 to multiplier 1. This is a cost of the
  change under these mapping conditions, not a reclassification: the path is
  still counter → twiddle ROM → multiplier → output register.

Worst path into each block, `PROBE_BLOCKS=1`, in ns at `ss_100C_1v60`:

| block | before | after | | block | before | after |
|---|---|---|---|---|---|---|
| `u_s0` | +4.760 | +5.147 | | `u_s6` | −0.085 | −0.027 |
| `u_s1` | +0.708 | +0.945 | | `u_s7` | +0.526 | +1.186 |
| `u_s2` | +3.429 | +3.423 | | `u_m1` | −13.405 | **−17.963** |
| `u_s3` | +1.779 | +1.878 | | `u_m3` | −17.532 | −17.533 |
| `u_s4` | +1.621 | +1.691 | | `u_m5` | −11.374 | −11.269 |
| `u_s5` | −1.653 | −1.412 | | | | |

Ten of the eleven blocks are within 0.7 ns of where they were, most of them
slightly better. Multiplier 1 is 4.558 ns slower (+3.643 → +1.602 ns at tt,
+10.293 → +9.445 ns at ff). Its RTL arithmetic is the same text; its output
register moved into `fft_enreg` instances, so ABC maps the module's logic
again, and ABC's own estimate for that one module rose from 12313.07 to
14184.59 ps, under its 20000 ps target either way (the other two multiplier
modules keep their estimates to the hundredth of a picosecond). ABC meets its
target and stops, as in the #165 record above. The unconstrained pair shows
the same thing: `datapath` −13.292 / +3.445 / +10.240 before and −14.218 /
+3.183 / +10.222 after, multiplier 1 from −9.447 to −14.218 ns at the slow
corner, `enable` from −427.975 / −240.615 / −153.377 to +10.078 / +14.822 /
+16.625.

### What this does not show

- **Not timing closure.** `reorder_data` and `datapath` still miss 20 ns at
  `ss_100C_1v60`, pre-route.
- **No route.** The committed layout was built from the netlist of the RTL
  before this change (`manifests/README.md` lists what describes which RTL).
  Wire load, clock skew and what placement does to a 32-pin net are not in
  these numbers.
- **Only the default parameter file was mapped.** The opt-in `pipeline`
  settings use the same modules and pass the bit-exact benches, but their
  fanout and slack were not measured again; at `pipeline=4` the top's twelve
  registered controls also take `en` directly.
- **The tree depends on its instances being kept.** A flow that flattens and
  ignores `keep_hierarchy` and `keep` can merge it back into one net.
  `enable_fanout.py --bound 32` on the mapped netlist is the check.

# verification

RTL lint, cocotb simulation and an Icarus smoke run of the generated
256-point FFT (`rtl/generated/`) and its streaming wrapper. (The flow-bring-up
placeholder adder and its `sim`/`negctl`/`synth` targets were retired once the
generated design was covered; see `measurements/README.md`.)

## Cold start

Prerequisites (versions pinned in [`toolchain.json`](toolchain.json)):
Icarus Verilog, Verilator, Yosys, Python, `make`, and the sky130 PDK at the
pinned `ciel` revision (`ciel enable --pdk sky130 f6eeac7d...`, installed under
`$PDK_ROOT/ciel/sky130/versions/<revision>/`; default `PDK_ROOT=~/.ciel`).

```sh
python3 -m venv .venv
.venv/bin/pip install -r verification/requirements.txt
cd verification
make all      # check-tools, lint, lint-negctl, lint-wrapper, sqnr-ref, sqnr-ref-negctl, fxp-model, fxp-model-negctl, fft-bench, fft-bench-negctl, gen-exact, gen-exact-negctl, gen-unit, gen-unit-negctl
make fft-bench fft-bench-negctl   # the streaming FFT cocotb bench on its own (~30 s)
make smoke-fft256 smoke-fft256-negctl   # read-only regen check, Icarus vs model, no-macro check on the committed synth report (appends to ../measurements/fft256-smoke.json)
```

| Target | What it does |
|---|---|
| `check-tools` | fails unless installed versions equal the pins in `toolchain.json` |
| `lint` | `verilator --lint-only -Wall --top-module fft256` on `rtl/generated/*.v`; any warning not waived fails. The only waivers are in [`lint_waivers.vlt`](lint_waivers.vlt), scoped to `rtl/generated` and each with a stated reason (`WIDTHEXPAND`, `UNUSEDSIGNAL`: generator width-extension and discarded-bit idioms) |
| `lint-negctl` | lints a copy of the generated tree under `sim_build/`: the clean copy must pass, then a seeded defect (8-bit constant into a 4-bit wire, not waived) must fail with `%Warning-WIDTHTRUNC` (`LINT_NEGCTL_EXPECT`), so a missing file or crash does not count. `rtl/generated` is never modified |
| `sqnr-ref` | `sim/test_reference.py`: seeded SQNR vector sets, double-precision reference FFT and SQNR function (pure Python + numpy; needs no simulator) |
| `fxp-model` | `sim/test_fixedpoint_model.py`: bit-accurate fixed-point FFT model (impulse, DC, tone, convergent ties, overflow reporting, determinism; pure Python + numpy) |
| `fxp-model-negctl` | same tests with a flooring rounder, run through `negctl.sh`; succeeds only if they **fail with** `convergent tie rounding wrong` (`FXP_NEGCTL_EXPECT`) |
| `sqnr-ref-negctl` | same tests with a wrong reference (I/Q swapped), run through `negctl.sh`; succeeds only if they **fail with** `Reference FFT differs from numpy.fft.fft` (`SQNR_NEGCTL_EXPECT`) |
| `lint-wrapper` | `verilator --lint-only -Wall` on `rtl/wrapper/fft256_stream.sv` with the generated core (`rtl/generated/*.v`); the only waivers are the `rtl/generated`-scoped ones in [`lint_waivers.vlt`](lint_waivers.vlt) |
| `fft-bench` | `test_fft256_stream.py` runs seven cocotb tests at each of four pipeline settings on the `fft256_stream` wrapper in Icarus. On the committed `pipeline=1` RTL, the bench loads `sim/fixedpoint_model.py` from `rtl/params/fft256.params` and asserts the first valid output after exactly 523 accepted inputs. On fresh RTL from `rtl/params/fft256.pipeline2.params`, `rtl/params/fft256.pipeline3.params` and `rtl/params/fft256.pipeline4.params`, it loads the corresponding model and asserts 529, 532 and 532 accepted inputs, respectively. Each run compares every output component bit-exactly on all 100 frames of each `sim/vectors.py` set back to back and on `FFT_BENCH_FRAMES` frames per set (default 4) under stalls. It checks random and long-burst `in_valid`/`out_ready` stalls, reset during fill and mid-output frame, the wrapper equations `in_ready = out_ready \| ~core_valid` and `out_valid = core_valid & in_valid` on every cycle, `out_first`/`out_last` positions, one input per output after fill, and zero model overflow on every set. A mismatch reports the count and first differing frame/bin |
| `fft-bench-negctl` | same bench with one captured output bit flipped (`FFT_BENCH_PERTURB`, on the short `both_stalls_random` test only), run through `negctl.sh`; succeeds only if it **fails with** `stream output differs from bit-accurate model` (`FFT_BENCH_NEGCTL_EXPECT`), writes no record |
| `fv-reports` | `klt functional-verification` evidence for the same bench (`fv_rtl.request.json`, `fv_gatelevel.request.json`, `fv_negctl.request.json` → `reports/`): the RTL leg runs all seven tests on the wrapper + generated core; the gate-level leg runs the same tests on the committed netlist `netlist/fft256_stream.sky130_fd_sc_hd.v` with the `sky130_fd_sc_hd` Verilog cell models from the pinned PDK revision (`toolchain.json`), zero-delay (`FUNCTIONAL` define, no SDF block, so `environment.sdf` is `null`); the negative-control leg is the RTL leg with `FFT_BENCH_PERTURB=1000` (via `request.env`), asserted to fail with the mismatch text. Manual, not in CI — see [`reports/README` section](#klt-functional-verification-evidence-issue-159) |
| `gen-exact` | `test_gen_exact.py` compares the generated FFT bit-exactly against `sim/fixedpoint_model.py` at 26 default configurations. Six cover the original smoke cases (sizes 4/16/64/256, natural/bitrev order, pipeline 0/1, issue #90). Two exercise the equal-width growth schedules from `measurements/schedule-sweep.json` ("0002 reference point" and "half bit/stage", issue #162). Six configurations each exercise `pipeline=2`, `pipeline=3` and `pipeline=4` (issue #321), including both output orders, the half-bit/stage schedule and `4mult`. At all four registered pipeline settings, `run_directed` stresses mid-pipeline reduction on the zero-growth and half-bit/stage schedules with near-limit and convergent-tie values. A standalone 12-vector `fft_cmul` check (`run_cmul_unit`) verifies that twiddle fraction and stage drop round together. Each configuration is regenerated in a temporary directory and driven in Icarus. Every captured output component must equal `FixedPointFFT.run` for the same parameter file in RTL stream order, without rescaling or permutation. A mismatch names the configuration, frame and bin and exits non-zero. To grade every schedule row in the first sweep record, run `GEN_EXACT_ROWS=../measurements/schedule-sweep.json make -C verification gen-exact` from the repo root. This replaces the default list for that run. The target then runs the 12-bit and 18-bit evidence parameter files (`GEN_EXACT_PARAMS`, issue #322); bench port and stimulus widths come from the parameter file. `make gen-exact-record` (manual) streams every `sim/vectors.py` set through the 64-point, 12-bit and 18-bit configurations and appends to `../measurements/rtl-exact.json` |
| `smoke-fft256` | compares `rtl/generated` against a fresh in-memory regen from `rtl/params/fft256.params` — the generator unit test's read-only filename and content equality (issue #203), so a local edit or extra file is named and preserved instead of being regenerated over, and the check fails before Icarus and record writing — and requires the tree to be clean relative to Git (a locally regenerated tree can match its own parameters while differing from the commit a smoke record cites; `rtl/regen.sh` stays the deliberate regen path), then runs Icarus on the generated top against `sim/fixedpoint_model.py` over the `sim/vectors.py` sets (any mismatch exits non-zero with count and first index), checks `synth/fft256.synth.report.json` (the report of the netlist the route was built from, which since issue #374 describes the RTL before that change) for `macro_instance_count == 0` and only `sky130_fd_sc_hd__*` cell types (no Yosys or PDK needed), and **appends** a record to `../measurements/fft256-smoke.json`. Tool-version drift is recorded in the record, not fatal. SQNR in the record is simulated (model vs double precision) at the placeholder widths; no timing claim |
| `smoke-fft256-negctl` | same run with one DUT output bit flipped (`PERTURB`), run through `negctl.sh`; succeeds only if it **fails with** `RTL output differs from bit-accurate model` (`SMOKE_NEGCTL_EXPECT`) and writes no record |
| `gen-exact-negctl` | same exact check with one captured output component flipped per configuration (`GEN_EXACT_PERTURB`), run through `negctl.sh`; succeeds only if it **fails with** `generated RTL output differs from bit-accurate model` (`GEN_EXACT_NEGCTL_EXPECT`). A second control runs the 12-bit design against a model computed at 16-bit output width (`GEN_EXACT_MODEL_OUTPUT_WIDTH`) and must also fail on the mismatch text. A third decodes stage 5's `pipeline=4` controls one count further ahead (`GEN_EXACT_MUTANT=early_decode`) and must also fail on the mismatch text; the shifted phase carries unreset delay-line bits to the output, so this run alone records unknown samples as mismatches and requires numeric differences beside them |
| `gen-unit` | `rtl/gen/tests/test_gen.py`: the generator's unit tests — regen byte-determinism, committed `rtl/generated` vs fresh regen from `rtl/params/fft256.params`, SPDX headers, parameter variations and invalid-parameter rejection. Pure Python; the Icarus/Yosys acceptance class skips, with a reason, when a tool is absent. It also compares the emission of every parameter file, at `pipeline` 0 to 4 and with and without the stall port, file by file with hashes recorded at `505aad8` (`rtl/gen/tests/baseline_505aad8.json`): without the port every file must be byte-identical, and with it only the three files issue #374 changed may differ, and those must equal `rtl/gen/tests/baseline_issue374.json`. The enable distribution of that issue (`rtl/README.md`) is checked in the text (`en` feeds only kept branch inverters; a multiplier's register groups fit one branch), on the elaborated design when Yosys is present (no net of the tree drives more than 32 pins) and in Icarus (a core without the stall port and one with it held high give the same output on every clock). With Icarus, it also checks every `pipeline=4` stage control against the counter decode on every clock from the first reset edge, including with `en` low; mutants with a wrong reset value must mismatch (issue #321) |
| `gen-unit-negctl` | Checks a clean copy of `rtl/`, appends the byte `0xff` to its generated `fft256.v`, and runs the smoke entry point and generator test on the copy. Both must identify `rtl/generated/fft256.v` as differing from a fresh regen. The smoke must preserve the edited bytes and exit before simulation or record writing. |

`smoke-fft256` is the manual evidence writer. RTL CI calls its
`check_no_macros()` function on `synth/fft256.synth.report.json` and on every
other committed `synth/fft256*.synth.report.json`, the two reports of the
current RTL's netlists (`fft256.en32*`) among them, and tests that
a nonzero macro count or a cell type outside `sky130_fd_sc_hd__` fails the
check. Run the same tests from the repository root with
`PYTHONPATH=verification .venv/bin/python -m unittest -v test_fft256_no_macros`.
Records in `measurements/` are append-only evidence. Add a new record and keep
earlier records intact.

## klt functional-verification evidence (issue #159)

`make fv-reports` builds the three reports in `reports/`; `make fv-reports-force`
(`make -B fv-reports`) re-runs all three simulations regardless of file
timestamps (the plain targets skip a report newer than its inputs). Each report
is written to a temporary file and moved into place only after the run meets
that leg's success criterion, so a failed run leaves the previous report
untouched. **Committed today: `fv-rtl.report.json` and
`fv-negctl.report.json` only.** The gate-level report is **pending under #159**
(the ~2 h run has not been committed); the gate-level description below is the
request's design, and only the measured probe supports any gate-level claim.

- `fv-rtl.report.json` — all seven bench tests on the RTL sources, per-test
  pass/fail.
- `fv-gatelevel.report.json` (pending under #159, not yet committed) — the same tests on the committed gate-level
  netlist, zero-delay: the request defines `FUNCTIONAL` (the PDK's
  zero-delay behavioural cell models) and carries no SDF block, so the
  report's `environment.sdf` is `null` — that null is what distinguishes
  this run from the later T1 item 7 SDF-annotated re-run once a routed
  netlist exists (#17). The cell models are the `sky130_fd_sc_hd` Verilog
  files from the PDK revision pinned in `toolchain.json`, materialised under
  `sim_build/pdk-verilog/` by the target so the committed request holds only
  repo-relative paths.
- `fv-negctl.report.json` — the recorded negative control: the RTL leg with
  `FFT_BENCH_PERTURB=1000` in `request.env` (echoed as
  `environment.env`), asserted to fail with the bit-exact mismatch text.

Pinned command (klt **0.9.0**, the lowest released `klayout-tools` whose
`functional-verification` runs this bench — it needs `request.env`
(klayout-tools #4338) for the negative control's stimulus; 0.8.0, the older
repo pin, has no `request.env`):

```sh
make -C verification fv-reports-force   # regenerate all three: RTL + negative control ~1 min; gate-level ~2 h
```

The bench runs unmodified, including its one internal probe: the handshake
equations are asserted against `dut.core_valid`, an internal net of the
wrapper rather than a port. The committed netlist keeps a `core_valid` wire,
so the probe resolves on the gate-level leg and every handshake check runs
there; that the net survives is not guaranteed by synthesis, so a future
netlist may drop it — if it does, the run must say so here and in the report
rather than silently skipping the check.

The requests pin no `requires_tools` entry for iverilog: the 0.9.0
`requires_tools` probe matches against `--version` output, which iverilog
rejects, so a version pin there can never match
(2AMLogic/klayout-tools#7094); the engine version is instead recorded by
the run itself as `environment.engine_version`.

These are the T1 item 5 functional artifacts. They are **uncited** in
`manifests/sky130-dsp-fft.json` pending ratification of `spec/spec.md`: the
tiers doc makes a verdict against a draft spec provisional, so citation
waits for the spec. No test is waived on either leg; a gate-level
disagreement with the RTL run would be filed as its own issue and reported
as measured, not waived.


## CI

`.github/workflows/rtl-ci.yml` runs `fft-bench`, `fft-bench-negctl`, `gen-exact`,
`gen-exact-negctl`, `gen-unit`, `gen-unit-negctl`, `lint`, `lint-negctl`,
`lint-wrapper`, `sqnr-ref`, `sqnr-ref-negctl`, `fxp-model` and
`fxp-model-negctl` on every push
and pull request. CI installs the runner's packaged Icarus and Verilator, which
may differ from the pinned versions, so it skips `check-tools`; locally `make
all` enforces the `toolchain.json` pins (its first prerequisite, `check-tools`,
probes every pinned tool including Yosys), while `make smoke-fft256` records
tool-version drift for the four tools it runs and does not probe Yosys.

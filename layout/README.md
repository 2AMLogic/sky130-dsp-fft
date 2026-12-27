# layout

Place-and-route of the item-1 gate-level netlist
(`../netlist/fft256_stream.sky130_fd_sc_hd.v`, top `fft256_stream`, 60 715
instances on `sky130_fd_sc_hd`) with `klt place-and-route`: floorplan, power
delivery, placement, clock-tree synthesis, detailed routing and the DEF-to-GDS
merge.

**Status: routed on 2026-12-27; the stream, the P&R response and the as-built
netlist are committed under `out/`.** `run.sh` ran the whole flow as one
`heavy`-image batch job, `klt-par-2b12740c307d`, on an `m6i.4xlarge` Spot
instance with `threads: 16`: 3,011 s wall, well inside the profile's
7,200-second ceiling, `status: ok` at `stage_reached: route`, zero routing
DRC violations and zero unrouted nets. Item 2 is cited from this stream in
`manifests/sky130-dsp-fft.json`. The 2026-12-10 submissions that never reached
OpenROAD (a `heavy` runner at klt 0.9.0) predate the image this run used.

No DRC-deck, LVS, timing-closure, antenna or power claim is made here: item 2
is the routed stream and its reproducibility, nothing more. What the run's own
post-route STA sweep says is recorded below as a measurement at named corners,
not a closure claim.

Earlier local status: On 2026-12-06 the
flow ran locally with two OpenROAD threads: floorplan, placement and CTS
finished in 5.5 minutes and global routing closed with zero overflow, but the
detailed route did not finish inside a builder session's compute budget
([#17](https://github.com/2AMLogic/sky130-dsp-fft/issues/17)). That run's
first detailed-route iteration alone took 43 minutes and left 115,867
violations; at sixteen threads on the fleet the whole route closed in 33
minutes of detailed routing (below).

## Flow

| File | Role |
|---|---|
| [`pnr_request.json`](pnr_request.json) | the `klt place-and-route` request |
| [`run.sh`](run.sh) | stages the request and a copy of the netlist in a scratch directory (the batch backend uploads the request's directory), submits it with `klt place-and-route --backend batch`, and collects `out/fft256_stream.gds.gz`, the as-built `out/fft256_stream.asbuilt.v` and `out/pnr_response.json`. `run.sh --submit-only` launches and exits at once, keeping the stage directory it prints; `run.sh --attach <stage>` waits for that job and collects it. `--resume` is refused on the batch backend |
| [`verify.sh`](verify.sh) | the reproducibility check: re-runs the flow into a scratch directory and compares the geometry digests of the two streams; forwards `--submit-only` / `--attach <stage>` to `run.sh` |

Only `out/fft256_stream.gds.gz`, `out/fft256_stream.asbuilt.v` and
`out/pnr_response.json` are evidence; the checkpoints, generated Tcl,
metrics, reports and engine logs a run writes beside them are gitignored
scratch (`.gitignore`).

The stream is committed gzip-compressed: as written it is 139,486,064 bytes,
past GitHub's 100 MB per-file limit, and `run.sh` rewrites it with `gzip -n`
(no name or timestamp in the header, so the container is deterministic too).
KLayout and `klt` read a `.gds.gz` directly; `layout/out/fft256_stream.gds.gz`
is the stream `klt stats`, `klt signoff --attest 2` and `verify.sh` open.

`run.sh` changes to a `mktemp -d` scratch directory holding the request and a
copy of the netlist before calling `klt`, because the batch backend uploads
only the request's directory. The scratch directory is removed when a blocking
run or `--submit-only` fails, and kept otherwise: after `--submit-only` for
`--attach`, and after `--attach` for the engine logs under its
`.klt/place-and-route/openroad-logs/`. With `portable_paths: true` the
response's path fields (`gds_path`, `verilog_path`, ...) read
`{"path": null, "scope": "external"}` because the stage directory is outside
any repository; `run.sh` takes the files from the stage's
`.klt/place-and-route/` instead, the as-built netlist being the `<top>.v` the
runner's `verilog_path` named.

## Request

| Field | Value | Why |
|---|---|---|
| `floorplan.utilization_pct` | 28 | The brief's 25-30% range. A 40% floorplan stalled in detailed routing on 2026-11-04; at 28% the global route closes with zero overflow on every layer. |
| `floorplan.aspect_ratio` | 1.0 | The block has no shape constraint; nothing in the earlier attempt pointed at the die shape. |
| `floorplan.core_margin_um` | 10.0 | Room for the 74 I/O pins. |
| `placement_density` | 0.4 | Global-placement target density (tool default 0.6), committed in `b47f8ac`. |
| `backend` / `batch.image_profile` | `batch` / `heavy` | The whole flow runs as one job on the Spot batch fleet's `heavy` image. |
| `batch.capacity_wait_s` | 600 | Retry submission for up to 600 seconds when fleet capacity is unavailable. `place-and-route` reads this setting from the request. `FFT256_CAPACITY_WAIT_S=N` on `run.sh` passes `--wait-for-capacity N` for one submission instead; the first launch of 2026-12-27 exhausted the 600 s wait on a fleet at its 224-vCPU shared quota (`batch_no_capacity`). |
| `batch.runner_version_check` | Unset | Use the default version check. The runner enforces its major/minor version gate independently. |
| `threads` | 16 | OpenROAD threads per process, including detailed routing. The smallest `heavy` instance row (`m6i.4xlarge`, `m7i.4xlarge`) has 16 vCPUs and `c7i.8xlarge` has 32, so 16 cannot trip `batch_threads_exceed_vcpus` whichever row Spot picks. The same integer is used for the repeat run; a routed DEF and GDS were byte-identical at one and two threads on klt's GCD canary. Unset, OpenROAD runs on one thread. |
| `io.layer_h` / `io.layer_v` | `met3` / `met2` | The sky130hd default. 74 pins on a 1.98 mm die are not a congestion driver, so they are left unconstrained. |
| `power.preset` | `sky130hd` | met1 followpins, met4/met5 straps, tapcells and fillers; the response reports `power.pdn` and `power.tapcell_master`. |
| `constraints.clock_port` / `clock_period_ns` | `clk` / 20.0 | The ratified spec's 50 MHz target. It is an input to timing-driven placement and CTS, not a timing-closure claim. |
| `pdk.corner` | `tt_025C_1v80` | The liberty corner every repair pass sees. |
| `pdk.sweep_corners` | `ss_100C_1v60`, `tt_025C_1v80`, `ff_n40C_1v95` | The spec's signoff corners, for the post-route STA sweep. |
| `seed` | 1 | Placement and routing are stochastic; a stored result must be reproducible. |
| `portable_paths` | true | The runner normalizes response paths using its extracted job directory. Paths outside a detected checkout and the PDK root are marked external. The client copies the response as returned. |

## Reproduce

```sh
layout/run.sh             # floorplan to route; submits one batch job and waits for it
layout/run.sh --submit-only   # launch and exit; prints the job id and the stage directory
layout/run.sh --attach "$STAGE"   # later: wait for that job and collect it
layout/verify.sh          # once out/fft256_stream.gds is committed; same three forms
```

Both need `klt` on `PATH` and the sky130A PDK at the revision pinned in
[`verification/toolchain.json`](../verification/toolchain.json) for local
batch preflight. OpenROAD runs on the batch runner.
`verify.sh` also needs `klt` 0.10.0 or newer for `klt stats --geometry-digest`.
Neither target runs in CI. A run refuses to write into a non-empty `out/`;
move the previous run aside first. The detailed route takes longer than a
builder session may last, so the submit/attach pair is the usual form: a job
id read from `--submit-only` can be polled with
`klt place-and-route <request> --job-status <job id>` and collected from any
later session that holds the stage directory's
`.klt/place-and-route/par-submit.json`.

The committed run's toolchain, read from its response: klt 0.10.0 on the
runner (`klayout-tools==0.10.0`, client `0.10.14.dev85+g51dc5dd792de`,
`runner_compatibility: match`), OpenROAD `26Q4-1310-g98c6045c72`, KLayout
0.30.14 and sky130A at the pinned revision `f6eeac7d…`, with a Liberty deck
hash equal to the submitter's (`sha256:8e78e144…`). The response of a run
records its own toolchain under `provenance` and `engine_version`. The
2026-12-06 local run used klt `0.10.1.dev698+g98f7b7999690`, OpenROAD
`26Q3-1510-g6cb3f2b704` and KLayout 0.30.13.

## Committed evidence

| File | Size | SHA-256 |
|---|---|---|
| `out/fft256_stream.gds.gz` | 17,177,797 bytes | `d886470a15d2c0b5a92dba3dc6060663a90b11dcc581291dc65443bce777e1bf` |
| `out/fft256_stream.asbuilt.v` | 12,028,758 bytes | `7428a7b04394185afd914097231deda68cd7ef221621d258deaf3d3117b32718` |
| `out/pnr_response.json` | 36,378 bytes | `e1426605da9b9c550434d018118fe8c3102275211202a90f0be17659b8ef0686` |

The stream as the runner wrote it (before `gzip -n`) hashes to
`de9c2715c31a4142364cf124af09dbe328629d15564928399c8ace089ac6b908`; its
geometry digest, the timestamp-independent `klt stats --geometry-digest`
value, is `sha256:e2dc9a4642dfb8ebfb374a8f3a96e0b239f3da44156d09b5095be7299d7b21f5`.
It is the digest the item-2 attestation's regeneration claim names and the
one `verify.sh` compares.

**Reproducibility, 2026-12-27.** `layout/verify.sh --submit-only`, then
`--attach`, ran the same request a second time as batch job
`klt-par-3fb44c2c5271` (another `m6i.4xlarge`, 3,099 s, `threads: 16`,
`status: ok`, zero routing DRC violations). The regenerated stream is
byte-identical to the committed one, `fft256_stream.gds.gz` included
(`sha256:d886470a…` for both, so `gzip -n` of a timestamp-free GDS is itself
reproducible), its geometry digest is the same `sha256:e2dc9a46…`, and
`fft256_stream.asbuilt.v` is byte-identical (`sha256:7428a7b0…`) as well. The
two `pnr_response.json` files differ only in run-scoped bookkeeping: the
engine-log invocation ids and generated-Tcl hashes, the job id and the
elapsed seconds; every verdict-bearing field is equal.

`out/fft256_stream.asbuilt.v` is OpenROAD's `write_verilog` of the routed
design: one flat module `fft256_stream` with 68,207 instances against the
synthesis netlist's 60,715 in 19 modules: 757 antenna diodes, the CTS
buffers on 4,344 clock nets and every `repair_design`/`repair_timing` resize
included.
It is the reference a golden LVS run should use (#19), not the pre-CTS
synthesis netlist.

## What the 2026-12-27 batch run showed

One `heavy`-image job on an `m6i.4xlarge` Spot instance (16 vCPU, 8 physical
cores), `threads: 16`, OpenROAD's own elapsed times from the engine logs.

| Stage | Result |
|---|---|
| Job | 3,011 s wall, from launch at 03:19:31Z to `done` with exit 0 at 04:10Z. |
| Floorplan, placement, CTS | Not timed separately by the response; with netlist read, global route, the three-corner STA, the DEF/GDS writes and the two detailed-route passes below, they fit in the 3,011 s. |
| Global route | Zero overflow on every layer; 17.2% average usage, 29.2% at the busiest (`met2`). |
| Detailed route, pass 1 | 9 optimization iterations, 119,986 → 59,732 → 52,701 → 7,067 → 654 → 90 → 15 → 10 → 10 → 0 violations. 23 min 08 s elapsed, 5 h 33 min CPU, 5.7 GB peak. 4.62 mm of wire, 622,544 vias. |
| Antenna repair | 390 antenna violations found, 757 diodes inserted, 390 nets rerouted. |
| Detailed route, pass 2 | 9 iterations, 48,992 → 12,797 → 10,518 → 1,842 → 89 → 19 → 10 → 10 → 0 violations. 9 min 33 s elapsed, 2 h 02 min CPU. |
| End of route | `route_drc_violation_count: 0`; 59,937 signal nets, 0 unrouted; 73 antenna net violations (92 pin violations) remain after repair. 375,558 fillers, 51,333 tapcells, 495,098 placed components in all; 31.2% utilized on the 1,982.66 µm die. |

The response's post-route STA sweep on extracted parasitics, against the
20 ns clock, at the request's `pdk.sweep_corners`:

| Corner | Worst setup slack | Worst hold slack | Max-transition / max-capacitance violations |
|---|---|---|---|
| `ff_n40C_1v95` | +8.92 ns | +0.24 ns | 0 / 0 |
| `tt_025C_1v80` | +1.46 ns | +0.40 ns | 0 / 0 |
| `ss_100C_1v60` | −16.62 ns (TNS −1,206.88 ns) | +0.84 ns | 5,046 / 318 |

The slow corner misses the 50 MHz target, as the pre-route STA in
[`timing/`](../timing/README.md) already did, and carries the transition and
capacitance violations. These are measurements from one route, not a
timing-closure claim; which paths limit the slow corner is
[`timing/probe-paths.sh`](../timing/probe-paths.sh)'s question, not this
flow's.
`min_area_repair` is `clean`; the ASAP7-only merge passes (`via_pad_trim`,
`power_stack_repair`, `m4_grid_repair`) are `skipped` for sky130A.

The route's difficulty did not change between the two runs, only its wall
time: pass 1 opens with 119,986 violations against the two-thread run's
115,867 after its iteration 0 (a different OpenROAD build). At sixteen
threads that pass's first four iterations, the ones that clear the bulk,
took 4 to 6 minutes each where the two-thread run's first took 43, and its
last five took 2 min 25 s together. The job used 42% of the `heavy` ceiling.

## What the 2026-12-06 local run showed

Timings are wall-clock on a shared, fully loaded 16-vCPU worker, with
`threads: 2`; kept for the comparison above.

| Stage | Result |
|---|---|
| Floorplan | 11 s. Die 1982.66 µm square, 721 rows, 29.7% utilized after tapcells. |
| Placement | 4 min 49 s. Global placement ended at overflow 0.099; `repair_design` and `repair_timing` ran. |
| CTS | 32 s. 117 410 instances, 63 456 nets, 30.9% utilized. |
| Global route | 17 s. Zero overflow on every layer (12.8% average usage, 4.69 mm of wire). |
| Detailed route, iteration 0 | 43 min, 1 h 25 min of CPU, 4.85 GB peak. 115 867 violations (55 818 met1 shorts, 25 034 met1 spacing, 16 059 met2 shorts). |

At the CTS stage, before routing, STA on placement-estimated parasitics at
`tt_025C_1v80` reports worst setup slack +2.07 ns and worst hold slack
+0.31 ns against the 20 ns clock; these are pre-route estimates, not a
timing-closure claim.

# layout

Place-and-route of the item-1 gate-level netlist
(`../netlist/fft256_stream.sky130_fd_sc_hd.v`, top `fft256_stream`, 60 715
instances on `sky130_fd_sc_hd`) with `klt place-and-route`: floorplan, power
delivery, placement, clock-tree synthesis, detailed routing and the DEF-to-GDS
merge.

**Status: flow committed for the Spot batch fleet, routed GDS not yet committed.** `run.sh` submits the whole flow as one `heavy`-image batch job, but the fleet runner's klt (0.9.0) refuses the current client and rejects the `--threads` it forwards, so no job has run yet (blocked on [2am#9238](https://github.com/2AMLogic/2am/issues/9238), the runner re-bake).

Earlier local status: On 2026-12-06 the
flow ran locally with two OpenROAD threads: floorplan, placement and CTS
finished in 5.5 minutes and global routing closed with zero overflow, but the
detailed route did not finish inside a builder session's compute budget
([#17](https://github.com/2AMLogic/sky130-dsp-fft/issues/17)). No DRC, LVS,
timing-closure or power claim is made here.

## Flow

| File | Role |
|---|---|
| [`pnr_request.json`](pnr_request.json) | the `klt place-and-route` request |
| [`run.sh`](run.sh) | runs the request from the repository root into `out/`; the JSON response is `out/pnr_response.json`. Further arguments are passed to `klt place-and-route`, so `layout/run.sh --resume` reuses the checkpoints of an interrupted run |
| [`verify.sh`](verify.sh) | the reproducibility check: moves the committed `out/` aside, re-runs the flow and compares the geometry digests of the two streams |

Only `out/fft256_stream.gds` and `out/pnr_response.json` are evidence; the
checkpoints, generated Tcl, metrics, reports and engine logs a run writes
beside them are gitignored scratch (`.gitignore`).

`run.sh` changes to the repository root before calling `klt`, because the
netlist is outside `layout/` and, on a fleet worker, `openroad` is a Docker
wrapper that mounts only the working directory.

## Request

| Field | Value | Why |
|---|---|---|
| `floorplan.utilization_pct` | 28 | The brief's 25-30% range. A 40% floorplan stalled in detailed routing on 2026-11-04; at 28% the global route closes with zero overflow on every layer. |
| `floorplan.aspect_ratio` | 1.0 | The block has no shape constraint; nothing in the earlier attempt pointed at the die shape. |
| `floorplan.core_margin_um` | 10.0 | Room for the 74 I/O pins. |
| `io.layer_h` / `io.layer_v` | `met3` / `met2` | The sky130hd default. 74 pins on a 1.98 mm die are not a congestion driver, so they are left unconstrained. |
| `power.preset` | `sky130hd` | met1 followpins, met4/met5 straps, tapcells and fillers; the response reports `power.pdn` and `power.tapcell_master`. |
| `constraints.clock_port` / `clock_period_ns` | `clk` / 20.0 | The ratified spec's 50 MHz target. It is an input to timing-driven placement and CTS, not a timing-closure claim. |
| `pdk.corner` | `tt_025C_1v80` | The liberty corner every repair pass sees. |
| `pdk.sweep_corners` | `ss_100C_1v60`, `tt_025C_1v80`, `ff_n40C_1v95` | The spec's signoff corners, for the post-route STA sweep. |
| `seed` | 1 | Placement and routing are stochastic; a stored result must be reproducible. |
| `threads` | 2 | OpenROAD threads per stage; a fleet worker's host rules cap an agent at two cores. |
| `portable_paths` | true | The response carries repo-relative paths, so it can be committed. |
| `outputs.dir` | `out` | Every stage artifact lands in `layout/out/`. |

## Reproduce

```sh
layout/run.sh             # floorplan to route; the detailed route takes hours at two threads
layout/verify.sh          # once out/fft256_stream.gds is committed
```

Both need `klt` and `openroad` on `PATH` and the sky130A PDK at the revision
pinned in [`verification/toolchain.json`](../verification/toolchain.json).
`verify.sh` also needs `klt` 0.10.0 or newer for `klt stats --geometry-digest`.
Neither target runs in CI. A run refuses to write into a non-empty `out/`;
move the previous run aside first.

The 2026-12-06 run used klt `0.10.1.dev698+g98f7b7999690` (a worker-pinned
development build), OpenROAD `26Q3-1510-g6cb3f2b704`, KLayout 0.30.13 and the
pinned PDK revision. The response of a run records its own toolchain under
`provenance` and `engine_version`.

## What the 2026-12-06 run showed

Timings are wall-clock on a shared, fully loaded 16-vCPU worker, with
`threads: 2`.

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

The first detailed-routing iteration alone is longer than the three earlier
stages together, and a route cannot be resumed inside a stage: `--resume`
reuses only finished stages. Finishing this block needs an executor that can
run the route stage for several hours on more than two cores.

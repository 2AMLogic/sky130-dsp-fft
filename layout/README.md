# layout

Place-and-route of the item-1 gate-level netlist
(`../netlist/fft256_stream.sky130_fd_sc_hd.v`, top `fft256_stream`, 60 715
instances on `sky130_fd_sc_hd`) with `klt place-and-route`: floorplan, power
delivery, placement, clock-tree synthesis, detailed routing and the DEF-to-GDS
merge.

**Status: batch routing is blocked on the runner re-bake.** `run.sh` submits
the whole flow as one `heavy`-image batch job. The runner's klt 0.9.0
major/minor version gate rejects the current client, so the batch job has yet
to run. With the request's default of one OpenROAD thread, the route is
unlikely to finish within the `heavy` profile's 7,200-second job ceiling.
See [2am#9238](https://github.com/2AMLogic/2am/issues/9238).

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
| [`run.sh`](run.sh) | stages the request and a copy of the netlist in a scratch directory (the batch backend uploads the request's directory), submits it with `klt place-and-route --backend batch`, and collects `out/fft256_stream.gds` and `out/pnr_response.json`. It forwards no arguments, and `--resume` is refused on the batch backend |
| [`verify.sh`](verify.sh) | the reproducibility check: moves the committed `out/` aside, re-runs the flow and compares the geometry digests of the two streams |

Only `out/fft256_stream.gds` and `out/pnr_response.json` are evidence; the
checkpoints, generated Tcl, metrics, reports and engine logs a run writes
beside them are gitignored scratch (`.gitignore`).

`run.sh` changes to a `mktemp -d` scratch directory holding the request and a
copy of the netlist before calling `klt`, because the batch backend uploads
only the request's directory. The scratch directory is removed on exit.

## Request

| Field | Value | Why |
|---|---|---|
| `floorplan.utilization_pct` | 28 | The brief's 25-30% range. A 40% floorplan stalled in detailed routing on 2026-11-04; at 28% the global route closes with zero overflow on every layer. |
| `floorplan.aspect_ratio` | 1.0 | The block has no shape constraint; nothing in the earlier attempt pointed at the die shape. |
| `floorplan.core_margin_um` | 10.0 | Room for the 74 I/O pins. |
| `placement_density` | 0.4 | Global-placement target density (tool default 0.6), committed in `b47f8ac`. |
| `backend` / `batch.image_profile` | `batch` / `heavy` | The whole flow runs as one job on the Spot batch fleet's `heavy` image. |
| `batch.capacity_wait_s` | 600 | Retry submission for up to 600 seconds when fleet capacity is unavailable. `place-and-route` reads this setting from the request. The `--wait-for-capacity` CLI flag is tracked in [klayout-tools#9692](https://github.com/2AMLogic/klayout-tools/issues/9692). |
| `batch.runner_version_check` | Unset | Use the default version check. The runner enforces its major/minor version gate independently. |
| `threads` | Deliberately unset | The batch client omits `--threads`, so OpenROAD defaults to one thread. Set `threads` after the runner re-bake and before the first routing attempt. |
| `io.layer_h` / `io.layer_v` | `met3` / `met2` | The sky130hd default. 74 pins on a 1.98 mm die are not a congestion driver, so they are left unconstrained. |
| `power.preset` | `sky130hd` | met1 followpins, met4/met5 straps, tapcells and fillers; the response reports `power.pdn` and `power.tapcell_master`. |
| `constraints.clock_port` / `clock_period_ns` | `clk` / 20.0 | The ratified spec's 50 MHz target. It is an input to timing-driven placement and CTS, not a timing-closure claim. |
| `pdk.corner` | `tt_025C_1v80` | The liberty corner every repair pass sees. |
| `pdk.sweep_corners` | `ss_100C_1v60`, `tt_025C_1v80`, `ff_n40C_1v95` | The spec's signoff corners, for the post-route STA sweep. |
| `seed` | 1 | Placement and routing are stochastic; a stored result must be reproducible. |
| `portable_paths` | true | The runner normalizes response paths using its extracted job directory. Paths outside a detected checkout and the PDK root are marked external. The client copies the response as returned. |

## Reproduce

```sh
layout/run.sh             # floorplan to route; submits one batch job; the detailed route takes hours
layout/verify.sh          # once out/fft256_stream.gds is committed
```

Both need `klt` on `PATH` and the sky130A PDK at the revision pinned in
[`verification/toolchain.json`](../verification/toolchain.json) for local
batch preflight. OpenROAD runs on the batch runner.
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

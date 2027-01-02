# Trial routes

Routes of netlists other than the one of record. Nothing here replaces
`../out/`, `../postroute/evidence.json`, `netlist/` or `rtl/generated/`, and no
manifest cites it. These are measurements at named corners with nominal RC, not
timing-closure claims.

## `pipeline=4`, mapped for 20 ns (issue #349, 2026-12-29)

**Result.** Extracted worst setup slack at `ss_100C_1v60` is **−7.28 ns**,
against −19.98 ns on the committed route. The slow corner still misses 50 MHz.
Typical and fast corners meet 20 ns, and no corner has a hold violation.

**The comparison changes two things.** The committed route used
`netlist/fft256_stream.sky130_fd_sc_hd.v`, `pipeline=1` mapped with **no** clock
target. The trial is `pipeline=4` mapped **for 20 ns**. The differences below
are pipeline depth *and* mapping target together (and the runner's klt version),
so none of them can be attributed to `pipeline=4` alone. No `pipeline=1` 20 ns
control route was run.

### Identity and settings

| | |
|---|---|
| Parameter file | `rtl/params/fft256.pipeline4.params` |
| Mapped netlist SHA-256 | `82024f939a71046a0aa4fb2cfb21b52583abed156418a323fee0190d24b53a2c` (the one in `timing/README.md`, issue #321; klt 0.9.0, Yosys 0.67+post, `tt_025C_1v80`, 20 ns) |
| Batch job | `klt-par-ba92b7896bbc`, `m6i.4xlarge` Spot, 3,129 s |
| As-built netlist SHA-256 | `ad07f02ea1f66385a4f880ecdd0945c44bf2a76a683fb676d357e81b06a0bc25` |
| Routed DEF SHA-256 | `19ecabfcc2edf0f2941e36952d8c210e6cfe60cb074760540333b150b8920d57` |
| P&R settings | `../pnr_request.json` unchanged except the netlist file (`trial.py` checks this) |

| Version | Committed route | Trial |
|---|---|---|
| klt on the runner | 0.10.0 | **0.10.9** |
| klt client | 0.10.14.dev85+g51dc5dd792de | **0.10.16.dev285+gf591fef18ab6** |
| OpenROAD (route) | 26Q4-1310-g98c6045c72 | same |
| KLayout | 0.30.14 | same |
| Liberty hash, sky130A revision | `sha256:8e78e144…`, `f6eeac7d…` | same |
| OpenROAD (extraction, STA) | 26Q3-1510-g6cb3f2b704 | same |
| klt on the extraction host (recorded only) | 0.10.15.dev615+ga14b44f11295 | **0.10.16.dev285+gf591fef18ab6** |

Two earlier submits, `klt-par-6bdfbee6ca51` and `klt-par-84e8302e1f78`, never
launched (`batch_no_capacity` after 600 s and 3,600 s waits).

### Extracted timing

20 ns propagated `clk`, no I/O delays, nominal RC at all three Liberty corners,
the basis of `../postroute/evidence.json`. Worst slack / total negative slack
in ns.

| Corner | Setup, committed | Setup, trial | Hold, committed | Hold, trial |
|---|---|---|---|---|
| `ss_100C_1v60` | −19.98 / −1,750.15 | **−7.28 / −271.36** | +0.488 / 0 | +0.598 / 0 |
| `tt_025C_1v80` | −0.28 / −0.28 | **+5.98 / 0** | +0.210 / 0 | +0.265 / 0 |
| `ff_n40C_1v95` | +7.85 / 0 | **+11.49 / 0** | +0.120 / 0 | +0.161 / 0 |

The run's own global-routing estimate for the trial is much more optimistic at
the slow corner: −2.19 ns (TNS −27.10 ns) against −7.28 ns extracted.

### Physical results

| | Committed | Trial |
|---|---|---|
| Die area (µm²) | 3,930,920 | 3,994,080 |
| Core area (µm²) | 3,848,420 | 3,911,380 |
| Utilization | 31.20 % | 31.20 % |
| Placed cell area, core × utilization (µm²) | 1,200,734 | 1,220,523 |
| As-built instances (antenna diodes among them) | 68,207 (757) | 69,826 (807) |
| Signal nets | 59,937 | 61,375 |
| Wire length (µm) | 4,625,336 | 4,680,242 |
| Antenna net violations | 73 | **100** |
| Router DRC violations | 0 | 0 |
| Unrouted / partially routed nets | 0 / 0 | 0 / 0 |
| Max-transition / max-capacitance violations at `ss_100C_1v60` (run's estimate) | 5,046 / 318 | 5,700 / 313 |

No deck DRC or LVS was run on the trial, and its GDS is not committed.

### Five worst slow-corner paths

Distinct endpoints, extracted timing. All five are one cone: the sample counter
bit `cnt[1]` (`_407_`), the reorder buffer's read-address decode and its
buffer chain, the combinational read multiplexer (`u_ro`), into an `out_re`
output register. The `pipeline` setting adds no register there.

| Slack (ns) | Startpoint | Endpoint | Likely next fix |
|---|---|---|---|
| −7.279 | `u_core/_407_/Q` | `u_core/_392_/D` (`out_re[6]`) | Register the reorder read between address and data (a generator change); the address buffers alone take about 6.5 ns of this path |
| −6.659 | `u_core/_407_/Q` | `u_core/_395_/D` (`out_re[9]`) | Same register; failing that, split the wide `nor4`/`nand3` collection stages, whose slews here are 2–3 ns |
| −6.387 | `u_core/_407_/Q` | `u_core/_390_/D` (`out_re[4]`) | Same register; failing that, repair the high-slew multiplexer nets (4.8 ns slew on one `nand3`) |
| −5.814 | `u_core/_407_/Q` | `u_core/_396_/D` (`out_re[10]`) | Same register; failing that, repair transitions against the slow corner (repair passes see only `tt_025C_1v80`) |
| −5.673 | `u_core/_407_/Q` | `u_core/_398_/D` (`out_re[12]`) | Same register; failing that, a duplicated or earlier-decoded read address to shorten the buffer chain |

None of these fixes has been tried.

The worst path of each endpoint class of `timing/probe-paths.sh`, for
comparison with the pre-route figures there. The `out_re` endpoints above are
in none of these classes, so the probe does not report this cone.

| Class (`ss_100C_1v60`) | Pre-route | Extracted | Extracted path |
|---|---|---|---|
| `enable` | −469.471 | +0.239 | `u_core/_407_/Q` → `u_core/u_ro/_27175_/DE` |
| `reorder_data` | −13.810 | +5.905 | `u_core/u_s7/_1382_/Q` → `u_core/u_ro/_26224_/D` |
| `datapath` | −0.085 | −4.035 | `u_core/u_m5/_14143_/Q` → `u_core/u_m5/_14058_/D` |

Instance names differ between the pre-route and as-built netlists. `datapath`
also fails at the slow corner after routing: a path inside multiplier 5.

### Files and reproduction

[`pipeline4/pnr_response.json`](pipeline4/pnr_response.json) is the P&R
response; [`pipeline4/evidence.json`](pipeline4/evidence.json) is the record
`trial.py` wrote (identities, hashes, coverage, slacks, paths).

```sh
KEEP_NETLIST="$PWD/.klt/netlist.v" timing/exercise-params.sh rtl/params/fft256.pipeline4.params
FFT256_PNR_NETLIST="$PWD/.klt/netlist.v" FFT256_PNR_OUT="$(mktemp -d)/run" \
    layout/run.sh --submit-only             # prints the stage path; use it as STAGE below
layout/run.sh --attach "$STAGE"
WORK="$(mktemp -d)"
layout/postroute/trial.py "$STAGE" "$WORK" \
    --netlist-sha256 82024f939a71046a0aa4fb2cfb21b52583abed156418a323fee0190d24b53a2c \
    --evidence "$WORK/evidence.json"
```

The stage records the trial output directory for `--attach` in a later shell.
To collect elsewhere, set `FFT256_PNR_OUT` to another empty directory outside
`layout/out` and `layout/revisions`. A trial is never stored or published,
whatever the size of its stream. The extraction work directory and evidence
file must also be outside `layout/out`.

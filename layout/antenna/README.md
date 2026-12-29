# layout/antenna — the 73 antenna violations (issue #350)

**Status: not closed. The committed layout and its evidence are unchanged.** A
trial route with four antenna-repair passes leaves **1** violating net (from
73), with 0 routing DRC violations and 0 unrouted nets. It was not adopted (follow-up #355): it
is not yet antenna-clean, and adopting a stream means regenerating DRC, LVS,
ERC, extraction, timing, the SDF smoke and the signoff record against it.

Counts from the router are OpenROAD `check_antennas`; nothing here is a
foundry antenna signoff.

## Files

| File | Content |
|---|---|
| [`baseline.tsv`](baseline.tsv) | every violation of the committed route: net, pin, layer, check, ratio, limit, diodes on the net (73 nets, 92 pins, 93 rows) |
| [`baseline-route-log.txt`](baseline-route-log.txt) | the repair and antenna lines of the committed job's route log |
| [`trials.json`](trials.json) | settings, versions, counts and failures of every trial |
| [`p4-pnr_request.json`](p4-pnr_request.json), [`p4-pnr_response.json`](p4-pnr_response.json) | the four-pass trial's request (the netlist staged as `netlist.v`) and response |
| [`p4-passes.tsv`](p4-passes.tsv) | that trial's engine messages, and per net the passes before which it violated |
| [`p4-remaining.tsv`](p4-remaining.tsv) | its one remaining violation |
| [`erc-antenna.spec.json`](erc-antenna.spec.json), [`erc-antenna.summary.json`](erc-antenna.summary.json) | the independent `klt erc --pdk sky130` check of the committed stream |
| [`erc-vs-router.tsv`](erc-vs-router.tsv) | each gate `klt erc` flags beside the router's ratio and limit |
| [`list.py`](list.py), [`passes.py`](passes.py), [`compare.py`](compare.py), [`check.sh`](check.sh) | the scripts that produce the tables |

## Baseline

The committed response carries only the count. The list comes from the
retained routed DEF of job `klt-par-2b12740c307d`, whose GDS (before
`gzip -n`, `sha256:de9c2715…`) and as-built netlist (`sha256:7428a7b0…`) are
byte-identical to the committed ones. It was not re-routed: `check_antennas` on
that DEF with the PDK's `nom` tech LEF (host OpenROAD `26Q3-1510`) reports
**73 net and 92 pin violations**, the committed counts. All 93 rows are
`partial_side_area` against a limit of 400: 55 on `met2`, 36 on `met3`, 2 on
`met1`; ratios 401.61 to 1368.02.

## Why the first repair left them

The committed job's log gives counts only. The four-pass trial prints the
violating nets before each pass; its state after pass 1 is the same 73 nets as
the baseline, under the same OpenROAD build (`26Q4-1310`).

| Group | Nets | Engine evidence | Reason |
|---|---|---|---|
| no diode on the net (`diodes_on_net` 0) | 44 | none is among the 390 nets violating before pass 1 | the violation appeared after the first repair's reroute, and the single pass had no later repair |
| diode on the net (`diodes_on_net` > 0) | 29 | all are among the 390; after `Inserted 757 diodes` and the reroute they still violate. `GRT-0243 Unable to repair antennas on net with diodes` is printed once, naming no net | **not determined** per net |

## Trials

| Passes requested | Outcome | Antenna nets | Router DRC | Unrouted |
|---|---|---|---|---|
| 1 (committed, default) | ok | 73 | 0 | 0 |
| 4 | ok, 3,966 s | **1** | 0 | 0 |
| 5 | not run: `batch_no_capacity` | — | — | — |
| 8, twice | not run: `batch_concurrency_cap`, `batch_no_capacity` | — | — | — |
| 10 | request rejected (maximum 8) | — | — | — |

Four passes ran as 390 → 73 → 19 → 4 → 1 violating nets, inserting 757, 92, 22
and 4 diodes (875). All 73 baseline nets are clear at the end: 65 after pass 2,
7 more after pass 3, the last after pass 4.

The remaining net, `u_core/u_ro/net3170` (`met2`, 539.02 against 400), is not
one of the 73. It first violated after pass 3, got one diode in pass 4 and
still violates. The passes had **not** stopped helping: the trial ran out of
them. Whether a fifth clears it is untested. `antenna_repair_ratio_margin` was
not tried.

The trial's post-route STA estimate keeps the baseline's picture
(`ss_100C_1v60` setup −16.62 ns, `tt_025C_1v80` +1.46 ns, at global-routing
estimate only). Its stream was not extracted, DRC'd or LVS'd.

## Independent check of the committed stream

```sh
klt erc layout/out/fft256_stream.gds.gz layout/antenna/erc-antenna.spec.json \
    --top fft256_stream --pdk sky130 --deck sky130 --omit-antenna-tables \
    --format json -o report.json.gz
```

klt `0.10.16.dev370+gf51f301c52d7`, KLayout 0.30.14, stream
`sha256:d886470a…`. **32 violating gate nets** of 292,887 (3 exempt), against
the router's 73 violating nets.

- **Graded:** `li1` (10 violations), `met1` (2), `met2` (22).
- **Not graded:** `poly` (rule `.poly.1` not requested), `met3` to `met5` (the
  spec omits them; `--pdk sky130` has no limit for them).

The spec is the item-11 ERC spec cut down to `poly`–`met2`. The full spec was
stopped after 47 minutes, still in connectivity work after the gate loop. The
report's `erc_status: violations` comes from the cut: the `VDD`/`VSS` labels
are on omitted layers. Item 11 is graded by [`erc/`](../../erc/README.md).

The table's `pin` column was added without rerunning `compare.py` (the
routed DEF was not at hand). Against the committed as-built netlist, each of
its 34 rows has one labelled input pin and no other pin of that instance on
the net, so the router values are those of that pin.

Only one gate is flagged by both. The differences:

- **Diffusion credit.** The tech LEF's side-area limit starts at 400 and rises
  with connected diffusion area; `klt erc` applies the flat "without diode"
  limit. For 21 `met2` gates it flags, the router's limit at that instance is
  above 400 (up to 4517) and its ratio is within it.
- **`li1`.** For the 10 `li1` gates the router report has no `li1` side-area
  entry at that instance.
- **Area measure.** The router's metal rule is a per-layer side-area ratio;
  `klt erc` compares cumulative drawn area (the layer plus those below). On the 2 `met1` gates the router's ratios are 3.22 and
  233.58 against 400.
- **Layers.** 20 of the router's 73 nets violate only on `met3`, which this
  check does not grade.

The remaining router-only `met1`/`met2` nets were not examined one by one. The
check does not show that either count is the right one.

## Reproduce

```sh
# the baseline list, from the job's routed DEF
layout/antenna/check.sh fft256_stream.def baseline.rpt
layout/antenna/list.py baseline.rpt --def fft256_stream.def --expect-nets 73
# per-pass history, from a repaired route's stdout log
layout/antenna/passes.py .klt/place-and-route/openroad-logs/<id>/stdout.log
# erc against router
layout/antenna/compare.py layout/antenna/erc-antenna.summary.json fft256_stream.def baseline.rpt
```

The DEFs (137 MB) and logs are not committed. They are in the batch job
bucket under `jobs/<job id>/`, which expires objects after 30 days.

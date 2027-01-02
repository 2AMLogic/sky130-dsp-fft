# lvs — the routed stream against its as-built netlist (issue #19)

`klt lvs` compares the committed routed stream,
`layout/out/fft256_stream.gds.gz` (#17), against the netlist OpenROAD wrote
for that same routed design, `layout/out/fft256_stream.asbuilt.v` — the
reference [`layout/README.md`](../layout/README.md) names for this check.
`fft256_stream.lvs.request.json` is the request, `fft256_stream.lvs.report.json.gz`
the committed report and `run.sh` reproduces and re-verifies it. Item 4 cites
the report in `manifests/sky130-dsp-fft.json`.

**Verdict (2026-12-27): `status: match` and `power_connectivity.status: match`**,
`error_count: 0`, on `engine: klayout` (KLayout 0.30.14) with the curated
`sky130` deck. Both committed inputs are bound by hash in the report:
`provenance.input.content_hash` is the stream's SHA-256 (`d886470a…`) and
`environment.reference_sha256` the as-built netlist's (`7428a7b0…`), both the
values `layout/README.md` records. `klt lvs --check` re-hashes the stream, the
reference, the library pin-order source and the deck against the report and
exits 0.

## The request

| Field | Value | Why |
|---|---|---|
| `engine` | `klayout` | KLayout's `NetlistComparer`, named in the report. |
| `layout.file` / `deck` / `top` | `../layout/out/fft256_stream.gds.gz`, `sky130`, `fft256_stream` | The routed stream from #17; the deck is content-hashed in `provenance.deck`. |
| `layout.abstract_cells` | `sky130_fd_sc_hd__*` | Every instantiated standard cell is a pin-only black box on the layout side (170 cell types, 495,098 instances, pins resolved from the cells' own labels). Without it the compare would set the cells' transistors against device-less stubs. |
| `layout.def_net_names` | `true` | Recovers the design's net names from the DEF-merged GDS so they line up with the Verilog's (`_019_`, `u_core/_001_`, …). |
| `reference.netlist` / `top` / `form` | `../layout/out/fft256_stream.asbuilt.v`, `fft256_stream`, `gate-level-verilog` | The as-built gate-level netlist, read as Verilog and converted to SPICE. |
| `reference.library` / `pdk` | `sky130_fd_sc_hd`, `sky130A` | Each cell type's real pin order, from the library's own `.spice` (`provenance.pin_order_sources`, 437 cells, SHA-256 `6dec6626…`). |
| `options.power_connectivity.expected_nets` | `{"VPWR": "VDD", "VGND": "VSS"}` | The P&R named the two PDN nets `VDD`/`VSS` (`pnr_response.json`: `library_rail_labels` maps the cells' `VPWR`/`VGND` rails onto them), so every instance's `VPWR` must reach `VDD` and every `VGND` must reach `VSS`: an absolute check, which also catches a uniformly miswired design. |
| `portable_paths` | `true` | The report records repo-relative paths, so it commits and verifies from any checkout. |

## What the claim covers

- **Signal connectivity.** The routed stream implements the as-built
  netlist's signal connectivity: 68,220 net correspondences, 0 devices on
  either side (every cell abstracted), and all 72 top-level ports of the
  reference anchored by name to the same-named layout nets
  (`top_level_pin_anchoring.anchored_pin_count: 72`).
- **Power/ground pin-to-net.** On all 495,098 abstracted instances, fillers
  and tap cells included, every `VPWR` reaches `VDD` and every `VGND` reaches
  `VSS` (`unchecked_expected_pins: []`, `excluded_pins: []`), and `VPB`
  (bound to the restored n-well conductor on every cell that declares it) is
  consistent across the design. `power_pins_derivation.corroborated: true`
  over 165 masters. The power-pin universe is `VGND`, `VPB`, `VPWR`: the deck
  reads no pin for the library's `VNB`, so the substrate tie is **not**
  checked here; the `klt erc` supply check in [`erc/`](../erc/README.md)
  covers it (item 11).

The claim is limited to the comparison of that reference with the routed
stream. It is **not** a rail-continuity, IR-drop or electromigration result
(`klt ring-check`, `klt power`; rail continuity is the `klt erc` check under
`erc/`), not a DRC or antenna result, and
not a timing claim. `body_verification.status` is `unchecked`: no MOS device
was extracted, so nothing was verified about device bodies. The reference is
the routed as-built netlist, not the item-1 synthesized netlist: CTS buffers,
757 antenna diodes and every resize exist only in the as-built netlist and
the stream, so the pre-CTS netlist would mismatch by construction.

`pin_set_difference.layout_only_pins_count` is 64,492: the layout side
reports that many top-level pins the reference does not declare (the list is
headed by the CTS `clknet_*` nets the DEF names), and
`strict_top_level_pin_count` is off (the default), so they are disclosed and
do not fail the compare.

## Warning-severity mismatches

Five `mismatches[]` entries, all `severity: "warning"`, none an error:

| Category | Count | Meaning |
|---|---|---|
| `topology` | 3 | Deck device classes `nfet`, `pfet`, `pnp` have no counterpart and no extracted device (every cell is abstracted). |
| `topology.power_only_pruned` | 1 | Five power-only circuits (`fill_1`, `fill_2`, `fill_4`, `fill_8`, `tapvpwrvgnd_1`) and their 426,891 instances were removed from the layout side before the signal compare; the as-built Verilog never instantiates them. Their power pins were checked first (above). |
| `topology.top_level_pins_anchored` | 1 | The 72 same-named top-level pins were anchored by name before comparing. |

`warnings` is empty.

## Reproduce

```sh
FFT256_LVS_FORCE=1 ./lvs/run.sh  # fresh compare from a checkout with the cited report
./lvs/run.sh --check            # re-hash the cited inputs, library and deck
```

Both read the stream item 2 of the block manifest selects. For a later revision
the request, as-built netlist and report are the ones beside its stream, and a
stream held in the artifact store is fetched and verified first
([Replay](../layout/README.md#replay)).

Use `./lvs/run.sh` if the report path is empty. A fresh run needs `python3`
to read the report and publishes it only when both signal and power report
`match`. A comparison that produces a failing report exits nonzero and prints
the report's path under a unique `lvs/.run-lvs.*/` directory for diagnosis.

Both need `uvx` and the sky130A PDK at the revision
[`verification/toolchain.json`](../verification/toolchain.json) pins under
`$PDK_ROOT` (default `~/.ciel`). The committed report was produced by the
PyPI release `klayout-tools==0.10.12` (`provenance.klt_reinstall_spec`, with
`provenance.deck.released: true`), which `run.sh` pins. It was run on a
GitHub-hosted `ubuntu-24.04` runner
([Actions run 52116341152](https://github.com/2AMLogic/sky130-dsp-fft/actions/runs/52116341152),
at commit `04fcdeb`) and took 47 minutes (extraction 1,963 s, reference
preparation 826 s, compare 13.5 s).

The grading pin, `klayout-tools==0.10.0`, is not used to produce this report:
it ran the same request for 95 minutes without finishing its
`device_extraction` stage and was stopped (klayout-tools#11432 records that
stall as fixed in `0.10.10`). `--check` is tied to the deck bytes of the build
that wrote the report, so run it under the `run.sh` pin
([klayout-tools#11456](https://github.com/2AMLogic/klayout-tools/issues/11456)).
CI re-grades the cited report in `signoff.yml`. When item 4 is met,
`spec/test_signoff_record.py` requires both matches and checks the hashes of
the committed stream and as-built netlist.

# erc — the supply check of the routed stream (issue #20)

`klt erc` checks the committed routed stream,
`layout/out/fft256_stream.gds.gz` (#17), against the committed supply spec
[`fft256_stream.erc.spec.json`](fft256_stream.erc.spec.json): the two PDN
nets and their library rail names must each resolve to one electrical
island through the declared conductor stack, and every drawn n-well and the
p-substrate must carry a tap that reaches power and ground respectively.
`fft256_stream.erc.report.json.gz` is the committed report, `run.sh`
reproduces and re-verifies it, and T1 item 11 cites the report in
`manifests/sky130-dsp-fft.json` beside the P&R response
(`layout/out/pnr_response.json`) and the item-4 LVS report.

**Verdict (2026-12-28): `erc_status: clean`, `erc_finding_count: 0`**, under
the grading pin `klayout-tools==0.10.0` (KLayout 0.30.14) with the curated
`sky130` deck. Each of `VDD`, `VSS`, `VPWR` and `VGND` resolves to exactly one
labelled island (`nets[].matched_islands: 1`); both declared ties are
`checked`, neither `skipped`; nothing is `inapplicable`. `klt signoff` grades
item 11 `met` on it ([`manifests/README.md`](../manifests/README.md)). The
report's `provenance.input.content_hash` is the stream's SHA-256
(`d886470a…`), `provenance.spec.content_hash` the spec's (`8abd8982…`), and
`./erc/run.sh --check` re-hashes the stream, the spec and the deck against
the report and exits 0.

## The spec

The spec is the output of `klt erc --pnr-response layout/out/pnr_response.json`
(`./erc/run.sh --generate-spec`), which `klt`'s own documentation says to
extend per block after inspecting it, plus one added entry: the
`substrate_tap` tie. The generator emits the n-well tie only ("the generated
n-well declaration does not cover the substrate", `docs/cli/erc.md`), and
item 11 asks for both the well and the substrate tie. Every field of the
added entry is a PDK constant or a response fact, so the generator could
emit it: [klayout-tools#11661](https://github.com/2AMLogic/klayout-tools/issues/11661).

| Section | Value | Why |
|---|---|---|
| `stackup` | `poly` (gate, `66/20`, `active_layer` `65/20`), `li1`, `met1`–`met5` with the PDK's `*.label` datatypes (`67/5` … `72/5`) | The whole routing stack the sky130 HD flow uses, so a rail that moved to any level is still traced. `poly` is the gate role every spec must declare; its `label_layer` `66/5` carries no text in this stream (the generator's default; one of the three advisory stderr warnings below). |
| `vias` | `licon1` (`66/44`), `mcon` (`67/44`), `via1`–`via4` (`68/44` … `71/44`) | Bridges every consecutive pair of the stack, so the `met1` followpins, the `met4`/`met5` straps and the cells' `li1` rails are one graph. |
| `nets` | `VDD`, `VSS` (`kind: supply`); `VPWR` `same_net_as` `VDD`; `VGND` `same_net_as` `VSS` | The P&R named the PDN nets `VDD`/`VSS` and mapped the library rails onto them (`pnr_response.json`: `library_rail_labels`), and the stream labels both names: `VDD`/`VSS` once each on `met5` (`72/5`), `VPWR`/`VGND` on every cell's `met1` rail (`68/5`, 990,201 texts). Declaring the tie makes it a graded assertion: drawn is clean, cut is `erc.expected_short_missing`. |
| `ties[0]` `nwell_tap` | `well_layer` `64/20`, `tap_layer` `65/44`, `tap_is_dedicated`, `connect_to` `li1` `through` `licon1`, `net` `VDD` | Every merged n-well polygon must hold a tap (the PDK's `tap` layer, drawn only by `sky130_fd_sc_hd__tapvpwrvgnd_1`) that reaches the `VPWR` rail on `li1` through a `licon1` cut; `VPWR` is `VDD` by the declared tie. |
| `ties[1]` `substrate_tap` | `well_layer` `null`, `well_complement_of` `64/20`, the same tap, `connect_to`, `through`; `net` `VSS` | A sky130 HD block sits in the native p-substrate, which no drawn layer marks. `well_complement_of` derives the substrate as the top-cell extent minus the drawn n-well, so it follows the layout instead of going stale like a `well_boxes` list (issue #3750). Each merged substrate polygon must hold a tap that reaches `VGND` (= `VSS`). |
| `VPB` / `VNB` | not declared | The stream carries these names only on `nwell.label` (`64/5`, `VPB`) and `pwell.label` (`64/59`, `VNB`), which are not conductor layers of the spec, so a net of that name would resolve zero islands for a reason that says nothing about the layout. The well connections they stand for are what `ties[]` checks. |
| `nets[].roles` | not declared | A role is an ownership claim over every conductor shape on a layer; `met4`/`met5` also carry signal routing here, so the claim would be false. Consequence below. |
| flags | `--top fft256_stream --findings-only --compact --deck sky130` | Item 11 grades the supply rules and the tie coverage, not the antenna verdict, so the per-gate accumulation is skipped and the per-gate tables collapsed. `--deck sky130` makes the substrate-continuity check evaluated rather than disclosed (`provenance.deck`), narrows the undeclared-layer list to conductors, and carves out no device bodies (`provenance.devices: []`). |

## What the claim covers

- **Supply continuity.** Through `poly`/`li1`/`met1`–`met5` and their cuts,
  `VDD` is one labelled island and `VSS` is one labelled island, over the
  1,293,388 placed instances; `VPWR` and `VGND` are each the same conductor
  as `VDD` and `VSS` (`erc.expected_short_missing` found nothing missing).
  No `erc.supply_short` between them, on the metal graph or through the
  substrate (`erc.supply_short.substrate` is in `erc_coverage.checked`,
  derived from the deck's `dnwell` isolation layer, which no HD cell draws:
  one shared `vsubs` body carries `substrate_tap`; the 361 n-well bands
  carry `nwell_tap` and never the substrate).
- **N-well tie.** The n-well resolves to 361 merged polygons, the 2.83 µm
  bands the abutting rows form at a 5.44 µm pitch across the core, and each
  one independently holds a tap that reaches `VDD` (`erc.missing_tie:
  ["nwell_tap"]` in `erc_coverage.checked`; 51,333 tap cells placed at
  `tapcell_distance_um: 14` per `pnr_response.json`).
- **Substrate tie.** The complement region resolves to **one** merged
  polygon — the whole 1982.655 µm die extent with the 361 n-well bands
  (50.9% of the extent) as holes — because the substrate strips between the
  bands join through the core margin, which draws no n-well. Its check is
  therefore "at least one tap that reaches `VSS` is drawn in the substrate
  body", which passed. It is the weaker half of the tie evidence by
  construction and is stated as such: it proves the substrate is tied, not
  that every strip is. The per-strip question is answered by the P&R
  response's tap count and pitch and by LVS, which found every instance's
  `VGND` on `VSS`.
- **Gate connectivity.** `erc.floating_gate` ran over all 280,194 gate nets
  and found nothing (`compact.floating_gate_checked`). Not item 11's
  subject; recorded because the rule ran.

## What the claim does not cover

- **Antenna.** `status: not_checked` by request: `--findings-only` skips the
  accumulation, every antenna level is `coverage.skipped` for
  `findings_only`, and the report's exit code was 4. Antenna closure remains
  open ([`ROADMAP.md`](../ROADMAP.md)). `erc_status`, not `status`, is the
  verdict item 11 reads.
- **The unlabelled remainder.** `power_delivery.supply_unlabelled_islands`
  is `{}`: with no `nets[].roles` declared, conductor reachable from no
  label was **not measured**, which is the honest "nobody asked", not a
  zero. A rail severed into a labelled piece and an unlabelled orphan would
  read clean here; `erc.unconnected_net` counts labelled islands.
- **IR-drop and EM.** `klt power`'s business; item 11 is the structural
  question only.
- **Device recognition.** The graph traces conductor geometry with no
  devices: every cell is a black box of conductors, so this is not LVS and
  says nothing about the cells' internals beyond their rails and taps.
  Diffusion is not a conductor in the graph, so continuity that runs through
  source/drain material is not modelled (`klt erc`'s documented caveat); the
  PDN runs on `li1` and above, so nothing in this claim rests on it.

**The spec's own coverage of the layout.**
`erc_coverage.layers_in_stream_without_declaration` is `["64/5", "64/59",
"83/44"]`, narrowed to conducting layers by `--deck sky130`
(`provenance.deck` set) except that an undeclared layer carrying text is
always named. The three are exactly such text-only layers and no conductor:
`nwell.label` (`64/5`, the cells' `VPB`), `pwell.label` (`64/59`, `VNB`) and
`text.drawing` (`83/44`, the cells' property texts such as `clkpos`). Every
layer the deck counts as conducting is named somewhere in the spec — `diff`
and `tap` as `active_layer` and `tap_layer` (the tie's tap, not a `stackup`
conductor), `poly`, `li1`, `met1`–`met5` and the six cuts as `stackup`/`vias`
roles — so no routing level lies outside the connectivity model. What the narrowing filtered out
draws no conductor: the implants and markers (`nsdm`, `psdm`, `npc`, `hvtp`,
`areaid.standardc`, `areaid.diode`), the `*.pin` datatypes (`nwell`,
`pwell`, `li1`, `met1`, `met2`, `met5`), `poly.short`, `prBoundary` and
`boundary`. None of them routes a supply.

**Asserted regions.** None: `checked_by_assertion` is `[]` and
`well_assertion_coverage` is `[]`, so there is no uncovered tap fraction to
quote. The one caller-named choice is listed in
`power_delivery.ties_checked_by_well_assertion` as
`erc.missing_tie:["substrate_tap"]`: the substrate tie's *well side* is the
complement of a layer the spec names, which the grader reports as resting on
the caller's word. The region itself is measured from the stream, the tap
side is the drawn `tap` layer, and the degeneracy test that skips a region
indistinguishable from the die did not fire (`erc_coverage.skipped: []`).

**Advisories.** `klt erc` warned on stderr that the declared `label_layer`s
`66/5` (`poly`), `70/5` (`met3`) and `71/5` (`met4`) carry no text in this
stream (`provenance.label_layers[].label_text_count: 0`). They are the
generator's defaults, every supply label sits on `68/5` or `72/5`
(`label_text_count` 990,201 and 2), and no supply is matched through an
empty layer, so the warnings do not touch the verdict.

## Reproduce

```sh
./erc/run.sh --check            # klt erc --check erc/fft256_stream.erc.report.json.gz
./erc/run.sh --generate-spec    # the generator's half of the spec, for diffing
FFT256_ERC_FORCE=1 ./erc/run.sh # fresh check from a checkout with the cited report
```

The stream is the one item 2 of the block manifest selects. For a later revision
the P&R response and report are the ones beside its stream, and the first and
third commands first fetch and verify a stream held in the artifact store
([Replay](../layout/README.md#replay)).

Use `./erc/run.sh` if the report path is empty. A fresh run needs `uvx`,
`python3` to read the verdict and no PDK install (`--deck` resolves the
curated registry from the klt package); it publishes the report only when
the supply rules item 11 grades are clean, both declared ties have a verdict
in `checked`, and the substrate check was not disclosed as undecidable. A
run that produces a failing report exits nonzero and prints the report's
path under a unique `erc/.run-erc.*/` directory for diagnosis. After
regenerating the spec, re-add the `substrate_tap` entry and the `_comment`
keys; the committed spec is 2,479 bytes.

The committed report was produced by the grading pin itself,
`klayout-tools==0.10.0` (`provenance.klt_reinstall_spec`; `klt_git_commit
9152898a…`), with KLayout 0.30.14 and the deck `sky130` at
`sha256:325e3e39…` (`provenance.deck.released: true`), so `--check` runs
under the same pin, unlike `lvs/run.sh --check`. The run was one
single-threaded KLayout process on a shared builder worker: 890 s wall and
6.2 GB peak resident memory. The report is 4,298 bytes compressed
(`--compact`), SHA-256 `228b5841a1da85c9c510a3d0319f7ae7ec0a44950b80f22f034867a99eee3c08`.

CI re-grades the cited report in `signoff.yml` and runs `klt erc --check`
under the same pin. When item 11 is met, `spec/test_signoff_record.py`
requires the report to be bound to the committed stream and spec, both ties
checked, no supply finding, one island per declared supply and the P&R and
LVS facts the grader resolved.

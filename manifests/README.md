# Block manifest and tier-verdict record

This directory holds this block's `klt signoff` input and its committed
output, so the T1 state is graded by
[`klt signoff`](https://github.com/2AMLogic/klayout-tools/blob/main/docs/cli/signoff.md)
rather than read by hand.

## Files

- **`sky130-dsp-fft.json`**: the block manifest. `block: sky130-dsp-fft`,
  `kind: digital`, and an `evidence` map carrying one entry per attested T1
  item, each pinning the `content_hash` of the artifact it cites. Which items
  are cited is the record's answer, not this file's — see "Current verdict"
  below and `sky130-dsp-fft.signoff.json`.
- **`design-evidence-tiers.md`**: the T1-T4 checklist the grader parses.
  Vendored **byte-identical** from
  [`2AMLogic/klayout-tools@44cc42323184`](https://github.com/2AMLogic/klayout-tools/blob/44cc42323184a2f3a440b89789bf174488a6b1e4/docs/design-evidence-tiers.md)
  (`docs/design-evidence-tiers.md`; upstream is MIT-licensed, and this
  repo's Apache-2.0 `LICENSE` does not relicense the vendored copy). To
  re-vendor, copy the file from a named upstream commit, update the commit
  here, and regenerate the record in the same PR.
- **`sky130-dsp-fft.signoff.json`**: **the verdict of record**, the committed
  output of the command below. Never hand-edit it.
- **`check.py`**: the checks `signoff.yml` runs on that record and the evidence
  it cites. They follow the stream item 2 selects.

## Regenerate

```console
uvx --from "klayout-tools==0.10.0" klt signoff \
    --manifest manifests/sky130-dsp-fft.json \
    --tiers-doc manifests/design-evidence-tiers.md \
    --format json > manifests/sky130-dsp-fft.signoff.json
```

Item 10 is cited from `item10-attestation-39.json`, generated from
`item10-inventory-39.json` (generate, `git add` the new pair, then re-grade:
the grader reads an untracked inventory as `unverifiable_provenance`; run
`--check` last, since
any edit to the inventory or an inventoried file changes the recorded hashes).
**This paragraph names the current pair; cite it from here rather than copying
the version number elsewhere.** The root `README.md` Reproduce row deliberately
points at this section instead of naming a file, so it does not go stale at the
next supersession, and `.github/workflows/signoff.yml` copies no pair either:
`check.py` reads each attestation's path from `sky130-dsp-fft.json`'s
`evidence` map and the inventory path from that attestation's own `source`
(and item 2's stream from its attestation's `provenance.input.path`), so a
supersession of item 2, 9 or 10 edits the manifest and not the workflow.

A superseding inventory's `description` names only the pair it supersedes and
why. Earlier history stays in the superseded files (kept unchanged) and reads
backwards from there.

`-8`, `-7`, `-6`, `-5`, `-4`, `-3`, `-2`, `-1` and
`measurements/synth-placeholder.json` are recorded evidence and stay
unchanged. Every hygiene file is hash-pinned, so any edit to one of them needs
a new superseding pair:

```console
uvx --from "klayout-tools==0.10.0" klt signoff --attest 10 \
    --inventory manifests/item10-inventory-39.json \
    -o manifests/item10-attestation-39.json
uvx --from "klayout-tools==0.10.0" klt signoff --attest 10 \
    --inventory manifests/item10-inventory-39.json \
    --check manifests/item10-attestation-39.json
```

Item 10's `checks[]` run at mint time and gate the envelope. When the edit
that forces a supersession cannot change their result (a `README.md` or
workflow wording change, as for `-33`), the pair is refreshed with
`--skip-local-only` instead: copy the committed attestation to the new name
first, then run the `-o` form above with the flag. It recomputes every pinned
hash and carries the `local_only` outcomes the committed envelope vouches
for; `rtl-ci.yml` still runs those commands on the pull request.

`klt signoff --manifest` exits `3` when at least one T1 item is `unmet` (a
valid, clean run) and `0` when every item is `met`. Any change that affects
the verdict (new evidence, a manifest edit, a vendored-doc bump, a `klt` pin
bump) regenerates and commits the record in the same PR. This repo carries
**three** pins. `klayout-tools==0.10.0` grades the verdict record and attests
item 10 — that pin appears in this file and in
`.github/workflows/signoff.yml`; change those two together. Item 9 is checked
under `klayout-tools==0.8.0`, the grader its committed envelope was generated
with: the 0.10.0 grader adds a dependency-binding check per inventoried file
(55 against the recorded 29) and reports that envelope drifted
(`build_drift: stale`), so the workflow installs 0.8.0 in its own venv for
that one check. Item 1 attests under `klayout-tools==0.9.0`, the lowest
released version whose `klt synthesize` carries the `--netlist`/`--skip-deck`
freshness flags its inventory records (see "Current verdict" below).

## Freshness is CI-enforced

[`.github/workflows/signoff.yml`](../.github/workflows/signoff.yml) re-runs the
command above on every push to `main` and every pull request, and
byte-compares the fresh output against the committed record. A manifest
change without a regenerated record fails the build. Both of its checks run
locally too, with a klt of each pin:

```console
manifests/check.py verdict  --klt KLT_0_10_0
manifests/check.py evidence --klt KLT_0_10_0 --klt-item9 KLT_0_8_0 --klt-erc KLT_0_10_0
```

## A stream in the artifact store

The record today selects a stream tracked in Git. A revision whose stream is
over 5 MB is held in the artifact store
([`layout/README.md`](../layout/README.md#streams-over-5-mb)), and its item 2
entry names two more committed files:

```json
"2": {
  "file": "<item 2 attestation>",
  "content_hash": "sha256:<raw stream>",
  "artifact_manifest": "layout/revisions/<name>/artifacts.manifest.json",
  "artifact_verification": "<klt artifact verify report>"
}
```

CI grades such a record with the stream absent and without store access.
`check.py evidence` requires the [custody evidence](../layout/README.md#custody)
instead of re-attesting the stream. For either kind of stream it compares every pin
and report of items 3, 4 and 11 with the selected digest, so a stale one fails even
after the verdict is regenerated. It still re-hashes the ERC spec and deck.
`check.py verdict` requires item 2 of a stored stream to be `met`, and its citation
to say `content_hash_basis:
"artifact_verification"` and `layout_read: false`, with both `input_verified`
fields `null`: it discloses a verification made earlier and is not a statement
that the store has the stream now.

**No released klt can grade this yet.** 0.10.0 gives item 2 `unmet` /
`unverifiable_provenance`, and 0.10.18, the latest release on 2027-01-02, does
not read `artifact_verification` either. The path is tested on a synthetic
revision ([`spec/test_stored_signoff.py`](../spec/test_stored_signoff.py)) with
the grader pinned to
[`klayout-tools@ea83103c`](https://github.com/2AMLogic/klayout-tools/blob/ea83103c79b1be03b3d9ed295555fed96c2718af/docs/cli/signoff.md#grading-a-store-held-layout-offline),
which needs Python 3.11 or newer. Before the record selects a stored stream:

1. **Confirm that a release supports it**, and move the grading pin and the
   workflow's Python to it.
2. On a host with store access, mint and check the item 2 attestation from the
   raw stream with that pin, run `klt artifact verify MANIFEST --format json`
   from the repository root, and commit both with the new item 2 entry. Use the
   same manifest path in the entry and in the command.
3. Run the [replays](../layout/README.md#replay), which write the revision's DRC,
   LVS and ERC reports, and cite them for items 3, 4 and 11.
4. Keep `--klt-erc` at the pin that produced the cited ERC report. The deck
   differs between klt versions: `ea83103c` reads the committed 0.10.0 report as
   `drifted`. Item 9 keeps 0.8.0 for the same kind of reason.
5. Remove the local copy of the stream, then regenerate the verdict without
   `--tiers-doc` and with `KLT_TIERS_DOC` unset, so that the grader uses the
   checklist it ships. `check.py` compares the verdict's checklist hash with
   that one. `design-evidence-tiers.md` stays as the historical copy.
6. Supersede the affected inventories and attestations and the verdict in the
   same pull request, and
   [publish the stream](../layout/README.md#public-download).

## Current verdict

The block has `tier: null`. The counts live in `sky130-dsp-fft.signoff.json` —
`t1_item_count` and `t1_met_count` there are the authority, not this paragraph
(today: 11 items, 7 `met` — items 1, 2, 3, 4, 9, 10 and 11 — and 4 `unmet`, each
with a stated reason in the same record).

Item 3 is cited from `layout/drc-report.json`, the `klt drc` report of the
same stream against the sky130A PDK's own `sky130A.lydrc` at the pinned
revision (job `klt-drc-9c22096f75aa`; `layout/README.md` has the run, the
engine choice and what the report does not cover). The manifest pins it to
the stream's hash and carries `coverage_disclosed`, the claim's own
quotation of the report's three coverage fields; `require_coverage_disclosure`
makes the grader compare the two set-wise, so a report whose coverage moves
from what this file declares grades `unmet` / `coverage_undisclosed` instead
of `met`. Those three fields are empty lists for every `--engine klayout`
report by construction, which is why the real scope, the deck's 145 rule
categories with FEOL off, is stated in `layout/README.md` and not read from
them. `file` is `scope: "external"` on a batch report, so the citation's
`input_verified` is `null`; `signoff.yml` instead fails when the report's
input hash differs from the committed stream's, and `layout/drc.sh --check`
re-hashes the stream and the deck.

```console
layout/drc.sh                                    # re-run on the fleet; rewrites the report
layout/drc.sh --check                            # re-hash stream and deck against the report
uvx --from "klayout-tools==0.10.0" klt signoff \
    --manifest manifests/sky130-dsp-fft.json \
    --tiers-doc manifests/design-evidence-tiers.md \
    --format json > manifests/sky130-dsp-fft.signoff.json
```

A new report needs its three coverage fields copied into `coverage_disclosed`
before the record is regenerated. `drc.sh` fetches its own pinned klt client
with `uvx`; the 0.10.0 grader is not the client that submits the job. `drc.sh
--check` is not in `signoff.yml`: placing
the report's `$PDK_ROOT/` deck token needs a sky130A install the runner does
not have, and the grader reads the deck drift as `unverifiable` there.

Item 4 cites `lvs/fft256_stream.lvs.report.json.gz`. The routed stream
matches its as-built gate-level netlist in the signal comparison, and the
power/ground pin check also reports `match`. The manifest pins the stream's
SHA-256 (`provenance.input.content_hash`). The grader re-hashes the stream
and records `citation.input_verified: true`.
[The LVS documentation](../lvs/README.md) lists the five warning-severity
entries and the scope of the comparison.

`./lvs/run.sh --check` re-hashes the stream, as-built netlist, library
pin-order source and deck. The script uses the klt build recorded in
`provenance.klt_reinstall_spec`. A fresh comparison takes about 47 minutes.
The signoff grader uses the released 0.10.0 pin.

```console
./lvs/run.sh --check        # klt lvs --check lvs/fft256_stream.lvs.report.json.gz
```

Item 11 is a compound citation, `evidence["11"]`: the `klt erc` report
`erc/fft256_stream.erc.report.json.gz`, the same LVS report and the P&R
response `layout/out/pnr_response.json`. The ERC and LVS parts are pinned to
the stream's SHA-256 and the grader re-hashes both (`input_verified: true`);
the P&R response is a bare path, because its own `provenance.input` is the
netlist it routed, not the stream. The grader reads the ERC report's spec
document off disk (`erc/fft256_stream.erc.spec.json`, resolved relative to
the report's directory or the run's), verifies it against the report's
`provenance.spec.content_hash`, and grades from it: four `supply` nets, two
`ties[]` both in `erc_coverage.checked`, a stackup covering the three strap
layers, no supply-side finding, `power.pdn: true` with
`sky130_fd_sc_hd__tapvpwrvgnd_1` as the tap master, and
`power_connectivity.status: match`. What the met citation states is in its
`power_delivery` block: `ties_checked_by_well_assertion` names the substrate
tie (its region is the complement of the drawn n-well the spec names),
`supply_unlabelled_islands` is `{}` (no `nets[].roles` declared: the
unlabelled remainder was not measured, not zero) and
`substrate_continuity` is `checked`, derived from the deck.
[The ERC documentation](../erc/README.md) states the spec's undeclared drawn
layers, the one-polygon substrate region and what else the claim leaves out.

```console
./erc/run.sh --check           # klt erc --check erc/fft256_stream.erc.report.json.gz
```

The report was produced under the grading pin itself, so the check runs under
it too. `signoff.yml` runs the same check.

Item 2 is cited from `item2-attestation.json`, minted from the committed
routed stream `layout/out/fft256_stream.gds.gz` (see `layout/README.md`) with
the grading pin, so the 0.10.0 CI install can re-check it. It is the
`--attest 2 --input` form: the stream itself is the artifact, and the three
built-in checks (`stream_readable`, `top_cell_non_empty`, `dbu_on_grid`) are
re-run on re-attest; `signoff.yml` reads the stream's path from the
attestation's own `provenance.input.path`, as it reads the other items'
inventory paths from their `source`. Its `provenance.regeneration` block is the
reproducibility claim: the generator is `layout/verify.sh`, and
`regenerated_hash` is the geometry digest (`--hash-kind geometry`, the
timestamp-independent `klt stats --geometry-digest` value) that a second
batch run of the flow reproduced. The grader compares that digest with the
committed stream's own and reports a difference as `stale_artifact`. A
`klt place-and-route` response is deliberately not cited for item 2: klt's
grader accepts that kind for item 11 only, since a response passes on
`status == "ok"` alone.

```console
uvx --from "klayout-tools==0.10.0" klt signoff --attest 2 \
    --input layout/out/fft256_stream.gds.gz \
    --generator "layout/verify.sh" \
    --regenerated-hash sha256:<geometry digest> --hash-kind geometry \
    -o manifests/item2-attestation.json
uvx --from "klayout-tools==0.10.0" klt signoff --attest 2 \
    --input layout/out/fft256_stream.gds.gz \
    --check manifests/item2-attestation.json
```

Item 1 is cited from `item1-attestation-10.json`, generated from
`item1-inventory-10.json` (RTL generator, parameter file, generated RTL,
streaming wrapper, two synthesis requests, and the two gate-level netlists
derived from that RTL with their freshness checks: the timing-unconstrained
`netlist/fft256_stream.en32.sky130_fd_sc_hd.v` and the clock-constrained
`netlist/fft256_stream.en32.clk20ns.sky130_fd_sc_hd.v`). It supersedes the
`-9` pair because issue #374 changed the generator and the generated RTL; the
two netlists `-9` inventoried are mapped from the RTL before that change (see
"Which RTL each record describes" below). The superseded files
are recorded evidence and stay unchanged. Item 1 attests under
`klayout-tools==0.9.0` (see the pin note in "Regenerate"): its netlist
freshness check needs `klt synthesize --netlist --skip-deck`, which the
`0.8.0` CI pin does not provide. The committed envelope was generated and
re-verified under the released pin. Its netlist freshness check shells out to a
bare `klt` resolved from `PATH`, and the attestation removes its own
environment's `bin` directory from that `PATH`, so put a `klt` 0.9.0 on `PATH`
from outside the environment the attestation runs in (for example a venv with
`klayout-tools==0.9.0`, or a symlink to the `uvx` environment's `klt`) when
generating or checking. The recorded outcome otherwise comes from whichever
`klt` is installed on the host, and a klt built from main after 0.10.0 reads
both netlists `drifted` (klayout-tools#9738):

```console
uvx --from "klayout-tools==0.9.0" klt signoff --attest 1 \
    --inventory manifests/item1-inventory-10.json \
    -o manifests/item1-attestation-10.json
uvx --from "klayout-tools==0.9.0" klt signoff --attest 1 \
    --inventory manifests/item1-inventory-10.json \
    --check manifests/item1-attestation-10.json
```

Item 9 is cited from `item9-attestation-20.json`, generated from
`item9-inventory-20.json` (the cocotb streaming-FFT bench and its negative
control, the `pipeline=2` and `pipeline=3` parameter files exercised by that
bench, plus the model, reference, amplitude-sweep, schedule-sweep and
per-size model benches, the shared schedule definitions, the tests of the
shared append-only record writer, and the files the cold_start targets
execute around them: `sim/__init__.py`,
`verification/negctl.sh`, `verification/requirements.txt`,
`verification/flow_tools.py` and `verification/toolchain.json`). The fv
requests and reports are deliberately not inventoried (they are evidence
artifacts around the hashed bench, not part of the cold_start argv). Those
superseded files are recorded
evidence and stay unchanged; their hashes still match the commit that produced
them, but `--check` against the current tree no longer applies to them. Item
9's checks are `local_only` (they need Icarus and the cocotb venv, see
`verification/README.md`), so `--check` in CI skips running them and only
re-verifies the recorded hashes. Kept on `klayout-tools==0.8.0`, the grader
this envelope was generated with (see the pin note in "Regenerate"):

```console
uvx --from "klayout-tools==0.8.0" klt signoff --attest 9 \
    --inventory manifests/item9-inventory-20.json \
    -o manifests/item9-attestation-20.json
uvx --from "klayout-tools==0.8.0" klt signoff --attest 9 \
    --inventory manifests/item9-inventory-20.json \
    --check manifests/item9-attestation-20.json
```

## Which RTL each record describes

Issue #374 changed the generated RTL (`rtl/README.md`, "Enable
distribution"). Nothing was re-routed for it, so the committed evidence now
describes two designs with the same ports, function and latency. **The
physical evidence describes the earlier one.** No record was rewritten to
look current; each successor is a new file.

**Current RTL** (`rtl/generated` as committed, with `fft_enreg.v`):

| record | what it binds |
|---|---|
| item 1, `item1-attestation-10.json` | generator, parameter file, generated RTL, wrapper, both synthesis requests and the two `en32` netlists; each netlist's `klt synthesize --check` reads `match` |
| `netlist/fft256_stream.en32.sky130_fd_sc_hd.v`, `synth/fft256.en32.synth.report.json` | mapping without a clock target, SHA-256 `964f1773…` |
| `netlist/fft256_stream.en32.clk20ns.sky130_fd_sc_hd.v`, `synth/fft256.en32.clk20ns.synth.report.json` | mapping to the 20 ns clock, SHA-256 `b24bd38d…` |
| `timing/README.md`, "Enable distribution in the generated core" | fanout count and pre-route class slacks of those two netlists, beside the control |
| item 10, the pair named under "Regenerate" | the hygiene files; its checks (lint, `fft-bench`, `gen-exact` and their negative controls) ran on the current RTL when it was generated |
| `verification/reports/fv-rtl.report.json`, `fv-negctl.report.json` | `klt functional-verification` RTL leg and its negative control, re-run on the current RTL |
| `measurements/fft256-smoke.json`, third record | Icarus against the model on the current RTL: bit-exact, first valid output at 523 |

**RTL before issue #374** (the tree at `505aad8`), unchanged files:

| record | what it binds |
|---|---|
| `netlist/fft256_stream.sky130_fd_sc_hd.v` (`5a441dc7…`), `synth/fft256.synth.report.json` | the earlier mapping without a clock target: **the input of the committed route** |
| `netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v` (`e667b574…`), `synth/fft256.clk20ns.synth.report.json`, `synth/fft256.clk20ns.synth.ys` | the earlier 20 ns mapping |
| `timing/fft256*.sta.*` and every `timing/README.md` section before the last | STA, probes and trials of netlists mapped from the earlier generator's output |
| `layout/pnr_request.json`, `layout/out/` (response, stream, as-built netlist), `layout/postroute/` | the route of `5a441dc7…`; `pnr_response.json` records that hash as its input |
| `layout/trial/` | a trial route of the earlier generator's `pipeline=4` output; no manifest cites it |
| items 2, 3, 4 and 11 (`item2-attestation.json`, `layout/drc-report.json`, the LVS and ERC reports) | the routed stream `d886470a…`, which is that route's output |
| `verification/fv_gatelevel.request.json` (#159, not yet run) | names `netlist/fft256_stream.sky130_fd_sc_hd.v` |
| `spec/fft-rows.json` Storage row; `measurements/fft-characterization.md` rows citing `synth/fft256.synth.report.json`, `synth/fft256.clk20ns.synth.report.json` or the post-route reports | the earlier mappings and their route |
| `item1-attestation-9.json` and earlier | the earlier sources and netlists |

**Item 9** (the pair named under "Current verdict") binds the bench files,
not an RTL. Issue #365 changed the streaming bench, so that pair was generated
after issue #374 and the cold-start outcome it records is a run on the current
RTL; `item9-attestation-19.json` and earlier record outcomes from before it.
The same `fft-bench` and `fft-bench-negctl` targets are what item 10's
current run and `rtl-ci.yml` execute on the current RTL.

Items 2, 3, 4 and 11 still grade `met`: each is bound to the stream's hash,
and the stream is unchanged. They are evidence about the routed design, which
is the earlier RTL; nothing in the record ties the stream to item 1's
sources. The two netlists are therefore not interchangeable: a route of the
current RTL starts from an `en32` netlist and needs its own DRC, LVS, ERC and
post-route records, and #159's gate-level request should name the netlist it
means to simulate. Neither is part of issue #374.

The earlier reports' `klt synthesize --check` against the current tree reads
`drifted` (exit 3) on `provenance.input.content_hash`, the hash of the RTL
sources, which changed; its `netlist_sha256` comparison still matches each
file. The Storage row's claim (flop
storage, no macro) is checked on all four reports in CI
(`verification/test_fft256_no_macros.py`): each has 26,047 flops and no
macro.

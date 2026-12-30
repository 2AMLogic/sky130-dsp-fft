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

## Regenerate

```console
uvx --from "klayout-tools==0.10.0" klt signoff \
    --manifest manifests/sky130-dsp-fft.json \
    --tiers-doc manifests/design-evidence-tiers.md \
    --format json > manifests/sky130-dsp-fft.signoff.json
```

Item 10 is cited from `item10-attestation-36.json`, generated from
`item10-inventory-36.json` (generate, then re-grade; run `--check` last, since
any edit to the inventory or an inventoried file changes the recorded hashes).
**This paragraph names the current pair; cite it from here rather than copying
the version number elsewhere.** The root `README.md` Reproduce row deliberately
points at this section instead of naming a file, so it does not go stale at the
next supersession, and `.github/workflows/signoff.yml` copies no pair either:
its re-attest step reads each attestation's path from `sky130-dsp-fft.json`'s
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
    --inventory manifests/item10-inventory-36.json \
    -o manifests/item10-attestation-36.json
uvx --from "klayout-tools==0.10.0" klt signoff --attest 10 \
    --inventory manifests/item10-inventory-36.json \
    --check manifests/item10-attestation-36.json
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
change without a regenerated record fails the build.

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

Item 1 is cited from `item1-attestation-9.json`, generated from
`item1-inventory-9.json` (RTL generator, parameter file, generated RTL,
streaming wrapper, two synthesis requests, and the two derived gate-level
netlists with their freshness checks: the timing-unconstrained pair, and
since issue #165 the clock-constrained pair beside it). The superseded files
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
    --inventory manifests/item1-inventory-9.json \
    -o manifests/item1-attestation-9.json
uvx --from "klayout-tools==0.9.0" klt signoff --attest 1 \
    --inventory manifests/item1-inventory-9.json \
    --check manifests/item1-attestation-9.json
```

Item 9 is cited from `item9-attestation-18.json`, generated from
`item9-inventory-18.json` (the cocotb streaming-FFT bench and its negative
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
    --inventory manifests/item9-inventory-18.json \
    -o manifests/item9-attestation-18.json
uvx --from "klayout-tools==0.8.0" klt signoff --attest 9 \
    --inventory manifests/item9-inventory-18.json \
    --check manifests/item9-attestation-18.json
```

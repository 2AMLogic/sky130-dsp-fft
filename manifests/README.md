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

Item 10 is cited from `item10-attestation-28.json`, generated from
`item10-inventory-28.json` (generate, then re-grade; run `--check` last, since
any edit to the inventory or an inventoried file changes the recorded hashes).
**This paragraph names the current pair; cite it from here rather than copying
the version number elsewhere.** The root `README.md` Reproduce row deliberately
points at this section instead of naming a file, so it does not go stale at the
next supersession, and `.github/workflows/signoff.yml` copies no pair either:
its re-attest step reads each attestation's path from `sky130-dsp-fft.json`'s
`evidence` map and the inventory path from that attestation's own `source`, so
a supersession of item 9 or item 10 edits the manifest and not the workflow.

A superseding inventory's `description` names only the pair it supersedes and
why. Earlier history stays in the superseded files (kept unchanged) and reads
backwards from there.

`-8`, `-7`, `-6`, `-5`, `-4`, `-3`, `-2`, `-1` and
`measurements/synth-placeholder.json` are recorded evidence and stay
unchanged. Every hygiene file is hash-pinned, so any edit to one of them needs
a new superseding pair:

```console
uvx --from "klayout-tools==0.10.0" klt signoff --attest 10 \
    --inventory manifests/item10-inventory-28.json \
    -o manifests/item10-attestation-28.json
uvx --from "klayout-tools==0.10.0" klt signoff --attest 10 \
    --inventory manifests/item10-inventory-28.json \
    --check manifests/item10-attestation-28.json
```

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

Not-T1: `tier` is `null`. The counts live in `sky130-dsp-fft.signoff.json` —
`t1_item_count` and `t1_met_count` there are the authority, not this paragraph
(today: 11 items, 3 `met` — items 1, 9 and 10 — and 8 `unmet`, each with a
stated reason in the same record).

Item 1 is cited from `item1-attestation-8.json`, generated from
`item1-inventory-8.json` (RTL generator, parameter file, generated RTL,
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
    --inventory manifests/item1-inventory-8.json \
    -o manifests/item1-attestation-8.json
uvx --from "klayout-tools==0.9.0" klt signoff --attest 1 \
    --inventory manifests/item1-inventory-8.json \
    --check manifests/item1-attestation-8.json
```

Item 9 is cited from `item9-attestation-16.json`, generated from
`item9-inventory-16.json` (the cocotb streaming-FFT bench and its negative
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
    --inventory manifests/item9-inventory-16.json \
    -o manifests/item9-attestation-16.json
uvx --from "klayout-tools==0.8.0" klt signoff --attest 9 \
    --inventory manifests/item9-inventory-16.json \
    --check manifests/item9-attestation-16.json
```

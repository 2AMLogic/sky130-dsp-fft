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
uvx --from "klayout-tools==0.8.0" klt signoff \
    --manifest manifests/sky130-dsp-fft.json \
    --tiers-doc manifests/design-evidence-tiers.md \
    --format json > manifests/sky130-dsp-fft.signoff.json
```

Item 10 is cited from `item10-attestation-22.json`, generated from
`item10-inventory-22.json` (generate, then re-grade; run `--check` last, since
any edit to the inventory or an inventoried file changes the recorded hashes).
**This paragraph names the current pair; cite it from here rather than copying
the version number elsewhere.** The root `README.md` Reproduce row deliberately
points at this section instead of naming a file, so it does not go stale at the
next supersession, and `.github/workflows/signoff.yml` copies no pair either:
its re-attest step reads each attestation's path from `sky130-dsp-fft.json`'s
`evidence` map and the inventory path from that attestation's own `source`, so
a supersession of item 9 or item 10 edits the manifest and not the workflow.

`-22` supersedes `item10-inventory-21.json` / `item10-attestation-21.json`,
which hashed `.github/workflows/signoff.yml` as of main before issue #252
replaced that workflow's two re-attest steps (each naming its item's inventory
and attestation file by hand) with one step that derives both pairs from the
block manifest, so the workflow hygiene entry's content hash moved; the same
hygiene entries and checks are carried unchanged. `-21` supersedes `item10-inventory-20.json` / `item10-attestation-20.json`,
which hashed `README.md` and `.github/workflows/signoff.yml` as of main
before issue #241 narrowed the root README's spec status to what PR #191's key
reviews covered (the status block, the Target specification heading, the
maturity-ladder position and the repo-layout entry say the spec is proposed,
not ratified, with only the storage-evidence decision 0007 ratified on
2026-11-30, instead of ratified as a whole, and the Built agent-native
paragraph no longer calls the spec ratified) and repointed that workflow's
item-10 step at the `-21` pair, so those two hygiene entries' content hashes
moved; the same hygiene entries and checks are carried unchanged. `-20` supersedes `item10-inventory-19.json` / `item10-attestation-19.json`,
which hashed `README.md` and `.github/workflows/signoff.yml` as of main
before issue #216 brought the root README's status lines in line with the
operator's 2026-11-30 ratification of `spec/spec.md` (PR #191: the status
block, the Target specification heading, the maturity-ladder position and the
repo-layout entry no longer say the spec is proposed or unratified) and
repointed that workflow's item-10 step at the `-20` pair, so those two hygiene
entries' content hashes moved; the same hygiene entries and checks are carried
unchanged. `-19` supersedes `item10-inventory-18.json` / `item10-attestation-18.json`,
which hashed `verification/README.md` and `.github/workflows/signoff.yml` as
of main before issue #203 made `smoke-fft256`'s generated-tree check read-only
(reusing the generator unit test's filename and content comparison instead of
regenerating in place, so a local edit survives the check;
`verification/README.md`'s `smoke-fft256` row and the make invocation comment
above it were reworded accordingly) and repointed that workflow's item-9 and
item-10 steps at the `-11` and `-19` pairs, so both hygiene entries' content
hashes moved; the same hygiene entries and checks are carried unchanged.
`-18` supersedes `item10-inventory-17.json` / `item10-attestation-17.json`,
which hashed `.github/workflows/signoff.yml` as of main before issue #188
retired the last two hand-rolled `sim/` test runners
(`sim/test_records.py` and `sim/test_model_sizes.py` wrapped onto
`unittest.TestCase`, the `fxp-model` recipe collapsed onto one `unittest`
invocation) and repointed that workflow's item-9 and item-10 steps at the
`-10` and `-18` pairs over the item-9 supersession those edits forced, so
that hygiene entry's content hash moved; the same hygiene entries and checks
are carried unchanged. `-17` supersedes `item10-inventory-16.json` / `item10-attestation-16.json`,
which hashed `verification/README.md` and `.github/workflows/signoff.yml` as
of main before issue #180 reworded `verification/README.md`'s CI section to
separate `make all`'s local pin enforcement (`check-tools`, probing Yosys
again) from `make smoke-fft256`'s drift recording, and repointed that
workflow's item-9 and item-10 steps at the `-9` and `-17` pairs, so both
hygiene entries' content hashes moved; the same hygiene entries and checks are
carried unchanged. `-16` supersedes `item10-inventory-15.json` / `item10-attestation-15.json`,
which hashed `README.md`, `verification/README.md` and
`.github/workflows/signoff.yml` as of main before issue #71 removed the
hand-rolled Yosys leg of `smoke-fft256` and reworded those READMEs' smoke rows
and prerequisites, and repointed that workflow's item-9 and item-10 steps at the
`-8` and `-16` pairs, so those hygiene entries' content hashes moved; the same
hygiene entries and checks are carried unchanged. `-15` in turn supersedes `item10-inventory-14.json` / `item10-attestation-14.json`,
which hashed `verification/README.md` and `.github/workflows/signoff.yml` as
of main before issue #170 refreshed the README's `gen-exact` row to the
eight-configuration, directed-drop and `fft_cmul` unit-check shape PR #168
added and documented its `GEN_EXACT_ROWS` entry point, and repointed that
workflow's item-10 step at the `-15` pair, so both hygiene entries' content
hashes moved; the same hygiene entries and checks are carried unchanged.
`-14` supersedes `item10-inventory-13.json` / `item10-attestation-13.json`,
which hashed `verification/README.md` and `.github/workflows/signoff.yml` as
of main before issue #159 documented the `fv-reports` target in
`verification/README.md` and repointed that workflow's item-9 step at the
item-9 `-7` pair and its item-10 step at `-14`, so both hygiene entries'
content hashes moved; the same hygiene entries and checks are carried
unchanged. `-13` supersedes `item10-inventory-12.json` / `item10-attestation-12.json`,
which hashed the `.github/workflows/rtl-ci.yml` and
`.github/workflows/signoff.yml` content as of main before PR #155 added a bare
`merge_group:` trigger to both workflows' `on:` maps, so both hygiene entries'
content hashes moved; the same hygiene entries and checks are carried
unchanged. `-12` supersedes `item10-inventory-11.json` / `item10-attestation-11.json`,
which hashed the `.github/workflows/signoff.yml` content as of issue #129's
item-9 `-5` pair, before issue #151 repointed that workflow's item-9 step at
the item-9 `-6` pair and its item-10 step at `-12`, so the workflow file's own
hash moved; the same hygiene entries and checks are carried unchanged. `-11`
supersedes `item10-inventory-10.json` / `item10-attestation-10.json`, which
recorded the `.github/workflows/signoff.yml` content hash as of issue #85's
item-9 re-attest leg, before issue #129 repointed that step at the item-9
`-5` pair and so moved the workflow file's own hash; the same hygiene entries
and checks are carried unchanged. `-10` supersedes
`item10-inventory-9.json` / `item10-attestation-9.json`, which
hashed `.github/workflows/signoff.yml` before issue #85 added the item-9
re-attest leg to that workflow and repointed the item-10 step at that pair; the
same hygiene entries and the previous checks are carried unchanged. `-9`
supersedes `item10-inventory-8.json` / `item10-attestation-8.json`, which
hashed `.github/workflows/rtl-ci.yml` and `verification/README.md` before
PR #130 wired the generator unit tests (`rtl/gen/tests/test_gen.py`) into CI as
the `gen-unit` / `gen-unit-negctl` targets: `rtl-ci.yml` gained the two CI
steps and `verification/README.md` documents the targets, so those two hygiene
entries' content hashes moved. The same hygiene entries and checks are carried
unchanged. `-8` supersedes `item10-inventory-7.json` /
`item10-attestation-7.json`, which hashed `measurements/fft256-smoke.json`
before issue #110 performed the live end-to-end smoke append that issue #94
left outstanding: `make smoke-fft256`
ran the default-path writer end to end and appended exactly one record
(61525 cells, area 1022030.207999 um2 at tt_025C_1v80) below the committed
2026-10-30 record, so that hygiene entry's content hash moved. The same
hygiene entries and checks are carried unchanged. `-7` supersedes
`item10-inventory-6.json` / `item10-attestation-6.json`, which
hashed `verification/README.md` and `.github/workflows/rtl-ci.yml` before
issue #90 replaced the loose-tolerance generator smoke in
`rtl/gen/tests/test_gen.py` with `verification/test_gen_exact.py`
(bit-exact vs the fixed-point model at six configurations), wired into
`rtl-ci.yml` as the `gen-exact` / `gen-exact-negctl` targets; those two checks
join the inventory so the bit-exactness evidence is attested. The same hygiene
entries and the previous checks are carried unchanged. `-6` in turn superseded
`item10-inventory-5.json` / `item10-attestation-5.json`, which hashed
`verification/README.md` before PR #95 single-sourced the negctl
must-fail contract into `verification/negctl.sh` (its four rows now name the
helper); `-6` carried the same checks and hygiene entries. `-5` in turn
superseded `item10-inventory-4.json` / `item10-attestation-4.json`, which
hashed `README.md` and `.github/workflows/signoff.yml` before issue #79 fixed
that Reproduce row (it still named the by-then-superseded `-3`) and repointed
the workflow's re-attest step. `-4` in turn superseded
`item10-inventory-3.json` / `item10-attestation-3.json`, which hashed
`README.md` before the status alignment of issue #62. `-3` in turn superseded
`item10-inventory-2.json` / `item10-attestation-2.json`, whose checks (`lint`,
`sim`, `negctl`) and hygiene entry `measurements/synth-placeholder.json`
covered the retired placeholder flow. `-9` checks the generated core's `lint`
and `lint-negctl`, `lint-wrapper`, `fft-bench` and `fft-bench-negctl`, the
multi-configuration `gen-exact` and `gen-exact-negctl`, and cites
`measurements/fft256-smoke.json`. `-8`, `-7`, `-6`, `-5`, `-4`, `-3`, `-2`, `-1` and
`measurements/synth-placeholder.json` are recorded evidence and stay
unchanged. Every hygiene file is hash-pinned, so any edit to one of them needs
a new superseding pair:

```console
uvx --from "klayout-tools==0.8.0" klt signoff --attest 10 \
    --inventory manifests/item10-inventory-22.json \
    -o manifests/item10-attestation-22.json
uvx --from "klayout-tools==0.8.0" klt signoff --attest 10 \
    --inventory manifests/item10-inventory-22.json \
    --check manifests/item10-attestation-22.json
```

`klt signoff --manifest` exits `3` when at least one T1 item is `unmet` (a
valid, clean run) and `0` when every item is `met`. Any change that affects
the verdict (new evidence, a manifest edit, a vendored-doc bump, a `klt` pin
bump) regenerates and commits the record in the same PR. This repo carries
**two** pins: `klayout-tools==0.8.0` grades the verdict record and attests
items 9 and 10 — that pin appears in this file and in
`.github/workflows/signoff.yml`; change those two together — while item 1
attests under `klayout-tools==0.9.0`, the lowest released version whose
`klt synthesize` carries the `--netlist`/`--skip-deck` freshness flags its
inventory records (see "Current verdict" below).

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

Item 1 is cited from `item1-attestation-3.json`, generated from
`item1-inventory-3.json` (RTL generator, parameter file, generated RTL,
streaming wrapper, synthesis request, and the derived gate-level netlist with
its freshness checks). `-3` supersedes `item1-inventory-2.json` /
`item1-attestation-2.json`, which hashed `rtl/gen/emit.py` before issue #197
deduplicated the two complex-multiplier templates' shared arithmetic (the
three-product and four-product schedules and both accumulators' rounder
connections, 25 byte-identical Verilog lines) into a single `_CMUL_CORE`
string included by both templates: every configuration's generated Verilog is
unchanged — regenerating `rtl/params/fft256.params` and the half-bit stage
schedule `17,17,18,18,19,19,20,20` reproduces every emitted file byte for
byte — but the emitter's own content
hash moved, so the evidence pair is superseded. `-2` in turn supersedes
`item1-inventory.json` / `item1-attestation.json`, which hashed
`rtl/gen/emit.py` before issue #162
taught the emitter the model's mid-pipeline stage-width reduction (equal-width
stage transitions drop their growth bit, rounded convergent, with the twiddle
fraction and a stage B drop rounded once combined in the multiplier): the
production Verilog is unchanged — regenerating `rtl/params/fft256.params`
reproduces every committed file byte for byte — but the emitter's own content
hash moved, so the evidence pair is superseded. The superseded files are
recorded evidence and stay unchanged. Item 1 attests under
`klayout-tools==0.9.0` (see the two-pin note in "Regenerate"): its netlist
freshness check needs `klt synthesize --netlist --skip-deck`, which the
`0.8.0` CI pin does not provide. The committed envelope was generated by an
unreleased dev build, but `--check` excludes `provenance.klt_version` from
its comparison, so the pinned released `klt` re-verifies it as-is — no
regeneration is needed or wanted:

```console
uvx --from "klayout-tools==0.9.0" klt signoff --attest 1 \
    --inventory manifests/item1-inventory-3.json \
    -o manifests/item1-attestation-3.json
uvx --from "klayout-tools==0.9.0" klt signoff --attest 1 \
    --inventory manifests/item1-inventory-3.json \
    --check manifests/item1-attestation-3.json
```

Item 9 is cited from `item9-attestation-11.json`, generated from
`item9-inventory-11.json` (the cocotb streaming-FFT bench and its negative
control, plus the model, reference, amplitude-sweep, schedule-sweep and
per-size model benches, the tests of the shared append-only record writer, and
the files the cold_start targets execute around them: `sim/__init__.py`,
`verification/negctl.sh`, `verification/requirements.txt`,
`verification/flow_tools.py` and `verification/toolchain.json`). It supersedes
`item9-inventory-10.json` / `item9-attestation-10.json` (recorded evidence,
kept unchanged): issue #203 replaced `smoke-fft256`'s in-place regeneration
check — which erased the local discrepancy it was checking for — with the
generator unit test's read-only filename and content comparison (a
mismatching or extra file in `rtl/generated` is named and preserved, the check
fails before Icarus and record writing, the Git-clean check is kept, and the
generator is imported inside the check so the cold_start argv's import surface
is unchanged), so the content hashes of `verification/test_fft256_smoke.py`
and `verification/Makefile` moved; `-11` re-hashes the identical list, checks
and pins. `-10` in turn supersedes
`item9-inventory-9.json` / `item9-attestation-9.json` (recorded evidence,
kept unchanged): issue #188 wrapped `sim/test_records.py`'s 11 and
`sim/test_model_sizes.py`'s 8 module-level `test_*` functions as `Records`
and `ModelSizes` methods on `unittest.TestCase`, deleting the two surviving
copies of the hand-rolled `main()` runner (byte-identical to the four #86
retired) and collapsing `verification/Makefile`'s `fxp-model` recipe onto one
`python -m unittest` invocation over all five modules — `Ran 53 tests` is
printed even when an earlier module errors, instead of Make stopping before
the later modules start — so the content hashes of those three files moved;
`-10` re-hashes the identical list, checks and pins. `-9` in turn supersedes
`item9-inventory-8.json` / `item9-attestation-8.json` (recorded evidence,
kept unchanged): issue #180 restored the per-tool probe dispatch in
`verification/flow_tools.py` (`installed(tools=...)` invokes only the
requested tools; `check()` enforces every non-`pdk` pin, Yosys included, and
fails closed on a pinned tool with no probe) and pointed
`test_fft256_smoke.py`'s `installed_tools()` at its four tools, so those two
content hashes moved; `-9` re-hashes the identical list, checks and pins.
`-8` in turn supersedes
`item9-inventory-7.json` / `item9-attestation-7.json` (recorded evidence,
kept unchanged): issue #71 removed the hand-rolled Yosys leg of `smoke-fft256`
(`verification/test_fft256_smoke.py`, `flow_tools.py`, `toolchain.json` and
`Makefile` changed, so their content hashes moved); `-8` re-hashes the
identical list, checks and pins. `-7` in turn supersedes
`item9-inventory-6.json` / `item9-attestation-6.json` (recorded evidence,
kept unchanged): issue #159 added the `fv-reports` target to
`verification/Makefile` — `klt functional-verification` requests and
committed reports (`verification/reports/`) running the same hashed bench
(`test_fft256_stream.py`) on the RTL sources and as a recorded negative control
(the gate-level report on the committed netlist is pending under #159, not yet
committed), under `klayout-tools==0.9.0`
(see `verification/README.md`) — so the Makefile entry's content hash moved;
`-7` re-hashes the identical list, checks and pins, and the fv requests and
reports are deliberately not inventoried (they are evidence artifacts around
the hashed bench, not part of the cold_start argv). `-6` in turn hashed these
sources as generated in PR #147 but was not regenerated when PR #137
(`sim/fixedpoint_model.py`, `sim/records.py`, `sim/test_records.py`,
`verification/test_fft256_smoke.py`) and PR #132 (`sim/test_schedule_sweep.py`)
edited attested sources off a base lacking `-5` and merged green on the
superseded `-4` pair, leaving `--check` on main at `status: drifted` for those
five hashes (issue #151); `-6` carries the identical inventory list, checks and
pins. `-5` in turn supersedes `item9-inventory-4.json` /
`item9-attestation-4.json`, whose testbenches
hashed the smoke bench's own module but not the two repo files its import
surface loads during the same cold_start argv: `flow_tools` is imported
transitively (`sim.test_records` imports `test_fft256_smoke`, which imports
`flow_tools`; only its module body runs inside the argv, its functions
belonging to the `smoke-fft256` flow outside it), and `toolchain.json` is read
at import time by `flow_tools.py`'s module-level `PINS` read (it sources the
pins block and carries the `liberty_corner`/`liberty_file` every timing claim
must name), so an edit to either passed every signoff gate while a recorded
cold_start pass stood — issue #129's drift probe, the reason both join the
list here. `.github/workflows/signoff.yml` now re-verifies this pair under
`--check`. `-5` in turn supersedes `item9-inventory-3.json` /
`item9-attestation-3.json` (superseded by `-4` over issue #85's item-9
re-attest gate: the `fxp-model` target had grown to `sim.test_overflow_range`,
`sim.test_schedule_sweep` and `sim.test_model_sizes`, and `sim/__init__.py`
(issue #84's sys.path-bootstrap retirement) and the `negctl.sh` single-sourcing
of PR #95 postdate `-3`, so a cold_start pass of record was attested over
files the inventory did not hash; `-4` added them and arrived with the
workflow's item-9 leg) and `item9-inventory-2.json` / `item9-attestation-2.json`
(superseded by `-3` over issue #94's record-writer consolidation: the
append-only write moved from three copy-pasted tails to `sim/records.py`,
`test_fft256_smoke.py`'s writer gained a path parameter, and `fxp-model` also
began running `sim.test_records`) and `item9-inventory.json` /
`item9-attestation.json`, which cited the removed Icarus wrapper smoke bench
(`tb_fft256_stream.sv`, `sim-wrapper*`). Those superseded files are recorded
evidence and stay unchanged; their hashes still match the commit that produced
them, but `--check` against the current tree no longer applies to them. Item
9's checks are `local_only` (they need Icarus and the cocotb venv, see
`verification/README.md`), so `--check` in CI skips running them and only
re-verifies the recorded hashes. Pinned `klayout-tools==0.8.0`:

```console
uvx --from "klayout-tools==0.8.0" klt signoff --attest 9 \
    --inventory manifests/item9-inventory-11.json \
    -o manifests/item9-attestation-11.json
uvx --from "klayout-tools==0.8.0" klt signoff --attest 9 \
    --inventory manifests/item9-inventory-11.json \
    --check manifests/item9-attestation-11.json
```

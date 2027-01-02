# layout

Place-and-route of the item-1 gate-level netlist
(`../netlist/fft256_stream.sky130_fd_sc_hd.v`, top `fft256_stream`, 60 715
instances on `sky130_fd_sc_hd`) with `klt place-and-route`: floorplan, power
delivery, placement, clock-tree synthesis, detailed routing and the DEF-to-GDS
merge.

**Status: routed on 2026-12-27; the stream, the P&R response and the as-built
netlist are committed under `out/`.** `run.sh` ran the whole flow as one
`heavy`-image batch job, `klt-par-2b12740c307d`, on an `m6i.4xlarge` Spot
instance with `threads: 16`: 3,011 s wall, well inside the profile's
7,200-second ceiling, `status: ok` at `stage_reached: route`, zero routing
DRC violations and zero unrouted nets. Item 2 is cited from this stream in
`manifests/sky130-dsp-fft.json`. The 2026-12-10 submissions that never reached
OpenROAD (a `heavy` runner at klt 0.9.0) predate the image this run used.

No LVS, timing-closure, antenna or power claim is made here: item 2 is the
routed stream and its reproducibility, nothing more, and the deck DRC of
that stream is its own section below. What the run's own post-route STA
sweep says is recorded below as a measurement at named corners, not a
closure claim.

Earlier local status: On 2026-12-06 the
flow ran locally with two OpenROAD threads: floorplan, placement and CTS
finished in 5.5 minutes and global routing closed with zero overflow, but the
detailed route did not finish inside a builder session's compute budget
([#17](https://github.com/2AMLogic/sky130-dsp-fft/issues/17)). That run's
first detailed-route iteration alone took 43 minutes and left 115,867
violations; at sixteen threads on the fleet the whole route closed in 33
minutes of detailed routing (below).

## Flow

| File | Role |
|---|---|
| [`pnr_request.json`](pnr_request.json) | the `klt place-and-route` request |
| [`run.sh`](run.sh) | stages the request and a copy of the netlist in a scratch directory (the batch backend uploads the request's directory), submits it with `klt place-and-route --backend batch`, and collects `out/fft256_stream.gds.gz`, the as-built `out/fft256_stream.asbuilt.v` and `out/pnr_response.json`. `run.sh --submit-only` launches and exits at once, keeping the stage directory it prints; `run.sh --attach <stage>` waits for that job and collects it. `--resume` is refused on the batch backend. A stream over 5 MB as produced goes to the artifact store instead of the checkout ([below](#streams-over-5-mb)) |
| [`verify.sh`](verify.sh) | the reproducibility check: re-runs the flow into a scratch directory and compares the regenerated stream with the one the record selects, by geometry digest when that stream is tracked in Git and by SHA-256 when it is held in the store; forwards `--submit-only` / `--attach <stage>` to `run.sh` |
| [`revision.py`](revision.py) | the collection of a finished route, including the upload, per-revision manifest and summary of a stream too large for Git, and which stream the record selects (item 2 of the block manifest), its download and its custody check ([below](#streams-over-5-mb)) |
| [`attest.sh`](attest.sh) | re-runs the item 2 attestation's checks on the selected stream ([below](#replay)) |
| [`trial/`](trial/README.md) | trial routes of other netlists (`FFT256_PNR_NETLIST` on `run.sh`, [`postroute/trial.py`](postroute/trial.py)); not evidence for any manifest item |
| [`postroute/`](postroute/postroute.py) | extracted parasitics, three-corner STA, SDF export and the SDF smoke bench ([below](#extracted-parasitics-and-sdf)) |
| [`postroute/equiv.py`](postroute/equiv.py) | register and output equivalence of the synthesis input and the as-built netlist ([proof and replay](#synthesized-to-routed-logic-equivalence)) |
| [`drc-request.json`](drc-request.json) | the `klt drc` request for the deck DRC of the committed stream ([below](#deck-drc)) |
| [`drc.sh`](drc.sh) | runs that request with `klt drc --backend batch` and collects `drc-report.json`; `drc.sh --check` re-hashes the stream and the deck the committed report names |
| [`drc-rule-categories.txt`](drc-rule-categories.txt) | the 145 rule categories the deck declares on an empty layout (`klt drc --list-rule-categories`), the exact set the run asserts |
| [`drc-negctl.py`](drc-negctl.py) / [`drc-negctl.gds`](drc-negctl.gds) | the negative control the deck must flag first: three met1 shapes, one 0.10 µm wide (`m1.1`) and two 0.10 µm apart (`m1.2`) |
| [`drc-uncovered-layers.py`](drc-uncovered-layers.py) | lists the drawn layer/datatype pairs the deck never reads |
| [`drc-report.json`](drc-report.json) | the committed `klt drc` report, cited for item 3 |

The place-and-route and deck DRC runs retain `out/fft256_stream.gds.gz`,
`out/fft256_stream.asbuilt.v`, `out/pnr_response.json` and `drc-report.json`
as evidence. The checkpoints, generated Tcl, metrics, reports and engine logs
a run writes beside them are gitignored scratch (`.gitignore`).

The stream is committed gzip-compressed: as written it is 139,486,064 bytes,
past GitHub's 100 MB per-file limit, and `run.sh` rewrote it with `gzip -n`
(no name or timestamp in the header, so the container is deterministic too).
KLayout and `klt` read a `.gds.gz` directly; `layout/out/fft256_stream.gds.gz`
is the stream `klt stats`, `klt signoff --attest 2` and `verify.sh` open.
That route was collected before the 5 MB rule. It stays as committed; a
stream of that size collected today goes to the artifact store
([Streams over 5 MB](#streams-over-5-mb)).

`run.sh` changes to a `mktemp -d` scratch directory holding the request and a
copy of the netlist before calling `klt`, because the batch backend uploads
only the request's directory. The scratch directory is removed when a blocking
run or `--submit-only` fails, and kept otherwise: after `--submit-only` for
`--attach`, and after `--attach` for the engine logs under its
`.klt/place-and-route/openroad-logs/`. With `portable_paths: true` the
response's path fields (`gds_path`, `verilog_path`, ...) read
`{"path": null, "scope": "external"}` because the stage directory is outside
any repository; `run.sh` takes the files from the stage's
`.klt/place-and-route/` instead, the as-built netlist being the `<top>.v` the
runner's `verilog_path` named.

## Request

| Field | Value | Why |
|---|---|---|
| `floorplan.utilization_pct` | 28 | The brief's 25-30% range. A 40% floorplan stalled in detailed routing on 2026-11-04; at 28% the global route closes with zero overflow on every layer. |
| `floorplan.aspect_ratio` | 1.0 | The block has no shape constraint; nothing in the earlier attempt pointed at the die shape. |
| `floorplan.core_margin_um` | 10.0 | Room for the 74 I/O pins. |
| `placement_density` | 0.4 | Global-placement target density (tool default 0.6), committed in `b47f8ac`. |
| `backend` / `batch.image_profile` | `batch` / `heavy` | The whole flow runs as one job on the Spot batch fleet's `heavy` image. |
| `batch.capacity_wait_s` | 600 | Retry submission for up to 600 seconds when fleet capacity is unavailable. `place-and-route` reads this setting from the request. `FFT256_CAPACITY_WAIT_S=N` on `run.sh` passes `--wait-for-capacity N` for one submission instead; the first launch of 2026-12-27 exhausted the 600 s wait on a fleet at its 224-vCPU shared quota (`batch_no_capacity`). |
| `batch.runner_version_check` | Unset | Use the default version check. The runner enforces its major/minor version gate independently. |
| `threads` | 16 | OpenROAD threads per process, including detailed routing. The smallest `heavy` instance row (`m6i.4xlarge`, `m7i.4xlarge`) has 16 vCPUs and `c7i.8xlarge` has 32, so 16 cannot trip `batch_threads_exceed_vcpus` whichever row Spot picks. The same integer is used for the repeat run; a routed DEF and GDS were byte-identical at one and two threads on klt's GCD canary. Unset, OpenROAD runs on one thread. |
| `io.layer_h` / `io.layer_v` | `met3` / `met2` | The sky130hd default. 74 pins on a 1.98 mm die are not a congestion driver, so they are left unconstrained. |
| `power.preset` | `sky130hd` | met1 followpins, met4/met5 straps, tapcells and fillers; the response reports `power.pdn` and `power.tapcell_master`. |
| `constraints.clock_port` / `clock_period_ns` | `clk` / 20.0 | The ratified spec's 50 MHz target. It is an input to timing-driven placement and CTS, not a timing-closure claim. |
| `pdk.corner` | `tt_025C_1v80` | The liberty corner every repair pass sees. |
| `pdk.sweep_corners` | `ss_100C_1v60`, `tt_025C_1v80`, `ff_n40C_1v95` | The spec's signoff corners, for the post-route STA sweep. |
| `seed` | 1 | Placement and routing are stochastic; a stored result must be reproducible. |
| `portable_paths` | true | The runner normalizes response paths using its extracted job directory. Paths outside a detected checkout and the PDK root are marked external. The client copies the response as returned. |

## Reproduce

```sh
layout/run.sh             # floorplan to route; submits one batch job and waits for it
layout/run.sh --submit-only   # launch and exit; prints the job id and the stage directory
layout/run.sh --attach "$STAGE"   # later: wait for that job and collect it
layout/verify.sh          # regenerate the selected stream and compare it
layout/verify.sh --submit-only
layout/verify.sh --attach "$STAGE"   # use the stage printed by verify.sh
```

Both need `klt` on `PATH` and the sky130A PDK at the revision pinned in
[`verification/toolchain.json`](../verification/toolchain.json) for local
batch preflight. OpenROAD runs on the batch runner.
Both scripts use `flock`.
`verify.sh` also needs `klt` 0.10.0 or newer for `klt stats --geometry-digest`.
Neither target runs in CI. A run refuses to write into a directory that
holds a run, on disk or in Git, and `out/` holds the committed one: a new
route of the design is collected as a new revision,
`FFT256_PNR_OUT=layout/revisions/<name>`, and earlier outputs are never moved
or overwritten. The detailed route can outlast a builder session. Poll the
job id printed by `--submit-only` with
`klt place-and-route <request> --job-status <job id>`. Keep the whole stage
directory for collection in a later session. Each attach reinstalls the
artifacts there, so the script locks the stage through collection, and
`revision.py collect` and `set-aside` take the same lock when called directly. A
second attach or collection of a busy stage exits before writing anything.
Retry it after the first finishes. `klt` merges what it receives into the files already there, so
each attach first moves those to the stage's `.klt/previous/`, which holds the
latest set only. A file the job did not deliver is then missing, and the
collection fails. No collection may write inside a `.klt` directory. A stage
ignores its own files, so one kept in a checkout (`TMPDIR`) offers Git nothing.

The stage also records what the submission was for: a route of the design
(`revision-output`), a trial (`trial-output`) or a scratch run
(`scratch-output`), each with its destination. A route of the design stays one
if the checkout's netlist is edited before the attach, and `FFT256_PNR_NETLIST`
or `FFT256_PNR_SCRATCH` is refused there. `revision.py collect` reads the same
record, so calling it directly does not turn one kind into another. The
destination of a route of the design is saved relative to the checkout: an
attach from another worktree collects into that worktree. Trial and scratch
destinations are saved as absolute paths. A stage without such a record is
collected as a route of the design only if its netlist is the checkout's;
otherwise name it as a trial with `FFT256_PNR_NETLIST` and `FFT256_PNR_OUT`.

The committed run's toolchain, read from its response: klt 0.10.0 on the
runner (`klayout-tools==0.10.0`, client `0.10.14.dev85+g51dc5dd792de`,
`runner_compatibility: match`), OpenROAD `26Q4-1310-g98c6045c72`, KLayout
0.30.14 and sky130A at the pinned revision `f6eeac7d…`, with a Liberty deck
hash equal to the submitter's (`sha256:8e78e144…`). The response of a run
records its own toolchain under `provenance` and `engine_version`. The
2026-12-06 local run used klt `0.10.1.dev698+g98f7b7999690`, OpenROAD
`26Q3-1510-g6cb3f2b704` and KLayout 0.30.13.

## Streams over 5 MB

A generated file larger than 5 MB as produced is held in the artifact store
and not in Git (fleet rule of 2027-01-01, issue #371). For the routed stream
the size that counts is the file `klt place-and-route` wrote: 5,000,000 bytes
is still eligible for Git and 5,000,001 is not. Compressing the stream does
not move it back under the limit (5,000,001 zero bytes gzip to under 5 kB and
are stored all the same), and neither does splitting it or Git LFS.

The committed route predates the rule. `out/fft256_stream.gds.gz`, the
records that cite it and the history that holds it are unchanged, and it is
still the stream the block manifest selects. **No stream of this block has
been stored yet.** What follows was exercised on disposable Git fixtures with
a stub route, a stub `klt artifact put` and `klt artifact test-store`, klt's
loopback stand-in for the store
([`postroute/test_stored_layout.py`](postroute/test_stored_layout.py)), and on
a synthetic revision for grading
([`spec/test_stored_signoff.py`](../spec/test_stored_signoff.py)); none
of those runs is evidence that the fleet store holds anything.

### Collection

A route of the design is collected into `out/` or a directory below
`revisions/` of the checkout whose `run.sh` collects it. Any other destination
is refused, including another worktree's. These are also the two directories
trials may not write to. `run.sh` looks at the size of the stream as produced:

| Stream as produced | What the directory receives |
|---|---|
| 5,000,000 bytes or fewer | `fft256_stream.gds.gz` (`gzip -n`), `fft256_stream.asbuilt.v` and `pnr_response.json`, as before |
| more | the stream is uploaded with `klt artifact put`, and the directory receives the files below |

| File | Content |
|---|---|
| `artifacts.manifest.json` | a new `klt artifact` manifest for this revision with one entry: `name`, the path the stream would have had in the repo (`layout/revisions/<name>/fft256_stream.gds`), its raw `sha256`, `size`, `uri` and `media_type` |
| `summary.json` | the design revision (commit, and the path and SHA-256 of the netlist and the request), the tool and PDK pins read from the P&R response, the command, and the checks that gated publication |
| `fft256_stream.asbuilt.v`, `pnr_response.json` | as before |
| `fft256_stream.gds`, `.gitignore` | a local copy of the stream for the checks that run next, and the rule that keeps it out of Git. Neither file is committed: the rule ignores itself, so it stays beside the stream when another commit is checked out. The root `.gitignore` names the stream too |

```sh
FFT256_PNR_OUT=layout/revisions/<name> layout/run.sh --submit-only
FFT256_PNR_OUT=layout/revisions/<name> layout/run.sh --attach "$STAGE"
```

- **Checks come before publication.** For a stream of either size,
  `revision.py collect` checks that the route finished (`status: ok`,
  `stage_reached: route`), that the response names the staged netlist, and that
  the staged netlist and request are the ones the current commit holds. For a
  stream over the limit it also checks that the response carries its tool and
  PDK pins. Then it uploads. The stage's netlist, request and response are read
  once, so the checks and the summary describe the same input.
- **One rename publishes.** Either form is built in a private directory beside
  the destination and renamed into place once complete. A refused or failed
  upload exits non-zero and leaves the checkout as it was: no manifest, no
  summary, no partial directory. Once the store answers, the same `--attach`
  collects. Of two collections into one destination, the later one exits
  non-zero and leaves the first one's files alone. A blocking `run.sh` removes
  its stage when it fails, so use the submit/attach pair for a route whose
  stream will be stored.
- **Revisions are append-only.** Each gets its own directory and its own
  manifest. A directory that holds a run is refused, whatever it holds, so
  neither `out/` nor an earlier revision is written again. So is any directory
  below one that holds a run. A name that `HEAD`
  or the index holds is refused too when the directory is not on disk, as in
  a sparse checkout. The name is checked before a job is submitted or attached
  and again just before the rename, so a commit that takes it during the
  upload wins. The uploaded object then stays in the store with no manifest
  naming it.
- **Trials and scratch runs publish nothing.** A trial
  (`FFT256_PNR_NETLIST`) and a scratch run (`FFT256_PNR_SCRATCH`, which
  `verify.sh` sets for its rerun) keep the gzip form whatever the size, contact
  no store and are refused under `out/` and `revisions/` of any checkout.
  Collecting a route outside the checkout takes `FFT256_PNR_SCRATCH=1`.
  When the stream or the as-built netlist is over the limit as produced, a
  `.gitignore` in the destination keeps that file, and itself, out of `git add`.
  A scratch submission saves its destination in `scratch-output`. Even
  `run.sh --attach` in a fresh shell keeps that stage in scratch mode.
  `postroute/trial.py` refuses a work directory or evidence file there too. It
  resolves the evidence directory once and checks it again before writing.
- **Store access.** Collecting a stream over the limit needs
  `KLT_ARTIFACT_BROKER`. So do the [replays](#replay) of a stored stream;
  regeneration and the custody check do not.
- A summary whose `stream_stored` check says `test_store: true` was published
  to a test store. It is not a revision of this block.
- The as-built netlist of the committed route is 12,028,758 bytes, over the
  same limit. `run.sh` stores the stream only and says so on stderr when the
  as-built netlist is over it too; where the next one is kept is not settled
  here.

### Regeneration

`verify.sh` compares its rerun with the stream the record selects:
`revision.py selected` reads item 2 of `manifests/sky130-dsp-fft.json`, takes
the stream path from that attestation's `provenance.input.path`, and treats
the stream as stored when the item 2 entry carries `artifact_manifest`. The
historical gzip in `out/` plays no part once another stream is selected.

Before submission, `verify.sh` reads the selection from `HEAD`, including
the SHA-256 of the netlist the stream was routed from. It refuses record
files that differ from that commit. With `--submit-only`, the script saves
the selection in the stage's `verification.json`. Verification requires
that file on `--attach`, so submit a new verification job for stages that
predate it. The selection must still match before attaching and again before
comparison. Unrelated commits are fine.

Collection and comparison use the same resolved path for
`$FFT256_PNR_VERIFY_DIR/run`. Redirecting a parent symlink during the run
cannot substitute a previous result.

| Selected stream | Comparison | Input netlist named by | Reads |
|---|---|---|---|
| tracked in Git | geometry digests (`klt stats --geometry-digest`) must be equal; other bytes may differ | `pnr_response.json` beside the stream | the committed stream and response |
| held in the store | the regenerated raw stream must have the SHA-256 and size of the selected manifest entry, so one changed byte fails even when the geometry is equal | `summary.json` and `pnr_response.json` beside the manifest, which must agree | the committed manifest, summary and response only; no store, no broker |

A selection without `artifact_manifest` is accepted only when `HEAD` holds the
attested stream and the file on disk, the block manifest's pin and the
attestation's hash all name those committed bytes. The local copy a stored
revision leaves is ignored by Git, so losing the store reference stops the
verification and does not fall back to geometry. Both `klt stats` reports
must provide a `geometry_digest` of the form `sha256:` followed by 64 hex
digits. A missing or null digest fails verification.

A stored selection is refused unless the block manifest's pin, the
attestation's hash, the one manifest entry named by the attested path and the
summary beside the manifest all agree (a second entry of that name is refused,
whatever it says), and the summary's netlist is the input
the P&R response beside it names.

For either kind, verification is refused before any job is submitted or
attached when the checkout's netlist or the stage's `netlist.v` is not the
netlist the selected stream was routed from. Equal geometry does not make up
for another input: a comment added to the netlist moves no shape.

The stage's `netlist.v` can change after submission, so it does not show what
the job routed. Before either comparison the rerun's `pnr_response.json` must
report a completed route and name the expected netlist's SHA-256 as its
input. The rerun is a scratch collection and leaves the checkout untouched.

A matching regeneration shows that the flow reproduces the bytes the entry
names. It does not show that the store holds them: that takes a store-backed
`klt artifact verify` ([Custody](#custody)), which the collector does not run or
record.

### Custody

Custody is the claim that the store holds the selected stream. It rests on four
committed files that name one SHA-256: the block manifest's item 2 entry, a
passing item 2 attestation, the artifact manifest, and the JSON report of
`klt artifact verify MANIFEST` run against the store. That report must have
`mode: "store"` and one `ok` row with the entry's name, URI, size and SHA-256. Its
status and counts must follow from its rows; rows of other entries may have
failed. The attestation must hold all three stream checks, passed.

`layout/revision.py custody` checks this from `HEAD` and contacts nothing. It
refuses missing or untracked files, a failed attestation, a row for another
entry or digest, and a report from `--local` or a klt test store. A matching
`summary.json`, a byte-identical rebuild (`verify.sh`) or a public copy does not
establish custody. CI runs the check through
[`manifests/check.py`](../manifests/check.py), and a grader that supports
store-held layouts applies the same rule
([`manifests/README.md`](../manifests/README.md#a-stream-in-the-artifact-store)).

### Replay

Every script that reads the routed stream reads the one item 2 selects:

| Command | Selected stream held in the store | Report of a revision |
|---|---|---|
| `layout/attest.sh` | fetched; **needs store access** | none; checks the item 2 attestation |
| `layout/drc.sh`, `layout/drc.sh --check` | fetched; **needs store access** | `drc-report.json` |
| `lvs/run.sh`, `lvs/run.sh --check` | fetched; **needs store access** | `fft256_stream.lvs.report.json.gz` |
| `erc/run.sh`, `erc/run.sh --check` | fetched; **needs store access** | `fft256_stream.erc.report.json.gz` |
| `layout/postroute/postroute.py` | fetched; **needs store access** | `postroute-evidence.json` |
| `layout/postroute/smoke.py`, `erc/run.sh --generate-spec` | not read | `postroute-smoke.json`; none |
| `layout/verify.sh`, `layout/revision.py custody`, `manifests/check.py` | not read | none |

Store access means `klt` on `PATH` and `KLT_ARTIFACT_BROKER`. Each fetch is
`klt artifact get MANIFEST#NAME`, whose output is hashed once more and moved to
the stream's own path, where Git ignores it. It runs every time, over any copy
left there. If the store refuses, or the object is missing or corrupt, the
command stops before its check starts. It does not use the old copy or the
historical gzip.

Each script reads the selection once, when it starts, and stops if the record has
moved to another stream before the check runs or before its report is published.
A report is published, and `--check` accepts one, only if the input hashes it
records are those of the selected stream (for LVS, of the as-built netlist beside
it too). A fetch refuses a stream path redirected by a symbolic link.

A tracked stream needs no store. `revision.py` compares it with `HEAD` and the
record's pins first. The historical route, `out/fft256_stream.gds.gz`, keeps its
reports and requests where they are. Any other route's reports go beside its stream, as do the DRC and LVS
requests `revision.py request` derives from the committed ones, so no earlier
report is overwritten. Like `verify.sh`, these scripts read the selection from
`HEAD`: commit the block manifest and attestation first.

- **DRC size limit.** The batch client uploads Git-tracked files only, so
  `drc.sh` gives it a throwaway repository with the stream and the other inputs.
  klt refuses an upload over 64 MiB uncompressed, which a stream the size of the
  committed route (139 MB raw) exceeds. For one that large, publish the
  uncompressed stream first (below) and set `FFT256_DRC_STREAM_URL` to its
  download URL. The request then names that URL and the selection's SHA-256, and
  the runner downloads the stream and hashes it before DRC starts
  ([klayout-tools#12363](https://github.com/2AMLogic/klayout-tools/issues/12363)).
  This form uses the 0.10.18 client. Without the URL, `drc.sh` stops before
  submitting. Only the packaging has been tried, offline: no job has run from a URL.
- **As-built netlist.** LVS and the post-route checks need the one beside the
  stream, and `postroute.py` and CI need it committed. Where one over 5 MB is
  kept is still open.
- `postroute/equiv.py` is not a stream check. It proves the route in `out/`,
  pinned by hash, whatever is selected.

### Public download

This repository is public and the artifact store is not. The first change that
selects a stored stream must therefore also publish that stream:

1. Attach it to a GitHub release of this repository, compressed if useful. A
   stream over 64 MiB also needs an uncompressed asset, which DRC reads. The
   release packaging is issue #370; use it rather than a second packer.
2. State the SHA-256 of the **uncompressed** stream with the asset. Download the
   published asset, decompress it, and check that its SHA-256 and size are those
   of the entry in `artifacts.manifest.json`.
3. Link the asset from the root [`README.md`](../README.md).
4. Make any preview image of that layout from the asset.

Publication and custody are separate. The asset is not evidence that the store
holds the stream, and a store verification does not show that the public can
download it. Nothing has been published yet, because no stored stream is
selected.

## Synthesized-to-routed logic equivalence

All 42 proof groups returned `equivalent` for the synthesis input named by
`pnr_request.json` and the committed `out/fft256_stream.asbuilt.v`. Given
the same primary inputs and matching register values at a clock edge, the two
netlists produce the same outputs and the same next register values. The
proof uses the zero-delay Boolean cell functions at `tt_025C_1v80`.
[Group verdicts, netlist hashes and tool versions](postroute/equiv.json)

| Obligation | Proven | Total |
|---|---:|---:|
| Matched registers with all input pins and clock accounted for | 26,047 | 26,047 |
| Data inputs (`D`) | 26,047 | 26,047 |
| Enable inputs (`DE`) | 26,028 | 26,028 |
| Register clocks reaching the top-level `clk` with the same polarity | 26,047 | 26,047 |
| Top-level output bits | 36 | 36 |

Yosys flattens the synthesized hierarchy with `/` as the separator. Port
connections and wire assignments give aliases of the same wire bit a common
ID *within* each netlist. The script pairs two Q bits only when their names
or aliases identify each other uniquely and their Liberty cell types match.
For example, the synthesized `u_core/u_s1/o_im[13]` and `u_core/s1_im[13]`
share a bit ID. The latter name identifies a routed Q. All 26,047 pairs
matched, with zero unmatched on either side. The inventory gives both
instances, their Q names, their input pins, the proof group and the clock
buffer count. [Register inventory (gzipped TSV)](postroute/equiv-registers.tsv.gz)

Each matched Q and each primary input bit becomes one shared, unconstrained
input to the two cones. The script follows every other signal back through
its driving gates. The antenna diodes have input-only Liberty pins.
The 36 register groups each cover up to 1,024 registers
from one synthesized instance, sorted by their common Q name. Six more
groups cover the output ports. For each group, KLT compares a vector of zeros
with the bitwise XOR of the two endpoint vectors. Its `yosys-sequential`
engine simplifies common logic across the two combinational cones before
proving each difference bit zero. A register earns coverage only when the
whole group proves and its clock trace reaches `clk` on both sides. Every
synthesized clock pin connects directly, and every routed clock path traverses
seven `sky130_fd_sc_hd__buf_4` cells whose Liberty function is `X = A`.

The negative control replaces `and2_1` with `or2_1` at instance `_28_` in a
copy of the full routed netlist and re-extracts the `output-out_valid` group.
KLT returned `counterexample`. With `core_valid=1` and `in_valid=0`, the
original AND drives `out_valid=0` and the changed OR drives it high. Icarus
confirmed the difference.

Run from the repository root with Yosys and Icarus on PATH and the pinned
sky130A revision under `PDK_ROOT` (default `~/.ciel`). Give each run a new
work directory. The script runs one proof at a time with a 120-second limit
per KLT proof stage. It first copies both netlists and the Liberty file into
`inputs/` in that directory and checks the copies against the pinned SHA-256
values. The flattening, the proofs and the mutant read only those copies.

```sh
uv venv .klt/equiv-tools
uv pip install --python .klt/equiv-tools/bin/python klayout-tools==0.10.15
export PATH="$PWD/.klt/equiv-tools/bin:$PATH"
python3 layout/postroute/equiv.py .klt/route-equiv
gzip -dc layout/postroute/equiv-registers.tsv.gz | cmp - .klt/route-equiv/registers.tsv
```

The work directory contains the Yosys flatten scripts, `registers.tsv` and
`evidence.json`. Each group directory contains the two extracted cones, the
comparison circuit, the KLT request and its full report. Array index `j` in
`ports.json` identifies the signal on input `i[j]` or the endpoint on output
`o[j]`. To replay the recorded counterexample after generating the requests,
run the following command. KLT exits 3 when it finds the difference.

```sh
(cd .klt/route-equiv/output-out_valid-mutant && klt equiv request.json --timeout-s 120 --format json)
```

## Extracted parasitics and SDF

The committed route carries no DEF, so extraction starts from a rerun of the
same request whose stream and as-built netlist are shown identical to the
committed ones.

```sh
# A scratch run, outside the checkout. The stage remembers both settings.
FFT256_PNR_SCRATCH=1 FFT256_PNR_OUT="$(mktemp -d)/run" layout/run.sh --submit-only   # prints $STAGE
layout/run.sh --attach "$STAGE"
layout/postroute/postroute.py "$STAGE" "$WORK"      # SPEF, three STA runs, three SDFs
layout/postroute/smoke.py "$WORK" --corner tt_025C_1v80 --cycles 16
```

`$WORK` is any scratch directory. [`postroute.py`](postroute/postroute.py)
refuses a rerun whose GDS geometry digest or as-built netlist SHA-256 differs
from those of the selected route (and first requires the three `layout/out` files to be
the blobs at `HEAD`; a [stored revision's](#replay) stream is fetched and verified instead), extracts `$STAGE/.klt/place-and-route/fft256_stream.def`
with OpenRCX, then for each corner links the **committed** as-built netlist,
reads the SPEF, times it and writes `fft256_stream.<corner>.sdf`. Its record is
[`postroute/evidence.json`](postroute/evidence.json): identities, input hashes,
tool versions, coverage, slacks and the SPEF and SDF hashes. It is replaced
only when coverage is complete. The SPEF (109 MB)
and the SDFs (51 MB each) stay outside Git. Their `DATE` header line is pinned
to 1970-01-01, and a second run from the same rerun reproduced all four hashes.

**Basis.** 20 ns `clk`, propagated through the routed clock tree, no I/O
delays (the request's constraints). Parasitics are the sky130A PDK's
`rules.openrcx.sky130A.nom.calibre` at the pinned revision: the **nominal**
interconnect corner is paired with all three Liberty corners, so no min/max RC
variation is covered. Extraction and STA ran on the host's OpenROAD
`26Q3-1510`; the route ran on the runner's `26Q4-1310`.

**Coverage.** The linked design has 64,562 nets. 281 drive nothing (a driver
and no load) and are excluded; none is a supply net (the netlist has none),
pinless or undriven. All 64,281 eligible nets have a `*D_NET` with nonzero
capacitance in the SPEF, and the SPEF has no net the design lacks. OpenSTA's
`report_parasitic_annotation` separately lists 3,468 unannotated driver pins
and 0 partially annotated ones; each listed pin is an instance output that is
unconnected or on one of the loadless nets (clock-load cells and unused tie
outputs among them).

**Timing.** Worst slack in ns, extracted beside the run's
global-routing estimate:

| Liberty corner | Setup, extracted | Setup, estimate | Hold, extracted | Hold, estimate |
|---|---|---|---|---|
| `ss_100C_1v60` | −19.98 (TNS −1,750.15) | −16.62 | +0.488 | +0.844 |
| `tt_025C_1v80` | −0.28 (TNS −0.28) | +1.46 | +0.210 | +0.402 |
| `ff_n40C_1v95` | +7.85 | +8.92 | +0.120 | +0.243 |

The extracted parasitics miss 20 ns at `tt_025C_1v80` as well as at the slow
corner; the estimate met it there. These are measurements of one route with
nominal RC, not a closure claim, and timing closure is separate work.

**SDF smoke.** [`smoke.py`](postroute/smoke.py) runs
[`tb_sdf_smoke.v`](postroute/tb_sdf_smoke.v) on the as-built netlist with one
corner's SDF through `klt functional-verification` (Icarus 13,
`-gspecify -ginterconnect`) and records
[`postroute/smoke.json`](postroute/smoke.json). It shows that annotation
happens (`ocnt[0]` settles 2.712 ns after its clock edge at
`tt_025C_1v80`, although the cell models' own delays are zero), that 16 samples are accepted and that no instance or pin
goes unmatched. It compares no data and is not the timed functional suite,
which with the item 7 citation follows #159.

**`klt` grades this run as failed, and the annotation is partial.** Icarus
reports `Could not find intermodpath` for 118 net delays: 103 from input port
bits with more than one load, 15 from two internal bus bits. Those arcs
simulate with no delay. `klt` also drops 25,307 all-zero internal-bus arcs, and
Icarus applies no `TIMINGCHECK` entry, so no setup or hold check is exercised.
`smoke.py` tolerates exactly the rejected class and fails on any other
diagnostic in the build log or transcript, or if `klt`'s refusal counts a
different number of diagnostics than those logs hold. It also fails on a `klt`
report whose status is not a pass, and, because a refusal replaces that report,
on any `vvp` exit status but 0, which it records itself through a wrapper on
`klt`'s `PATH`. **The committed `smoke.json` predates the exit-status check**, so
it does not show that its simulator run exited 0. A timed functional suite has to resolve those arcs first. Icarus
also looks names up linearly in the flat 68,207-instance scope, so annotation
takes most of the 30-minute run. `smoke.py` writes the record only from a run it
launched itself. The committed one was rebuilt from a finished run by an earlier
`--collect` mode, since removed because it could not show what had been compiled.

## Committed evidence

| File | Size | SHA-256 |
|---|---|---|
| `out/fft256_stream.gds.gz` | 17,177,797 bytes | `d886470a15d2c0b5a92dba3dc6060663a90b11dcc581291dc65443bce777e1bf` |
| `out/fft256_stream.asbuilt.v` | 12,028,758 bytes | `7428a7b04394185afd914097231deda68cd7ef221621d258deaf3d3117b32718` |
| `out/pnr_response.json` | 36,378 bytes | `e1426605da9b9c550434d018118fe8c3102275211202a90f0be17659b8ef0686` |

The stream as the runner wrote it (before `gzip -n`) hashes to
`de9c2715c31a4142364cf124af09dbe328629d15564928399c8ace089ac6b908`; its
geometry digest, the timestamp-independent `klt stats --geometry-digest`
value, is `sha256:e2dc9a4642dfb8ebfb374a8f3a96e0b239f3da44156d09b5095be7299d7b21f5`.
It is the digest the item-2 attestation's regeneration claim names and the
one `verify.sh` compares.

**Reproducibility, 2026-12-27.** `layout/verify.sh --submit-only`, then
`--attach`, ran the same request a second time as batch job
`klt-par-3fb44c2c5271` (another `m6i.4xlarge`, 3,099 s, `threads: 16`,
`status: ok`, zero routing DRC violations). The regenerated stream is
byte-identical to the committed one, `fft256_stream.gds.gz` included
(`sha256:d886470a…` for both, so `gzip -n` of a timestamp-free GDS is itself
reproducible), its geometry digest is the same `sha256:e2dc9a46…`, and
`fft256_stream.asbuilt.v` is byte-identical (`sha256:7428a7b0…`) as well. The
two `pnr_response.json` files differ only in run-scoped bookkeeping: the
engine-log invocation ids and generated-Tcl hashes, the job id and the
elapsed seconds; every verdict-bearing field is equal.

`out/fft256_stream.asbuilt.v` is OpenROAD's `write_verilog` of the routed
design: one flat module `fft256_stream` with 68,207 instances against the
synthesis netlist's 60,715 in 19 modules: 757 antenna diodes, the CTS
buffers on 4,344 clock nets and every `repair_design`/`repair_timing` resize
included.
It is the reference a golden LVS run should use (#19), not the pre-CTS
synthesis netlist.

## Deck DRC

Item 3 cites [`drc-report.json`](drc-report.json), the `klt drc` report of
the committed stream against the sky130A PDK's own deck at the pinned
revision. `drc.sh` ran [`drc-request.json`](drc-request.json) on the batch
fleet as job `klt-drc-9c22096f75aa` (2,098 s on an `m6i.4xlarge` Spot
instance): **`status: clean`, 0 violations over the deck's 145 rule
categories**, the negative control flagged first (`m1.1: 1`, `m1.2: 1`),
the deck pinned by content hash. The report is committed as
`drc-report.json`; `layout/drc.sh --check` re-hashes its inputs. `drc.sh`
runs the klt client that submitted the job, pinned by commit
(`0.10.14.dev156+g850f437d96a1`) and fetched with `uvx`; the released 0.10.0
client rejects the request's `omit_deck_output` and `portable_paths` fields.

**Engine.** `--engine klayout`, the PDK-native deck, not the curated
`--deck sky130` rule table. The curated engine flattens every rule against
the whole top cell and does not finish a stream this size: klt's own
measurement (`docs/cli/drc.md`, "Large layouts") stopped it at 51 minutes
on a 105 k-placement macro with 1.1 M top-level shapes, while this stream
has 1,293,388 top-level instances, 813,393 top-level shapes and 22.1 M
flattened polygons, and the batch profile's whole-job ceiling is 3,600 s.
klt's guidance above roughly 50 k top-level placements is the native deck,
which runs `deep` (hierarchical).

**Deck.** `sky130A.lydrc`, `sha256:81cf4f99…`, the deck `--pdk sky130A`
resolves by default, at open_pdks `f6eeac7d…` on the runner as on this
host. Its section switches are hard-coded in the script: `BEOL = true`,
`OFFGRID = true`, `FEOL = false`. The request asserts the hash
(`expect_deck_hash`), so a PDK bump on the runner fails the job instead of
silently re-scoring the stream. The run's toolchain, from the report's
`provenance`: klt 0.10.0 on the runner, KLayout 0.30.12 there (`klt_version_mismatch: true` against the 0.30.13 that build was tested with), sky130A at the pinned revision.

The FEOL section is off because of the runner, not a choice: its klt is
0.10.0, which predates `--deck-var feol=true` selecting the sibling
`sky130A_mr.drc`, so job `klt-drc-0bbedbd71cca` ran `sky130A.lydrc` for 30
minutes and then failed its own deck pin (expected `caf4a6b0…`, the sibling
on this host; got `81cf4f99…`). The sibling reaches a batch job only as a
git-tracked `deck_file`, that is vendored, and it is GPLv3: a licence
decision this repo has not taken. Two earlier jobs did not finish for
other reasons: `klt-drc-944f8a0518c1` hit the deck's default 300 s
subprocess budget (the request now sets `timeout_s: 3300`), and
`klt-drc-1903c944bfed` lost its Spot instance.

The FEOL gap touches nothing the block drew. The top cell's own
shapes are all on `li1`, `met1`-`met5` and pin or boundary layers (0 FEOL
shapes, counted with the `klayout` module); every `poly`, `diff`, `tap`,
`licon1`, `nsdm`, `psdm`, `npc` and `hvtp` polygon in the flattened stream
is inside a `sky130_fd_sc_hd` cell, the only non-via master. The deck's
OFFGRID and angle rules do run on those layers.

**Coverage, as the T1 checklist asks.** Quoted from the report:
`coverage.layers_in_stream_without_rules: []`,
`coverage.rules_skipped: []`, `coverage.deck_scope: []`. For the
`klayout` engine those three are a fixed shape, not a measurement: klt
writes empty lists for every `--engine klayout` run because it has no
execution instrumentation for a PDK-native deck (`drc.md`, "Coverage").
The scope this `clean` was measured inside is therefore stated here and
checked another way: it is the 145 rule categories `sky130A.lydrc` declares
on an empty layout ([`drc-rule-categories.txt`](drc-rule-categories.txt),
`klt drc --list-rule-categories`, non-circular), and the report's
`coverage_assertion.satisfied: true` says the deck declared exactly that
set on this stream, no category missing or unexpected. Without that
assertion a zero-finding native run is `coverage_unknown`, never `clean`.
`coverage.rules_checked` lists all 145.

**Layers the deck does not read.** The empty
`layers_in_stream_without_rules` above does not mean every drawn layer is
read. Five layer/datatype pairs with geometry in the routed hierarchy are named
by no `input`/`polygons` selector in `sky130A.lydrc`, so nothing on them was
checked (names from the PDK's `sky130A.lyp`):

| Pair | Name | Purpose | Where |
|---|---|---|---|
| `235/4` | `prBoundary.boundary` | die boundary | the top cell |
| `236/0` | `boundary` | cell boundary | standard cells |
| `64/16` | `nwell.pin` | pin marker | standard cells |
| `122/16` | `pwell.pin` | pin marker | standard cells |
| `66/15` | `poly.short` | marks poly as a short, for extraction | `sky130_fd_sc_hd__conb_1` |

[`drc-uncovered-layers.py`](drc-uncovered-layers.py) reproduces the list from
the deck and the committed stream (it needs the `klayout` module). It counts
geometry, not text labels, and a pair that the deck does select is not thereby
the subject of a rule; the rules are the 145 categories.

```console
python3 layout/drc-uncovered-layers.py \
    "$PDK_ROOT/sky130A/libs.tech/klayout/drc/sky130A.lydrc" \
    layout/out/fft256_stream.gds.gz fft256_stream
```

**Negative control.** [`drc-negctl.gds`](drc-negctl.gds), written by
[`drc-negctl.py`](drc-negctl.py) without a timestamp so it re-generates
byte-identically (`sha256:1389ac06…`), ran first under the same deck and
options: `negative_control.status: passed`, one `m1.1` (a 0.10 µm met1
wire) and one `m1.2` (two wires 0.10 µm apart), the two categories the
request requires of it.

**Freshness.** `layout/drc.sh --check` re-hashes the stream and the deck
the report names and compares them with `provenance.input.content_hash`
(`sha256:d886470a…`, the item-2 stream) and `provenance.deck.content_hash`:
`status: match`. The manifest pins item 3 to the same stream hash and
declares the three coverage fields, `signoff.yml` fails when the report's
input hash is not the committed stream's, and `require_coverage_disclosure` makes
`klt signoff` grade the declaration against the report. One field is
weaker than the other items': `file` is `{"path": null, "scope": "external"}`
on every batch report (the runner's tree is not a checkout), so the
grader's `input_verified` is `null` for item 3 and the hash is checked by
`signoff.yml` and `drc.sh --check` instead.

**Not claimed.** The deck has no density rule and the flow inserts no metal
fill, so density is unchecked, not clean. Antenna is unchecked here too;
the 73 antenna violations the P&R response reports remain
([`antenna/`](antenna/README.md) lists them and records a trial route that
leaves 1, not adopted). LVS is #19 and power #20.

## What the 2026-12-27 batch run showed

One `heavy`-image job on an `m6i.4xlarge` Spot instance (16 vCPU, 8 physical
cores), `threads: 16`, OpenROAD's own elapsed times from the engine logs.

| Stage | Result |
|---|---|
| Job | 3,011 s wall, from launch at 03:19:31Z to `done` with exit 0 at 04:10Z. |
| Floorplan, placement, CTS | Not timed separately by the response; with netlist read, global route, the three-corner STA, the DEF/GDS writes and the two detailed-route passes below, they fit in the 3,011 s. |
| Global route | Zero overflow on every layer; 17.2% average usage, 29.2% at the busiest (`met2`). |
| Detailed route, pass 1 | 9 optimization iterations, 119,986 → 59,732 → 52,701 → 7,067 → 654 → 90 → 15 → 10 → 10 → 0 violations. 23 min 08 s elapsed, 5 h 33 min CPU, 5.7 GB peak. 4.62 mm of wire, 622,544 vias. |
| Antenna repair | 390 antenna violations found, 757 diodes inserted, 390 nets rerouted. |
| Detailed route, pass 2 | 9 iterations, 48,992 → 12,797 → 10,518 → 1,842 → 89 → 19 → 10 → 10 → 0 violations. 9 min 33 s elapsed, 2 h 02 min CPU. |
| End of route | `route_drc_violation_count: 0`; 59,937 signal nets, 0 unrouted; 73 antenna net violations (92 pin violations) remain after repair. 375,558 fillers, 51,333 tapcells, 495,098 placed components in all; 31.2% utilized on the 1,982.66 µm die. |

The response's post-route STA sweep, against the 20 ns clock, at the
request's `pdk.sweep_corners`. These are estimates: the sweep times
`estimate_parasitics -global_routing`, not parasitics extracted from the
routed wires (those are [below](#extracted-parasitics-and-sdf)):

| Corner | Worst setup slack | Worst hold slack | Max-transition / max-capacitance violations |
|---|---|---|---|
| `ff_n40C_1v95` | +8.92 ns | +0.24 ns | 0 / 0 |
| `tt_025C_1v80` | +1.46 ns | +0.40 ns | 0 / 0 |
| `ss_100C_1v60` | −16.62 ns (TNS −1,206.88 ns) | +0.84 ns | 5,046 / 318 |

The slow corner misses the 50 MHz target, as the pre-route STA in
[`timing/`](../timing/README.md) already did, and carries the transition and
capacitance violations. These are measurements from one route, not a
timing-closure claim; which paths limit the slow corner is
[`timing/probe-paths.sh`](../timing/probe-paths.sh)'s question, not this
flow's.
`min_area_repair` is `clean`; the ASAP7-only merge passes (`via_pad_trim`,
`power_stack_repair`, `m4_grid_repair`) are `skipped` for sky130A.

The route's difficulty did not change between the two runs, only its wall
time: pass 1 opens with 119,986 violations against the two-thread run's
115,867 after its iteration 0 (a different OpenROAD build). At sixteen
threads that pass's first four iterations, the ones that clear the bulk,
took 4 to 6 minutes each where the two-thread run's first took 43, and its
last five took 2 min 25 s together. The job used 42% of the `heavy` ceiling.

## What the 2026-12-06 local run showed

Timings are wall-clock on a shared, fully loaded 16-vCPU worker, with
`threads: 2`; kept for the comparison above.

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

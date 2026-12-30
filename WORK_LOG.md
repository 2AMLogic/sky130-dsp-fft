# Work Log

Chronological record of merged PRs and closed issues, newest first.
Maintained by the Guide triage role.

## Archives

- [2026-10](work_log/WORK_LOG_2026-10.md)

## Entries

### 2026-12-30

- **PR #357**: layout: prove equivalence on verified snapshots of the pinned inputs (#351)
- **Issue #351** (closed): Prove the routed FFT netlist matches the synthesized netlist, module by module
- **PR #354**: layout: trial-route the pipeline=4 netlist and compare extracted timing (#349)
- **Issue #349** (closed): Route the pipelined FFT netlist as a trial and compare extracted timing

### 2026-12-29

- **PR #356**: layout: list the 73 antenna violations; a four-pass repair trial leaves 1 (not adopted)
- **Issue #350** (closed): Clear the remaining 73 antenna violations in the FFT route
- **PR #352**: chore(loom): resync installed Loom to v0.20.203
- **PR #344**: layout: extracted parasitics, three-corner timing and SDF from the FFT route
- **Issue #342** (closed): Produce parasitics, three-corner timing and SDF from the FFT route (first step of item 7)
- **PR #347**: chore(loom): resync installed Loom to v0.20.200
- **PR #346**: chore(loom): resync installed Loom to v0.20.199
- **PR #345**: timing: record pre-placement repair retry with klt 0.10.14
- **Issue #343** (closed): Retry pre-placement repair on the 20 ns FFT netlist with klt 0.10.14

### 2026-12-28

- **PR #338**: feat(erc): klt erc supply spec and report for the routed FFT, cite item 11 (#20)
- **PR #336**: feat(lvs): match the routed FFT against its as-built netlist and cite item 4 (#19)
- **Issue #20** (closed): T1 item 11 (power delivery): klt erc supply spec and PDN evidence for the routed FFT
- **Issue #19** (closed): T1 item 4 (LVS clean): klt lvs of the routed FFT vs the gate-level netlist

### 2026-12-27

- **PR #337**: chore(loom): resync installed Loom to v0.20.192
- **PR #335**: feat(layout): deck DRC of the routed FFT stream; cite T1 item 3
- **Issue #18** (closed): T1 item 3 (DRC clean): klt drc on the routed FFT GDS with coverage disclosed
- **PR #333**: feat(layout): route the 256-point FFT on the batch fleet, commit the stream, cite item 2
- **Issue #17** (closed): T1 item 2 (layout): klt place-and-route flow and routed GDS for the FFT

### 2026-12-26

- **PR #331**: chore(loom): resync installed Loom to v0.20.187
- **PR #330**: chore(loom): resync installed Loom to v0.20.186

### 2026-12-25

- **PR #327**: chore(loom): resync installed Loom to v0.20.184
- **PR #328**: feat(rtl): register the butterfly-stage controls at pipeline=4
- **PR #326**: sim: remove --verify-sqnr mode, keep the independent SQNR check as a test
- **Issue #321** (closed): Generator: register the butterfly-stage phase controls that still miss 20 ns with pipeline=3
- **Issue #313** (closed): Remove the --verify-sqnr mode from sim/characterization.py and keep the independent SQNR check as a test
- **PR #324**: Record model SQNR and bit-exact RTL evidence for 64-point, 12-bit and 18-bit configurations
- **PR #325**: docs(timing): preplacement_repair trial on the 20 ns netlist (equivalence inconclusive)
- **Issue #322** (closed): Record model SQNR and bit-exact RTL evidence for the 64-point, 12-bit and 18-bit configurations
- **Issue #320** (closed): Measure klt synthesize preplacement_repair on the 20 ns netlist's enable and reorder-data nets

### 2026-12-24

- **PR #318**: refactor(sim): drop write-only dataclass fields from characterization
- **PR #315**: chore(loom): resync installed Loom to v0.20.176
- **PR #314**: Bump Repo Skills 0.29.20 -> 0.29.29
- **Issue #317** (closed): Remove seven write-only dataclass fields from sim/characterization.py

### 2026-12-22

- **PR #310**: chore(loom): resync installed Loom to v0.20.165
- **PR #308**: chore(loom): resync installed Loom to v0.20.164

### 2026-12-21

- **PR #307**: docs: refresh the roadmap to 2026-12-21

### 2026-12-19

- **PR #304**: chore(signoff): grade with klt 0.10.0 and waive the item 6 row
- **Issue #275** (closed): Item 6: committed not-applicable statement for the digital rows (hash-bound, one-to-one cover)

### 2026-12-17

- **PR #302**: Bump Repo Skills 0.26.1 -> 0.29.20

### 2026-12-16

- **PR #301**: chore(loom): resync installed Loom to v0.20.144

### 2026-12-13

- **PR #294**: chore(loom): resync installed Loom to v0.20.125
- **PR #297**: feat(sim): add reproducible FFT characterization table generator
- **Issue #296** (closed): T1 item 8 — reproduce per-configuration FFT accuracy and overflow coverage

### 2026-12-11

- **PR #293**: feat(rtl): split twiddle accumulators across enabled clocks
- **Issue #288** (closed): rtl/gen: with pipeline=2 the multiplier's accumulator add still misses 20 ns at ss_100C_1v60 (datapath −9.826 ns); registers cannot split a carry chain

### 2026-12-10

- **PR #291**: docs(verification): record pipeline coverage and refresh item 10 evidence
- **PR #289**: feat(rtl): add pipeline=2, the registered twiddle multiplier path
- **PR #287**: feat(timing): add the clock-constrained netlist with 16-corner pre-route STA and a measured disposition of the miss
- **PR #285**: docs: record the 0006 growth schedule ratification in spec/README.md
- **PR #282**: docs: state the selected growth schedule; supersede item-10 pair -24
- **Issue #290** (closed): verification/README.md: the fft-bench and gen-exact rows predate pipeline=2 (523/eight configurations, now two runs and fourteen)
- **Issue #286** (closed): rtl/gen: pipeline cannot register the twiddle ROM to complex multiplier path; the deepest legal pipelining misses 20 ns at ss_100C_1v60 (−17.532 ns, −9.438 ns with complex_mult=4mult)
- **Issue #284** (closed): Record the decision 0006 ratification in spec/README.md: README.md is the only surface claiming it
- **Issue #269** (closed): README.md and sim/README.md still call the FFT growth schedule an open target after the 0006 ruling
- **Issue #165** (closed): Timing closure: pre-route STA shows setup slack deeply negative at every corner on the placeholder-schedule netlist (clock-constrained re-synthesis follow-up to #158)
- **PR #281**: feat(layout): add low-utilization klt place-and-route request and flow
- **PR #266**: docs: mark the 0006 growth schedule as selected in spec, ROADMAP and decision record
- **Issue #163** (closed): Post-ruling follow-up to 0006: update the spec growth-schedule row (or land the runner-up swap if ruled otherwise)

### 2026-12-08

- **PR #279**: chore(spec): gate signoff CI on projection tests; note item 6 blocker
- **PR #278**: docs(params): re-head fft256 params after 0006 ruling; supersede evidence records
- **PR #277**: feat(spec): hash-bound not_applicable statement for T1 item 6 (digital)
- **Issue #276** (closed): Re-head fft256.params / fft256.candidate.params after 0006 ruling (regeneration + record supersession)
- **PR #273**: chore(loom): resync installed Loom to v0.20.112

### 2026-12-07

- **PR #272**: chore(loom): resync installed Loom to v0.20.108
- **PR #270**: chore(verification): read the klt fv bench pins from requirements.txt
- **Issue #267** (closed): Read functional-verification Python pins from verification/requirements.txt

- **PR #268**: chore(loom): resync installed Loom to v0.20.103
- **PR #256**: refactor: share the stage header, delay line and tail between templates
- **PR #263**: docs: trim the restated supersession chain from manifests/README.md
- **PR #262**: fix: point npm test at make all and drop the duplicate check:all
- **PR #258**: chore(loom): resync installed Loom to v0.20.101
- **PR #259**: chore(gitignore): remove analog-template ignore rules for trees this repo never had
- **Issue #254** (closed): Share the duplicated stage header, delay line and output register in the RTL emitter
- **Issue #261** (closed): Remove the restated attestation supersession history from manifests/README.md: every inventory already carries its own chain
- **Issue #260** (closed): Remove package.json's hand-copied test target list: it drifted twice and now skips the lint and gen-exact/gen-unit targets CI runs
- **Issue #257** (closed): Remove the analog-template ignore rules in .gitignore: they describe a sim harness and flow tree this repo never had
- **Issue #252** (closed): Remove the hardcoded attestation pairs from signoff.yml: derive them from the block manifest so a supersession stops forcing an item-10 supersession
- **Issue #241** (closed): Top-level README.md claims a whole-spec ratification that PR #191's key reviews did not make
- **PR #253**: refactor: derive signoff re-attest pair paths from the manifest
- **PR #255**: docs: narrow the README spec status and supersede item-10 attestation

### 2026-12-05

- **PR #248**: chore(loom): resync installed Loom to v0.20.92

### 2026-12-03

- **PR #240**: docs: narrow the spec index's spec.md entry to the reviews it cites
- **Issue #237** (closed): Narrow the spec.md ratification claim in spec/README.md to what #191's reviews covered
- **PR #166**: timing: add pre-route klt sta evidence at the signoff and all 16 sky130 corners
- **Issue #158** (closed): Pre-route multi-corner klt sta on the committed gate-level netlist at the three signoff corners (toward T1 item 5)
- **PR #217**: docs: record the operator ratification of spec.md and decision 0007 in the spec index
- **Issue #215** (closed): Record status: decision 0007 was ratified by operator on 2026-11-30 (PR #191); file still reads proposed
- **Issue #230** (closed): Track the upstream fix for Loom’s post-merge test rewriting the enclosing Git remote

### 2026-12-02

- **Issue #196** (closed): Remove superseded item-1/9/10 attestation and inventory pairs (50 files) from manifests/
- **PR #223**: refactor(verification): share Icarus compile/run helper in gen-exact
- **PR #222**: docs: mark the README spec ratified and supersede item-10 attestation
- **Issue #221** (closed): Retire schedule_sweep.score_frames and share all-sets evaluation across schedule_sweep and model_sizes
- **Issue #219** (closed): Share Icarus compilation and sample capture in the bit-exact generator tests
- **Issue #216** (closed): Top-level README.md still says the spec is not ratified after the 2026-11-30 operator ratification (PR #191)

### 2026-11-30

- **PR #191**: spec: cite committed FFT256 synthesis report in the Storage row
- **Issue #179** (closed): Cite the committed FFT256 synthesis report in the Storage row
- **PR #209**: chore(loom): resync installed Loom to v0.20.59

### 2026-11-29

- **PR #206**: chore: resync installed Loom surfaces

### 2026-11-26

- **PR #204**: verification: make the FFT256 smoke regen check read-only
- **Issue #203** (closed): Reuse the read-only RTL comparison in the FFT256 smoke check

### 2026-11-24

- **PR #200**: refactor: share the complex-multiply arithmetic core between cmul templates
- **Issue #197** (closed): Share the duplicated complex-multiply arithmetic in the RTL emitter
- **PR #193**: fix: ignore .loom/account-ranking.* daemon state in .gitignore
- **Issue #192** (closed): gitignore misses .loom/account-ranking.* daemon runtime state, tripping check-main-clean
- **PR #190**: test: collect sim/test_records and sim/test_model_sizes under unittest
- **Issue #188** (closed): Collapse the remaining two copy-pasted sim/ test runners (test_records, test_model_sizes) onto unittest
- **PR #187**: test: assert flow_tools probes cover every toolchain.json pin
- **Issue #185** (closed): verification: no automated regression test asserts that check-tools covers every toolchain.json pin
- **PR #183**: fix: enforce every toolchain pin in check-tools via per-tool probes
- **Issue #180** (closed): verification: the toolchain.json yosys pin is no longer enforced by check-tools, and two docs still say it is
- **PR #178**: verification: drop the Yosys leg from smoke-fft256, check no-macro on the committed synth report
- **Issue #71** (closed): Remove the hand-rolled Yosys leg of smoke-fft256: it duplicates the klt synthesize flow

### 2026-11-23

- **PR #176**: signoff: supersede item 10 as -15, refresh gen-exact docs and T1 citations
- **Issue #170** (closed): Refresh gen-exact and T1 item-1 evidence pointers in verification/README.md and ROADMAP.md
- **PR #168**: feat: emit the model's mid-pipeline stage-width reduction in generated FFT RTL
- **Issue #162** (closed): Implement bit-exact stage-width reduction in generated FFT RTL

### 2026-11-22

- **PR #172**: verification: run the bit-exact FFT bench through klt functional-verification (RTL + negative control; gate-level request committed, report pending under #159)

### 2026-11-21

- **Issue #169** (closed): Tighten two precision claims in decision 0006 before it is ruled on
- **PR #171**: docs: correct 0006 finding 1 to the shared 17..24 schedule and nominal 2^drops factors
- **Issue #160** (closed): Write decision record 0006 (Proposed): select the FFT growth schedule from the committed sweep, with model evidence for the candidate
- **PR #164**: docs: add decision 0006 selecting the FFT growth schedule, with candidate evidence records

### 2026-11-18

- **PR #155**: ci: add merge_group trigger to rtl-ci and signoff workflows
- **Issue #154** (closed): Merge queue: add the merge_group trigger to the required-check workflow(s)

### 2026-11-17

- **PR #152**: signoff: supersede drifted item-9 -5 pair with -6 and item-10 -11 with -12
- **Issue #151** (closed): signoff: item-9 attestation envelope is drifted on main, blocking every PR
- **PR #149**: chore(loom): resync installed Loom to v0.19.1306
- **PR #137**: fix: route the smoke record's SQNR through json_safe and reject non-finite records at the shared writer
- **Issue #135** (closed): verification/test_fft256_smoke.py writes a bare Infinity literal for an exact-match SQNR, bypassing the json_safe convention
- **PR #132**: test(sim): dual drift guard names both red causes and derives the all-ceiling keys
- **Issue #127** (closed): Drift-guard dual test tells a maintainer to fix the probe when the generator is genuinely narrower
- **PR #147**: fix: attest item 9 over the cold_start chain's transitive loads (-5 pair)
- **Issue #129** (closed): T1 item 9's inventory does not hash verification/flow_tools.py, which its cold_start argv loads
- **PR #120**: ci(signoff): gate item-9 testbench attestations; supersede item9 evidence to -4 and item10 to -10
- **Issue #85** (closed): klt signoff --attest 9 is drifted and no CI gate catches it

### 2026-11-16

- **PR #142**: chore(loom): resync installed Loom to v0.19.1302
- **Issue #138** (closed): Decide how BEHIND PRs clear main's strict required-status-checks policy
- **PR #141**: verification: assert gen-unit-negctl's clean copy passes before perturbing it
- **Issue #136** (closed): verification: gen-unit-negctl should assert the clean copy passes before perturbing it
- **PR #130**: ci: gate committed generated RTL against a fresh regen
- **Issue #124** (closed): Run rtl/gen/tests/test_gen.py in CI: nothing gates committed RTL vs fresh regen

### 2026-11-15

- **PR #134**: fix: encode -inf as null in json_safe to match the evidence convention
- **Issue #128** (closed): sim/: json_safe encodes -inf as "-inf", but measurements/README.md states null for it
- **PR #126**: refactor(sim): own the evidence JSON encoding in records.json_safe
- **Issue #116** (closed): sim/: give the evidence JSON-safety helper a public home and refresh records.py's sharer list
- **PR #122**: test: guard the generator's width ceilings against the model's _WIDTH_MAX
- **Issue #113** (closed): No drift guard ties the generator's width bounds to the model's _WIDTH_MAX
- **PR #121**: fix: raise when a sweep kind mixes scalar seed with seeds
- **PR #119**: verify(smoke): append live fft256 smoke record, supersede item10 pair to -8
- **PR #114**: docs: pin item 1 signoff recipe to klayout-tools==0.9.0 and fix T1 verdict counts in manifests/README.md
- **PR #104**: verify: replace loose-tolerance generator smoke with bit-exact RTL-vs-model check in CI
- **PR #97**: feat: record simulated model SQNR for the 64/1024-point FFT sizes
- **Issue #110** (closed): Close out #94 step 5: a live `make smoke-fft256` append, unverified because yosys/abc wedges on this worker
- **Issue #108** (closed): sweep_specs(): a kind mixing scalar `seed` with `seeds` misrecords provenance without raising
- **Issue #105** (closed): klt signoff --attest 1 --check is drifted on main: the pinned klt 0.8.0 cannot re-verify the committed item 1 envelope
- **Issue #90** (closed): Retire the loose-tolerance DFT in the generator's smoke test: the bit-accurate model it waited on now exists
- **Issue #77** (closed): Record model SQNR and overflow for the 64-point fallback and 1024-point stretch sizes
- **PR #117**: docs: defer manifests README evidence-map bullet to the signoff record
- **PR #107**: refactor: collapse the four copied sim/ test runners onto unittest
- **PR #100**: fix: cap generator stage_widths at 32, the model's verified bound
- **PR #99**: refactor: derive the overflow sweep's vector kinds from VECTOR_SETS
- **PR #98**: docs: fix two documented Python invocations in rtl/ that do not run
- **Issue #112** (closed): manifests/README.md § Files says the evidence map is "deliberately empty"; it cites items 1, 9 and 10
- **Issue #115** (closed): yosys-abc pipe wedge reproduced on fleet workers: fft256 smoke frozen in abc -liberty
- **Issue #109** (closed): T1 item 9's attestation hashes drift silently: signoff.yml re-attests only item 10
- **Issue #91** (closed): test_gen.py documents a unittest discover command that does not run
- **Issue #89** (closed): Narrow the generator's stage_widths cap from 40 to 32: widths above 32 have no reference model
- **Issue #88** (closed): Derive the overflow sweep's vector kinds from VECTOR_SETS instead of restating the seeds
- **Issue #86** (closed): Collapse the three copy-pasted test runners in sim/ onto unittest, the repo's attested runner
- **PR #103**: refactor(sim): consolidate the three append-only record writers into sim/records.py
- **Issue #94** (closed): Consolidate the three copy-pasted append-only record writers; the untested one feeds committed evidence
- **PR #96**: refactor: one score_set helper for the three SQNR/overflow scoring paths
- **Issue #92** (closed): Consolidate the three copy-pasted SQNR/overflow scoring paths onto one helper
- **PR #95**: refactor(verification): single-source the negctl must-fail contract in negctl.sh
- **Issue #81** (closed): Collapse the four copy-pasted negative-control recipes in verification/Makefile into one helper
- **Issue #102** (closed): manifests/README.md 'Current verdict' says all 11 T1 items are unmet; the record says 3 are met
- **PR #75**: docs: roadmap as of 2026-11-13

### 2026-11-14

- **PR #93**: docs: make README item 10 attestation row defer to manifests/README.md
- **Issue #79** (closed): README Reproduce table names superseded item 10 attestation -3; point it at the live one
- **PR #87**: feat: survey candidate growth schedules in the fixed-point model
- **Issue #76** (closed): Sweep candidate growth schedules in the fixed-point model and record SQNR and overflow per candidate
- **PR #84**: refactor: import sim as a package instead of patching sys.path
- **Issue #80** (closed): Retire the hand-rolled sys.path bootstraps: run sim and generator entry points as modules
- **PR #83**: docs: add decision record 0005 surveying FIR sources
- **Issue #78** (closed): Survey FIR sources and write decision record 0005 (Proposed)

### 2026-11-12

- **PR #67**: Bump Repo Skills 0.25.10 -> 0.26.1

### 2026-11-08

- **PR #63**: docs: align README, spec index and Overflow status with evidence on main
- **Issue #62** (closed): Bring README, spec/README and the spec's Overflow status in line with what main now holds
- **PR #65**: fix: point npm test at live verification targets
- **Issue #64** (closed): Fix package.json test script: it calls retired Makefile targets sim and negctl

### 2026-11-07

- **PR #60**: Bump Repo Skills 0.25.1 -> 0.25.10

### 2026-11-06

- **PR #58**: feat(sim): report the model's no-overflow amplitude range per vector kind
- **Issue #56** (closed): Report the fixed-point model's measured no-overflow amplitude range per vector kind
- **PR #57**: refactor(verification): retire placeholder flow, lint generated fft256
- **Issue #44** (closed): Retire flow-bring-up placeholder now that generated FFT smoke exists
- **PR #54**: test: assert wrapper handshake equations in cocotb bench, retire Icarus wrapper smoke
- **Issue #52** (closed): Remove superseded Icarus wrapper smoke bench tb_fft256_stream.sv

### 2026-11-04

- **PR #51**: test: cocotb bit-exact bench for the streaming FFT wrapper, attest T1 item 9
- **Issue #21** (closed): T1 item 9 (testbenches shipped), part 2: bit-exact FFT cocotb bench, fixed-point model and attest 9 envelope
- **PR #49**: feat: add streaming wrapper, sky130 gate-level netlist and item 1 attestation for fft256
- **Issue #15** (closed): T1 item 1 (design sources): generated FFT RTL, wrappers and a sky130_fd_sc_hd gate-level netlist once the generator is ruled
- **PR #6**: docs(spec): propose target spec and generator, numerics, timing decision records
- **Issue #2** (closed): Draft and ratify the target spec

### 2026-11-01

- **PR #46**: Bump Repo Skills 0.24.7 -> 0.25.1

### 2026-10-31

- **PR #41**: fix(package): wire check/test/lint npm scripts to verification Makefile
- **Issue #36** (closed): package.json check/test/lint scripts are always-green stubs; wire to verification Makefile

### 2026-10-30

- **PR #43**: refactor(sim): reuse the generator's parameter parser in the fixed-point model
- **Issue #39** (closed): Consolidate duplicate parameter-file parsers: sim/fixedpoint_model.py vs rtl/gen/params.py
- **Issue #27** (closed): Apache-2.0 FFT generator of our own: survey recent pipelined-FFT work, then generator + bit-accurate model
- **PR #38**: feat(verification): smoke generated fft256 vs model and map in Yosys
- **Issue #30** (closed): Smoke evidence: 256-point FFT through Icarus and Yosys sky130_fd_sc_hd (part of #27)
- **PR #34**: feat(sim): bit-accurate fixed-point radix-2^2 SDF FFT model
- **Issue #31** (closed): Bit-accurate fixed-point FFT model from generator parameters (part of #27)
- **PR #35**: feat(rtl): add radix-2^2 SDF FFT generator, params and committed RTL
- **Issue #29** (closed): Own Apache-2.0 FFT generator emitting Verilog (part of #27)
- **PR #32**: docs(spec): add 0004 FFT architecture survey choosing radix-2^2 SDF
- **Issue #28** (closed): Survey: recent pipelined-FFT work and architecture decision record (part of #27)


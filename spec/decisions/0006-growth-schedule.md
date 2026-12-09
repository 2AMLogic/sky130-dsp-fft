# 0006 — FFT growth schedule: confirm the placeholder (1 bit/stage)

- **Status**: Ruled — the operator confirmed this record as proposed (option
  `confirm`: 1 bit/stage, `stage_widths=17..24`, `twiddle_width=16`) on
  2026-12-06, #163: [ruling comment](https://github.com/2AMLogic/sky130-dsp-fft/issues/163#issuecomment-7473367625),
  [recorded resolution](https://github.com/2AMLogic/sky130-dsp-fft/issues/163#issuecomment-7473348442).
  Ratification is the EE and market key reviews at the head that carries the
  ruling (see "Ruling"), not this status line.
- **Date**: 2026-11-20
- **Scope**: select the growth schedule for the spec's "Internal growth and
  scaling" row (`spec/spec.md`), the one FFT row left without a selected
  schedule before this record. The measurement half was done (#76's
  `sim/schedule_sweep.py` and `measurements/schedule-sweep.json`; #77's
  `measurements/model-sizes.json`); this record is the selection. The record
  edits no spec row and relaxes nothing; #163 applies the ruling to the spec
  row (see "Ruling").
- **Numbering**: `spec/decisions/` holds 0001-0005; 0006 is the next free
  number (re-checked at write time on `feature/issue-160` from
  `origin/main` @ `761f763`).
- **Not changed**: `rtl/params/fft256.params`, `rtl/generated/`, `netlist/`,
  `synth/` and every `spec/spec.md` row. The recommended schedule is committed
  as a separate ruling-ready artifact, `rtl/params/fft256.candidate.params`
  (same widths as the placeholder file; its own sha256 keys the evidence).

## Method and limits of the evidence

Every figure below is **simulated** (the bit-accurate model against a
double-precision reference; Icarus runs of generated RTL; Yosys `klt
synthesize` runs at `tt_025C_1v80`, clock unconstrained), never measured on
silicon. Sources, all committed or filed with this record:

- `measurements/schedule-sweep.json` (2026-11-14 record): the nine
  generator-legal candidate rows, per-set minimum SQNR over 100 frames and
  overflow counts on the spec's vector sets (`random50`, `random70`,
  `tone50`, `tone90`).
- `measurements/fft256-candidate.json` (this PR): the recommended row and the
  runner-up, each re-run from a parameter file keyed by its own sha256 —
  model figures, no-overflow amplitude range, bit-exact RTL-vs-model check
  (`verification/test_gen_exact.py` style, zero tolerance) and `klt
  synthesize` figures against the placeholder baseline.
- `measurements/overflow-range.json` (record 2, this PR): the recommended
  schedule's no-overflow amplitude sweep.
- `synth/fft256.synth.report.json`: the placeholder baseline (60715 cells,
  1078566.9312 um², 781969.9712 um² sequential, `tt_025C_1v80`).

The sweep records per-set minimum SQNR, overflow counts and summed stage
widths only; the amplitude range, bit-exact check and synthesis figures are
this record's additions. The spec defines **no margin threshold** — margins
over the 60 dB row are reported as figures, and the argument below owns how
much margin the recommendation keeps.

## The candidates and their margins

Margin = the candidate's worst per-set minimum SQNR minus the spec's 60 dB
target (`measurements/schedule-sweep.json`, re-derived; all nine rows):

| Row | stage_widths | tw | sum | worst set | min SQNR (dB) | margin (dB) | meets 60 dB + no-overflow rows |
|---|---|---|---|---|---|---|---|
| zero growth | 16×8 | 16 | 128 | random50 | 61.5785 | +1.5785 | yes |
| flat at input+1 | 17×8 | 16 | 136 | random50 | 63.4453 | +3.4453 | yes |
| half bit/stage | 17,17,18,18,19,19,20,20 | 16 | 148 | random50 | 65.4672 | +5.4672 | yes |
| 0002 reference point | 17,18,18,19,19,20,20,21 | 16 | 152 | random50 | 65.6179 | +5.6179 | yes |
| 0002 reference point, tw=14 | 17,18,18,19,19,20,20,21 | 14 | 152 | random50 | 65.3157 | +5.3157 | yes |
| **placeholder (1 bit/stage)** | **17..24** | **16** | **164** | random50 | **65.6481** | **+5.6481** | **yes** |
| placeholder, tw=12 | 17..24 | 12 | 164 | random50 | 63.2524 | +3.2524 | yes |
| placeholder, tw=20 | 17..24 | 20 | 164 | random50 | 65.6626 | +5.6626 | yes |
| front-loaded growth | 18,20,21,22,22,22,22,22 | 16 | 169 | random50 | 53.4264 | −6.5736 | **no** (SQNR) |

`random50` is the worst set for every row. Eight of nine rows meet the 60 dB
row with zero overflow components on the spec's sets, so the selection is a
trade-off, not a filter. Two readings the table forces: minimum SQNR is **not
monotone in the width sum** (front-loaded growth has the largest sum and the
only failing margin), and the twiddle axis has its knee at 16 (tw=12 costs
2.4 dB, tw=20 buys 0.0145 dB) — every row here keeps tw=16.

The amplitude criterion does not separate the rows: the measured no-overflow
amplitude range of the placeholder, the runner-up, and every other
twiddle-16 contender measured is the same — random I/Q no overflow up to
**0.92** of full scale (first overflow at 0.93, in stage 1), tone no overflow
up to the **1.00** sweep end (`measurements/overflow-range.json`;
`measurements/fft256-candidate.json`). No candidate narrows the placeholder's
range, and none widens it.

## Two findings that decide the record

**1. Only the placeholder stage-width schedule (17..24) is realizable by
the generator as tested for this record.** Realizability keys on the
stage-width vector, not the sweep row: three of the nine rows — tw=12, 16
and 20 — carry the placeholder's widths `17,18,19,20,21,22,23,24` and
differ only in `twiddle_width`, and the equal-width-transition defect below
is a property of that vector. The bit-exact RTL-vs-model check (zero
tolerance, 512 samples, configuration (256, natural, pipeline=1)) was run two
ways. The candidate record (`measurements/fft256-candidate.json`, `rtl/gen`
@ `746e8f1`, dated 2026-11-20 — a subsequent generator fix such as PR #168
changes what a re-run would show, not what was tested here) covers the tw=16
row and two failing controls: the recommendation **passes** (0/512
mismatches) and the runner-up fails (512/512 mismatches). Issue **#162**
reports a nine-row Icarus comparison at `761f763`, each row run with its own
twiddle width: the three rows with stage widths 17..24 (tw=12, 16, 20) each
had 0/512 mismatches and the six other rows each had 512/512 mismatches — so
realizability is **measured** for tw=12 and tw=20 as well, and "fails for
every narrower schedule" rests on that all-nine-row result. The failing
rows diverge from the model by a **nominal** factor of 2^(number of
equal-width stage transitions) — the runner-up at a nominal 2⁴, the 0002
reference point at a nominal 2³ (8×). Nominal, not sample-exact: the candidate
record's first recorded runner-up sample (frame 0, bin 0) is the DUT pair
`(-10470,3329)` against the model pair `(-654,208)`; 16 times the model pair
is `(-10464,3328)`, leaving a `(-6,+1)` residual — the un-rounded low bits the
emitter keeps — and individual samples may carry rounding or wrap residual
(the record's `runner_up.rtl_vs_model.root_cause` field words the factor as
exactly 2⁴; "dut is the model scaled by 2^4"). Root cause, filed as **#162**:
`rtl/gen` emits no mid-pipeline width reduction — the model drops
`max(0, w[i-1]+1 − w[i])` LSBs with convergent rounding after each stage,
but the emitted `fft_sdf_stage` wraps a sum that needs that bit instead of
scaling. The placeholder (17,18,…,24) is the unique sweep schedule whose
every transition grows by exactly one bit, which is why every committed
figure on main is consistent. A narrower schedule is adoptable only after
#162, plus the full swap and re-verification that #163 sequences.

**2. The area saving the narrower rows promise is measured at a fraction of
the width-sum proxy.** `klt synthesize` on the runner-up's generated RTL
(top `fft256_stream`, `sky130_fd_sc_hd`, `tt_025C_1v80`, clock
unconstrained): **58433 cells, 1053978.3488 um², 770679.1424 um²
sequential** against the placeholder's committed **60715 / 1078566.9312 /
781969.9712** — a saving of **3.76 % of cells, 2.28 % of area, 1.44 % of
sequential area** for a 9.8 % cut in summed stage width
(`measurements/fft256-candidate.json`). The reorder buffer, control and
wrapper — which stage widths do not touch — hold most of the area. These are
**upper bounds** on the runner-up's saving, and pre-fix figures: they come
from the pre-#162 RTL (`rtl/gen` @ `746e8f1`), which is no longer the
runner-up's netlist, and they exclude the mid-pipeline rounders the #162 fix
adds. Rounders only add area, so the realizable saving is smaller than
stated, which strengthens the recommendation.

## Decision

**Recommendation: confirm the placeholder schedule — `stage_widths=
17,18,19,20,21,22,23,24`, `twiddle_width=16` ("1 bit/stage") — as the
selected schedule for the spec's Internal growth and scaling row.** The
recommended schedule keeps **+5.6481 dB** of margin over the 60 dB row, zero
overflow on the spec's sets, and the measured no-overflow amplitude range
random 0.92 / tone ≥ 1.00, identical to every contender. The margin is not
the largest on the realizable schedule: its own tw=20 row reads +5.6626 dB
in the sweep — 0.0145 dB more — at the cost of a wider multiplier, the same
trade the twiddle-axis reading above rejects, so the recommendation keeps
tw=16. Its netlist **is** the committed netlist: a fresh `klt
synthesize` of its generated RTL reproduces the committed report's figures
exactly (60715 cells, 1078566.9312 um², 781969.9712 um² sequential), and its
bit-exact check passes 512/512. Confirming it costs nothing and unblocks #17
to route the committed netlist unchanged.

Why that much margin, and not less: the spec sets no margin threshold, so the
record argues. The margin is not headroom against a softer target — 60 dB is
the ratified target row — it is robustness of the evidence: every committed
figure (smoke record, spec status cells, #17's route inputs) rests on
+5.6481 dB, and a schedule that thins it to +1.5785 dB (zero growth) would
re-base all of those for a one-off area saving measured at 2-4 % for the best
narrower row. No SQNR-margin pressure in the target (256-point at 50 MHz) or the
fallback (64-point, same schedule family per `measurements/model-sizes.json`)
asks for the thinner margin. This is scoped to SQNR margin: the trade does not
weigh timing, since neither finalist has an arrival time while the Clock row
is unmet, and timing is a reopen trigger beside area (see the amendment).

**Runner-up: "half bit/stage" (17,17,18,18,19,19,20,20, tw=16).** It is the
best narrower row: +5.4672 dB (0.1809 dB below the recommendation), the same
amplitude range, and the largest measured area saving of any legal row. It
lost on two measured grounds: (1) it is **not realizable with the emitter tested for this record** (`rtl/gen`
@ `746e8f1`; a generator change such as #162's fix changes that) — the
bit-exact check fails at a nominal factor of 2⁴: the DUT is the model times
16, with rounding or wrap residual in individual samples (#162), so adopting
it means a generator numerics change, a full swap and re-verification
before any netlist exists;
(2) its measured saving — 2282 cells, 24588.5824 um² total, 11290.8288 um²
sequential, before the rounders the fix adds — does not justify that path
for the target design. If a future ruling needs every um² (for example a
#17 floorplan retry that fails on area), the path back is #162 then the swap
in #163; the row and its evidence stay recorded.

**Amendment (Doctor, #266 review F3, 2026-12-08).** Ground (1) is stale at
this head: #162 closed COMPLETED on 2026-11-23 and the emitter now reduces
width mid-pipeline, so "not realizable" describes only the generator tested
for this record. The runner-up's rejection rests on ground (2) alone, the
2.28 % area saving (a pre-#162 upper bound: the added rounders only reduce
it), against a swap that needs full re-verification and re-keyed evidence.
Timing is a second reopen trigger beside area: stage width sets adder and
multiplier carry depth, both finalists were synthesized clock-unconstrained
so neither has an arrival time, and the Clock row is unmet (−427.975 ns at
`ss_100C_1v60`), so this trade is scoped to SQNR margin and area. The
recommendation's margin and zero-cost grounds are unchanged, and the
operator's `confirm` ruling is unchanged.

The other meet-the-rows rows are named, not adopted: the 0002 reference
point (+5.6179 dB, sum 152) loses to the runner-up on the same two grounds
with less area saved; "flat at input+1" (+3.4453 dB) and "zero growth"
(+1.5785 dB) trade margin no measured pressure asks for; the twiddle-14
variant saves nothing the schedule axis doesn't and loses 0.3 dB; tw=20
costs multiplier width for 0.0145 dB. Front-loaded growth fails the 60 dB
row outright (−6.5736 dB) despite the largest width sum.

## Ruling (operator, 2026-12-06)

The operator ruled for the recommendation: option `confirm` — this record
as proposed, 1 bit/stage, `stage_widths=17..24`, `twiddle_width=16`
([ruling comment](https://github.com/2AMLogic/sky130-dsp-fft/issues/163#issuecomment-7473367625),
attended `/fleet:decide` round `20261206-r27`;
[recorded resolution](https://github.com/2AMLogic/sky130-dsp-fft/issues/163#issuecomment-7473348442),
effect `proceed`). The runner-up swap is not ruled. Per the ruling, #163 is
the docs-only update. Its approved scope: the spec's Internal growth and
scaling row carries the selected schedule, this record's status reflects the
ruling, and `rtl/params/fft256.candidate.params` is kept as the ruling
artifact (`rtl/params/fft256.params` is unchanged). Ratification applies at a
head carrying current EE-key approval and market-key approval where the
procedure requires it; if the keys are not current, they are re-requested,
and the ruling stands for that head.

## Stale parameter-file headers

`rtl/params/fft256.params` still carries a header reading "PLACEHOLDERS ...
no accuracy or overflow claim is made", and `rtl/params/fft256.candidate.params`
still reads "Proposed" and "until 0006 is ruled". Both headers predate this
ruling and are superseded by it: the schedule is selected, and the SQNR and
overflow evidence rests on these widths. Rewording either header moves its
sha256 (the hash is over the raw file bytes), which re-keys the six
`rtl/generated/` headers, the smoke, overflow and candidate records and the
manifests. That regeneration and record supersession is outside this
docs-only ruling (`fft256.params` unchanged), so it is not done here; it is
tracked as #276. The item 6 not-applicable artifact is tracked as #275.

## Consequences and open questions

1. On the ruling, #163 updates the spec row to the selected schedule (citing
   this record) and disposes of `rtl/params/fft256.candidate.params`;
   nothing else moves — the committed RTL, netlist, smoke and overflow
   evidence already describe the recommended schedule. #163's approved scope
   keeps the candidate file as the ruling artifact rather than retiring it.
2. Generator defect #162 was closed COMPLETED on 2026-11-23, after this
   record's evidence was taken (`rtl/gen` @ `746e8f1`). Regenerating the
   runner-up at the current head emits the mid-pipeline reduction
   (`fft_cmul .W(18) .OW(17)`, the `DRP` path in `fft_sdf_stage`), so the
   emitter no longer cannot realize narrower schedules. The bit-exact
   check now covers it: `verification/test_gen_exact.py` carries the
   runner-up's `17,17,18,18,19,19,20,20` (tw=16) among its configurations
   and `make -C verification gen-exact` passed in this PR's CI, so the
   runner-up is bit-exact at this head (the 2.28 % figure above remains the
   pre-fix measurement). The runner-up's rejection
   therefore rests on ground (2), the area saving, alone (see "Decision"
   amendment below). `sim/schedule_sweep.py` still records `generator_legal`
   on parse legality alone.
3. #17's operator decision (floorplan retry, batch routing, or the 64-point
   fallback) is untouched by this record: confirming the placeholder leaves
   #17 routing the committed netlist; ruling for the runner-up would instead
   sequence #17 behind #162 and the swap.
4. The stretch sizes are not re-judged here: `measurements/model-sizes.json`
   shows the 1024-point figures on this schedule family land below 60 dB —
   a stretch-size/width pairing question, not a schedule question
   (its own reading note says the same).

## Citations

| Id | What it establishes | Status |
|---|---|---|
| `measurements/schedule-sweep.json` (2026-11-14 record) | the nine candidate rows, per-set minimum SQNR and overflow; `generator_legal` verdicts | committed |
| `measurements/fft256-candidate.json` (this PR) | both finalists' model, amplitude, bit-exact and synthesis evidence, keyed by parameter-file sha256; the #162 failure and its controls | this record's evidence |
| `measurements/overflow-range.json` (record 2, this PR) | the recommended schedule's no-overflow amplitude range (random 0.92 / tone ≥ 1.00) | this record's evidence |
| `synth/fft256.synth.report.json` | the placeholder baseline: 60715 cells, 1078566.9312 um², 781969.9712 um² sequential at `tt_025C_1v80` | committed |
| `verification/test_gen_exact.py` (`GEN_EXACT_PARAMS`) | the bit-exact check path used for both finalists and the #162 controls; the six committed configurations unchanged | this PR |
| `sim/fixedpoint_model.py` (`_reduce`) | the arithmetic contract the RTL must match: one convergent reduction per stage of `max(0, w[i-1]+1−w[i])` LSBs plus twiddle fraction | committed |
| #162 | the generator defect: no mid-pipeline width reduction; 2^drops divergence | closed COMPLETED 2026-11-23 (after the evidence above) |
| #163 | the post-ruling follow-up; the operator ruled option `confirm` on 2026-12-06 (ruling and resolution comments there): spec-row update, this status line, candidate file kept | ruled |
| `spec/decisions/0002-numerics.md` | the 60 dB row, the vector set, the overflow row this selection is judged against | committed |

## Supersession note (2026-12-08, issue #276)

The header comments of `rtl/params/fft256.params` and
`rtl/params/fft256.candidate.params` stated the pre-ruling position
("PLACEHOLDERS until the model study", "Proposed ... until 0006 is ruled").
Issue #276 rewrote the comment lines only; every parameter line is unchanged
(`stage_widths=17,...,24`, `twiddle_width=16`). Because the generator and the
records hash raw file bytes, the parameter-file shas moved. Records keyed on
the old shas are kept unchanged as evidence; the sha-to-sha mapping is:

| File | Old sha256 (recorded evidence) | New sha256 |
|---|---|---|
| `rtl/params/fft256.params` | `0016f2bd85c2a7910db3af813e48efba2f082d7d1880d53242d96fc65f1273d8` | `4dc73c1bb9612048801f39a8289993f5d9561307614a5eeaeb0b62cde2e4f856` |
| `rtl/params/fft256.candidate.params` | `427427419057361f7bcbca9080a317bcaab7c06c434c8c2597e2c0aecf66f397` | `b355c12441554ce8dce4d47f55cdd11b1e33c9183e3e9868c848caa28cc15e1b` |

`rtl/generated/*.v` differ from the earlier tree only in the `sha256` header
line. The superseding records are `manifests/item1-inventory-5.json` /
`item1-attestation-5.json` and `manifests/item9-inventory-13.json` /
`item9-attestation-13.json`. `synth/fft256.synth.report.json` carries the
re-hashed `provenance.input.content_hash` only (cheap-mode check; the netlist
is unchanged and was not re-synthesized).

# spec

- [`spec.md`](spec.md) — target specification. PR #191 (merged 2026-11-30 as
  `493fa7939`) changed one Status cell in it: the Storage row's evidence
  citation, from the smoke netlist to the committed FFT256 synthesis report
  for flop storage with zero SRAM macros. The
  [EE key review](https://github.com/2AMLogic/sky130-dsp-fft/pull/191#issuecomment-7184510361)
  approved the evidence supporting the Storage row. The
  [market key review](https://github.com/2AMLogic/sky130-dsp-fft/pull/191#issuecomment-7184764744)
  judged flop storage at 256 points competitive and limited its verdict to
  that change, reserving a whole-spec verdict for a separate market key run
  against the full table. The
  [operator ruling](https://github.com/2AMLogic/sky130-dsp-fft/pull/191#issuecomment-7291010512)
  (rjwalters, `/fleet:decide` round 20261126-r21, question r21-rat6)
  authorized the merge at the reviewed head `ce040add`, for that commit
  only. Neither key reviewed the full table, and no whole-spec ratification
  is recorded here. Record: #215.
- [`decisions/`](decisions/) — append-only decision records
  - [0001 generator](decisions/0001-generator.md)
  - [0002 numerics](decisions/0002-numerics.md)
  - [0003 timing and storage](decisions/0003-timing-and-storage.md)
  - [0004 FFT architecture survey](decisions/0004-fft-architecture-survey.md)
  - [0005 FIR source](decisions/0005-fir-source.md)
  - [0006 FFT growth schedule](decisions/0006-growth-schedule.md) — ratified
    by the operator (rjwalters) on 2026-12-10: the
    [approval on PR #266](https://github.com/2AMLogic/sky130-dsp-fft/pull/266#pullrequestreview-6287263477)
    ratified the 256-point schedule at reviewed head `1837b48ebe` with both
    keys approving (`ee=approve`, `market=adequate-for-catalog`), and PR #266
    merged as `730b1db92e`. The operator selected the schedule on
    2026-12-06 (#163). The ratification covers the 256-point growth schedule
    only, not the whole spec.
  - [0007 storage evidence](decisions/0007-storage-evidence.md) — ratified
    by the operator (rjwalters) on 2026-11-30 via PR #191 (merge
    `493fa7939`), the same ruling and merge as `spec.md`; record: #215.

Decision records are not edited after ratification; a change is a new record
that supersedes the old one. That rule is why 0007 keeps the `Proposed`
status line it was merged with, and why its entry above carries the
operator's ratification. `spec.md` is not a decision record: #191 changed
one Status cell in it, the Storage row's evidence citation, and the
`spec.md` entry above records that change with the reviews behind it, not a
whole-spec ratification.

## Regenerating the RTL

```
rtl/regen.sh
```

Regenerates `rtl/generated/` from `rtl/params/fft256.params` (or the
parameter file given as the first argument) using the project's own
generator (`python3 -m rtl.gen`). Never hand-edit `rtl/generated/`.

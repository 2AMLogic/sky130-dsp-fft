# spec

- [`spec.md`](spec.md) — target specification. Ratified by the operator
  (rjwalters) on 2026-11-30 via PR #191 (merge `493fa7939`) after the EE and
  market key reviews and the operator's ruling, all posted on that PR
  (`/fleet:decide` round 20261126-r21, question r21-rat6). Record: #215.
- [`decisions/`](decisions/) — append-only decision records
  - [0001 generator](decisions/0001-generator.md)
  - [0002 numerics](decisions/0002-numerics.md)
  - [0003 timing and storage](decisions/0003-timing-and-storage.md)
  - [0004 FFT architecture survey](decisions/0004-fft-architecture-survey.md)
  - [0005 FIR source](decisions/0005-fir-source.md)
  - [0006 FFT growth schedule](decisions/0006-growth-schedule.md)
  - [0007 storage evidence](decisions/0007-storage-evidence.md) — ratified
    by the operator (rjwalters) on 2026-11-30 via PR #191 (merge
    `493fa7939`), the same ruling and merge as `spec.md`; record: #215.

Records are not edited after ratification; a change is a new record that
supersedes the old one. `spec.md` and 0007 keep the `Proposed` status lines
they were merged with; the entries above record their ratification.

## Regenerating the RTL

```
rtl/regen.sh
```

Regenerates `rtl/generated/` from `rtl/params/fft256.params` (or the
parameter file given as the first argument) using the project's own
generator (`python3 -m rtl.gen`). Never hand-edit `rtl/generated/`.

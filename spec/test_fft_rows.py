#!/usr/bin/env python3
"""Bind the digital `not_applicable` claim for T1 item 6 to `spec/spec.md`.

`manifests/sky130-dsp-fft.json` cites, under `evidence."6.digital"`, a JSON
projection of the spec parameter table (`spec/fft-rows.json`) and a statement
classing each projected row as not statistical
(`spec/fft-not-statistical.json`). `klt signoff` hash-binds both JSON files.
What it cannot see is the link back to the Markdown: the projection is a copy
of the parameter table in `spec/spec.md`. This module closes that gap, stdlib
only (no `klt`, no numpy):

  * the table changes        -> `test_recorded_source_hash_is_current` fails
  * the projection changes   -> the manifest content hash goes stale and the
                                signoff `--check` step fails
  * a row is added, dropped or duplicated -> the one-to-one cover tests fail

Run:      python3 -I -m unittest discover -s spec -p 'test_*.py'
Regenerate the projection and refresh the hashes after a table edit:
          python3 -I spec/test_fft_rows.py --regenerate
(`--regenerate` rewrites `spec/fft-rows.json`, keeps the per-row statement,
and refreshes the manifest's two content hashes. It never edits `spec.md`.
The statement needs a hand-written entry for any new row.)

Former blocker at ratification (measured 2026-12-08 on scratch copies with
klt 0.8.0 and 0.9.0): klt's statistical scan of the spec rows refused the
`target` of row `internal-growth-and-scaling` on the word "accuracy" in a
disclaimer. That cell no longer uses the word, and no projected cell matches
klt's word list (re-scanned against `STATISTICAL_TEXT_RE` plus the check in
`TestStatement.test_no_statistical_wording_in_projected_cells`). Re-measured
2026-12-19 on a scratch copy with klt 0.10.0, the `signoff.yml` grading pin:
its scan of the 20 projected rows gives no text hit and no key hit, and a
ratified copy of the committed projection grades `not_applicable` with no
waiver. The operator ruling of 2026-12-19 (issue 275) still takes the waiver
route so the cell text stays untouched: that row's statement entry carries
`reviewed_not_statistical: true`, which klt 0.9.0 and later honour
(klayout-tools issue 4793, PR 4796). Measured on 0.10.0 with the refused word
put back in that cell: `not_applicable_statistical_row` without the waiver,
`not_applicable` with it. The waiver skips the text-pattern scan for that row
id only; a key hit still refuses.
`TestStatement.test_waiver_is_on_the_reviewed_row_only` keeps it on that one
row, and both `test_no_statistical_wording_*` checks still apply to that row.
`STATISTICAL_TEXT_RE` below is applied to the statement's `class` and
`reason` and, as of this change, to the `target`, `fallback` and `stretch` cell of every projected row.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SPEC_MD = REPO_ROOT / "spec" / "spec.md"
ROWS_JSON = REPO_ROOT / "spec" / "fft-rows.json"
STATEMENT_JSON = REPO_ROOT / "spec" / "fft-not-statistical.json"
MANIFEST_JSON = REPO_ROOT / "manifests" / "sky130-dsp-fft.json"

#: Columns of the parameter table after the leading `Parameter` cell.
ROW_FIELDS: tuple[str, ...] = (
    "parameter",
    "target",
    "fallback",
    "stretch",
    "verification",
    "status",
)

#: Spec status the projection must record. `klt signoff` refuses
#: `not_applicable` against anything but `ratified`, so while the spec is
#: `proposed` the item renders unmet (`not_applicable_spec_unratified`).
#: Ratification flips this in the same change that flips the spec.
SPEC_STATUS = "proposed"

#: klayout-tools' own scan for statistical wording (`signoff_na.py`
#: `_NA_STATISTICAL_TEXT_RE` at the 0.10.0 pin; the same pattern in
#: `signoff.py` at 0.8.0), mirrored as a tripwire on the statement's own
#: text. The tool remains the authority.
STATISTICAL_TEXT_RE = re.compile(
    r"σ|\bsigma\b|\bcpk\b|\bppk\b|\byield\b|\bmonte[ _-]?carlo\b"
    r"|\bmismatch\b|\bmatching\b|\boffset\b|\baccuracy\b",
    re.IGNORECASE,
)


def sha256_bytes(data: bytes) -> str:
    """`sha256:`-prefixed digest, matching the manifest's form."""
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def sha256_file(path: Path) -> str:
    """`sha256:`-prefixed digest of a file."""
    return sha256_bytes(path.read_bytes())


def table_lines(markdown: str) -> list[str]:
    """The contiguous parameter-table block: header, separator and rows."""
    lines = markdown.splitlines()
    start = next(
        (i for i, ln in enumerate(lines) if ln.startswith("| Parameter |")), None
    )
    if start is None:
        raise AssertionError("spec/spec.md has no '| Parameter |' table")
    end = start
    while end < len(lines) and lines[end].lstrip().startswith("|"):
        end += 1
    return lines[start:end]


def table_hash(markdown: str) -> str:
    """Content hash of the parameter-table block (LF-joined, trailing LF)."""
    return sha256_bytes(("\n".join(table_lines(markdown)) + "\n").encode("utf-8"))


def row_id(parameter: str) -> str:
    """Stable id for a row: its parameter name, slugified."""
    return re.sub(r"[^a-z0-9]+", "-", parameter.lower()).strip("-")


def parse_spec_table(markdown: str) -> list[dict[str, str]]:
    """Parameter table -> ordered `[{id, parameter, ..., status}]`.

    Cells are taken as written (surrounding whitespace stripped). The only
    definition of "verbatim from the table" in this repo.
    """
    rows: list[dict[str, str]] = []
    for line in table_lines(markdown)[2:]:  # skip header and `|---|` row
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != len(ROW_FIELDS):
            raise AssertionError(
                f"table row has {len(cells)} cells, expected {len(ROW_FIELDS)}: "
                f"{line[:60]!r} (a literal '|' inside a cell is not supported)"
            )
        row = {"id": row_id(cells[0])}
        row.update(zip(ROW_FIELDS, cells, strict=True))
        rows.append(row)
    return rows


def load_json(path: Path) -> dict:
    """Parse `path` as a JSON object."""
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: Path, doc: dict) -> None:
    """Write `doc` the way the committed files are laid out."""
    path.write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def regenerate() -> None:
    """Re-project the table and refresh the manifest's content hashes."""
    markdown = SPEC_MD.read_text(encoding="utf-8")
    doc = load_json(ROWS_JSON)
    doc["status"] = SPEC_STATUS
    doc["source"]["content_hash"] = table_hash(markdown)
    doc["rows"] = parse_spec_table(markdown)
    dump_json(ROWS_JSON, doc)
    manifest = load_json(MANIFEST_JSON)
    form = manifest["evidence"]["6.digital"]["not_applicable"]
    form["spec"]["content_hash"] = sha256_file(ROWS_JSON)
    form["statement"]["content_hash"] = sha256_file(STATEMENT_JSON)
    dump_json(MANIFEST_JSON, manifest)


class TestSpecProjection(unittest.TestCase):
    """The projection is a faithful, current copy of the table."""

    def setUp(self) -> None:
        self.markdown = SPEC_MD.read_text(encoding="utf-8")
        self.projection = load_json(ROWS_JSON)

    def test_recorded_source_hash_is_current(self) -> None:
        """Editing the table invalidates the claim built on it."""
        source = self.projection["source"]
        self.assertEqual(source["file"], "spec/spec.md")
        self.assertEqual(
            source["content_hash"],
            table_hash(self.markdown),
            "the spec.md parameter table changed since spec/fft-rows.json was "
            "projected. Run `python3 -I spec/test_fft_rows.py --regenerate`, "
            "add or adjust the statement entry for any new or changed row, "
            "and regenerate manifests/sky130-dsp-fft.signoff.json.",
        )

    def test_status_matches_the_spec(self) -> None:
        """The projection records `proposed` and the spec still says so."""
        self.assertEqual(self.projection["status"], SPEC_STATUS)
        self.assertIn("Status: **proposed**", self.markdown)

    def test_rows_are_exactly_the_table_rows(self) -> None:
        """Every table row, in order, verbatim; ids unique non-empty strings."""
        expected = parse_spec_table(self.markdown)
        self.assertEqual(self.projection["rows"], expected)
        ids = [row["id"] for row in expected]
        self.assertEqual(len(set(ids)), len(ids), "duplicate row ids")
        for ident in ids:
            self.assertTrue(ident)


class TestStatement(unittest.TestCase):
    """The statement accounts for every projected row, once."""

    def setUp(self) -> None:
        self.projection = load_json(ROWS_JSON)
        self.statement = load_json(STATEMENT_JSON)

    def test_one_entry_per_projected_row(self) -> None:
        """No missing, extra or duplicated id (klt's own rule)."""
        spec_ids = [row["id"] for row in self.projection["rows"]]
        statement_ids = [row["id"] for row in self.statement["rows"]]
        self.assertEqual(len(set(statement_ids)), len(statement_ids), "duplicate")
        self.assertEqual(sorted(statement_ids), sorted(spec_ids))

    def test_every_entry_has_class_and_reason(self) -> None:
        """Each entry carries non-empty string `id`, `class` and `reason`."""
        for row in self.statement["rows"]:
            for key in ("id", "class", "reason"):
                self.assertIsInstance(row[key], str)
                self.assertTrue(row[key].strip(), f"row {row['id']}: empty {key}")

    def test_waiver_is_on_the_reviewed_row_only(self) -> None:
        """Only the row the operator ruling reviewed carries the waiver."""
        waived = [
            row["id"]
            for row in self.statement["rows"]
            if row.get("reviewed_not_statistical") is True
        ]
        self.assertEqual(waived, ["internal-growth-and-scaling"])

    def test_no_statistical_wording_in_the_statement(self) -> None:
        """A class or reason using statistical words would be refused."""
        for row in self.statement["rows"]:
            for key in ("class", "reason"):
                hit = STATISTICAL_TEXT_RE.search(row[key])
                self.assertIsNone(
                    hit, f"row {row['id']} {key}: {hit and hit.group(0)!r}"
                )

    def test_no_statistical_wording_in_projected_cells(self) -> None:
        """klt scans the spec's own cells too; none may match its word list."""
        for row in self.projection["rows"]:
            for key in ("target", "fallback", "stretch"):
                hit = STATISTICAL_TEXT_RE.search(row.get(key, ""))
                self.assertIsNone(
                    hit, f"row {row['id']} {key}: {hit and hit.group(0)!r}"
                )

    def test_scope_does_not_claim_ratification(self) -> None:
        """The statement states the spec is proposed and claims nothing more."""
        scope = self.statement["scope"].lower()
        self.assertIn("proposed", scope)
        self.assertIn("not ratif", scope)


class TestManifestCitation(unittest.TestCase):
    """The manifest cites both documents, currently."""

    def setUp(self) -> None:
        self.manifest = load_json(MANIFEST_JSON)

    def test_cites_both_documents_under_6_digital(self) -> None:
        form = self.manifest["evidence"]["6.digital"]["not_applicable"]
        self.assertEqual(form["spec"]["file"], "spec/fft-rows.json")
        self.assertEqual(form["statement"]["file"], "spec/fft-not-statistical.json")

    def test_cited_content_hashes_are_current(self) -> None:
        form = self.manifest["evidence"]["6.digital"]["not_applicable"]
        for label, path in (("spec", ROWS_JSON), ("statement", STATEMENT_JSON)):
            self.assertEqual(
                form[label]["content_hash"],
                sha256_file(path),
                f"manifest '{label}' content hash is stale for {path.name}",
            )

    def test_no_bare_spec_rows_declaration_for_item_6(self) -> None:
        """A bare `spec_rows."6"` would make the entry `invalid_evidence`."""
        self.assertNotIn("6", self.manifest.get("spec_rows") or {})


if __name__ == "__main__":
    if "--regenerate" in sys.argv[1:]:
        regenerate()
    else:
        unittest.main()

"""Check the committed T1 record and the inputs its cited reports are bound to."""

import gzip
import hashlib
import json
import unittest
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "manifests/sky130-dsp-fft.signoff.json"
MANIFEST = ROOT / "manifests/sky130-dsp-fft.json"
# The rules item 11 grades on a declared supply name (klt signoff's own filter).
SUPPLY_RULES = ("erc.unconnected_net", "erc.expected_short_missing", "erc.unlabelled_conductor")


def sha256(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def selected_stream():
    """The path of the stream item 2 selects and its "sha256:" digest.

    A stream in the artifact store is not in a checkout: its digest is the one
    its committed manifest entry names. manifests/check.py, which CI runs,
    requires the committed evidence that the store held those bytes.
    """
    cite = json.loads(MANIFEST.read_text(encoding="utf-8"))["evidence"]["2"]
    bound = json.loads((ROOT / cite["file"]).read_text(encoding="utf-8"))["provenance"]["input"]
    path = bound["path"]["path"] if isinstance(bound["path"], dict) else bound["path"]
    if "artifact_manifest" not in cite:
        return path, sha256(ROOT / path)
    entries = json.loads((ROOT / cite["artifact_manifest"]).read_text(encoding="utf-8"))["entries"]
    [entry] = [entry for entry in entries if entry["name"] == path]
    return path, f"sha256:{entry['sha256']}"


class TestSignoffRecord(unittest.TestCase):
    def test_t1_summary_matches_item_verdicts(self):
        record = json.loads(RECORD.read_text(encoding="utf-8"))
        items = [item for item in record["items"] if item["tier"] == "T1"]
        met = sum(item["status"] == "met" for item in items)
        reasons = Counter(item["reason"] for item in items if item["status"] == "unmet")

        self.assertEqual(record["t1_item_count"], len(items))
        self.assertEqual(record["t1_met_count"], met)
        self.assertEqual(record.get("unmet_reason_counts", {}), dict(reasons))

    def test_item_2_pins_name_the_selected_stream(self):
        cite = json.loads(MANIFEST.read_text(encoding="utf-8"))["evidence"]["2"]
        attestation = json.loads((ROOT / cite["file"]).read_text(encoding="utf-8"))
        _, digest = selected_stream()
        self.assertEqual(attestation["provenance"]["input"]["content_hash"], digest)
        self.assertEqual(cite["content_hash"], digest)

    def test_lvs_report_is_bound_to_committed_inputs(self):
        # The grader checks the layout hash and can accept unchecked power.
        # Item 4 also requires the as-built netlist hash and a positive power verdict.
        record = json.loads(RECORD.read_text(encoding="utf-8"))
        item = next(item for item in record["items"] if item["tier"] == "T1" and item["id"] == 4)
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        evidence = manifest["evidence"].get("4")
        if item["status"] == "met":
            self.assertIsNotNone(evidence, "met item 4 requires LVS evidence")
            self.assertEqual(item["citation"]["file"], evidence["file"])
        if evidence is None:
            return

        with gzip.open(ROOT / evidence["file"], "rt", encoding="utf-8") as handle:
            report = json.load(handle)

        if item["status"] == "met":
            self.assertEqual(report.get("status"), "match", "item 4 requires a signal match")
            self.assertEqual(
                report.get("power_connectivity", {}).get("status"),
                "match",
                "item 4 requires a power connectivity match",
            )

        stream, digest = selected_stream()
        asbuilt = (ROOT / stream).parent / "fft256_stream.asbuilt.v"
        for field, live in (("layout_sha256", digest), ("reference_sha256", sha256(asbuilt))):
            with self.subTest(field=field):
                live = live.removeprefix("sha256:")
                self.assertEqual(report["environment"][field].removeprefix("sha256:"), live)

    def test_erc_report_is_bound_to_committed_inputs(self):
        # Item 11 is a compound citation whose ERC part the grader binds to the
        # stream through the manifest pin. This also binds the spec to the
        # report's own pin, and when the item is met requires every declared
        # tie to have been checked rather than skipped, one island per declared
        # supply, and the P&R and LVS facts the grader resolved.
        record = json.loads(RECORD.read_text(encoding="utf-8"))
        item = next(item for item in record["items"] if item["tier"] == "T1" and item["id"] == 11)
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        parts = manifest["evidence"].get("11")
        if not isinstance(parts, list):
            return
        cited = {part["file"]: part for part in parts if isinstance(part, dict)}
        erc = next(part for name, part in cited.items() if name.endswith(".erc.report.json.gz"))

        with gzip.open(ROOT / erc["file"], "rt", encoding="utf-8") as handle:
            report = json.load(handle)
        stream, digest = selected_stream()
        response = f"{stream.rpartition('/')[0]}/pnr_response.json"
        spec_path = ROOT / report["spec"]
        spec = json.loads(spec_path.read_text(encoding="utf-8"))

        self.assertEqual(report["provenance"]["input"]["content_hash"], digest)
        self.assertEqual(report["provenance"]["spec"]["content_hash"], sha256(spec_path))
        self.assertEqual(erc["content_hash"], report["provenance"]["input"]["content_hash"])
        if item["status"] != "met":
            return

        supply = {entry["name"] for entry in spec["nets"] if entry["kind"] == "supply"}
        for finding in report["erc_findings"]:
            rule = finding["rule"]
            self.assertNotIn(rule, ("erc.missing_tie", "erc.supply_short"), finding)
            if rule in SUPPLY_RULES:
                self.assertFalse(
                    supply & {finding.get("net"), finding.get("other_net")},
                    f"supply finding: {finding}",
                )
        coverage = report["erc_coverage"]
        for tie in spec["ties"]:
            identity = f'erc.missing_tie:["{tie["name"]}"]'
            self.assertIn(identity, coverage["checked"])
            self.assertNotIn(identity, {entry.get("id") for entry in coverage["skipped"]})
        reasons = {entry.get("reason") for entry in coverage["inapplicable"]}
        self.assertNotIn("substrate_isolation_undecidable", reasons)
        for net in report["nets"]:
            self.assertEqual(net["matched_islands"], net["expected_islands"], net["name"])

        delivery = item["citation"]["power_delivery"]
        self.assertEqual(set(delivery["supply_nets"]), supply)
        self.assertTrue(delivery["pdn"])
        self.assertEqual(delivery["power_connectivity_status"], "match")
        par = json.loads((ROOT / response).read_text(encoding="utf-8"))
        self.assertEqual(set(delivery["strap_layers"]), {s["layer"] for s in par["power"]["straps"]})
        self.assertEqual(delivery["tapcell_master"], par["power"]["tapcell_master"])
        self.assertEqual(
            {part["file"] for part in item["citation"]["parts"]},
            set(cited) | {response},
        )

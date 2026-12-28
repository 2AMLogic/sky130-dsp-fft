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


class TestSignoffRecord(unittest.TestCase):
    def test_t1_summary_matches_item_verdicts(self):
        record = json.loads(RECORD.read_text(encoding="utf-8"))
        items = [item for item in record["items"] if item["tier"] == "T1"]
        met = sum(item["status"] == "met" for item in items)
        reasons = Counter(item["reason"] for item in items if item["status"] == "unmet")

        self.assertEqual(record["t1_item_count"], len(items))
        self.assertEqual(record["t1_met_count"], met)
        self.assertEqual(record.get("unmet_reason_counts", {}), dict(reasons))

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

        for field, name in (
            ("layout_sha256", "layout/out/fft256_stream.gds.gz"),
            ("reference_sha256", "layout/out/fft256_stream.asbuilt.v"),
        ):
            with self.subTest(field=field):
                live = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                self.assertEqual(report["environment"][field].removeprefix("sha256:"), live)

"""Check the committed T1 summary against its individual item verdicts."""

import json
import unittest
from collections import Counter
from pathlib import Path


RECORD = Path(__file__).resolve().parents[1] / "manifests/sky130-dsp-fft.signoff.json"


class TestSignoffRecord(unittest.TestCase):
    def test_t1_summary_matches_item_verdicts(self):
        record = json.loads(RECORD.read_text(encoding="utf-8"))
        items = [item for item in record["items"] if item["tier"] == "T1"]
        met = sum(item["status"] == "met" for item in items)
        reasons = Counter(item["reason"] for item in items if item["status"] == "unmet")

        self.assertEqual(record["t1_item_count"], len(items))
        self.assertEqual(record["t1_met_count"], met)
        self.assertEqual(record.get("unmet_reason_counts", {}), dict(reasons))

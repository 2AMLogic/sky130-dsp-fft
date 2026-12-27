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
        # The signoff grade re-hashes only the layout, and lvs/run.sh --check
        # needs the PDK, so this is what stops CI passing on a changed netlist.
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        cited = ROOT / manifest["evidence"]["4"]["file"]
        with gzip.open(cited, "rt", encoding="utf-8") as handle:
            environment = json.load(handle)["environment"]

        for field, name in (
            ("layout_sha256", "layout/out/fft256_stream.gds.gz"),
            ("reference_sha256", "layout/out/fft256_stream.asbuilt.v"),
        ):
            with self.subTest(field=field):
                live = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                self.assertEqual(environment[field].removeprefix("sha256:"), live)

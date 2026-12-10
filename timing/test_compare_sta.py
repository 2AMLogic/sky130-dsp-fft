"""Regression tests for the assumptions checked before printing STA tables."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
BASELINE = "fft256.sta.all-corners"
SUCCESSOR = "fft256.clk20ns.sta"


class CompareStaTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.timing = self.root / "timing"
        self.timing.mkdir()
        for directory in ("netlist", "synth", "verification"):
            (self.root / directory).symlink_to(ROOT / directory)
        shutil.copyfile(ROOT / "timing/compare-sta.py", self.timing / "compare-sta.py")

        # Exercise the real report schema with small stand-in Liberty files,
        # so the regression tests do not need a PDK installation.
        self.pdk_root = self.root / "pdk"
        pdk = json.loads((ROOT / "verification/toolchain.json").read_text())["pdk"]
        libdir = (self.pdk_root / "ciel/sky130/versions" / pdk["revision"]
                  / pdk["variant"] / "libs.ref" / pdk["library"] / "lib")
        libdir.mkdir(parents=True)
        for name in (BASELINE, SUCCESSOR):
            request = f"{name}.request.json"
            shutil.copyfile(ROOT / "timing" / request, self.timing / request)
            report = f"{name}.report.json"
            data = json.loads((ROOT / "timing" / report).read_text())
            for row in data["corners"]:
                stem = f"{pdk['library']}__{row['corner']}"
                contents = f"library ({stem}) {{}}\n".encode()
                (libdir / f"{stem}.lib").write_bytes(contents)
                row["deck"]["content_hash"] = "sha256:" + hashlib.sha256(contents).hexdigest()
            (self.timing / report).write_text(json.dumps(data))

    def read(self, name, kind):
        return json.loads((self.timing / f"{name}.{kind}.json").read_text())

    def write(self, name, kind, data):
        (self.timing / f"{name}.{kind}.json").write_text(json.dumps(data))

    def compare(self):
        return subprocess.run(
            [sys.executable, str(self.timing / "compare-sta.py")],
            env={**os.environ, "PDK_ROOT": str(self.pdk_root)},
            capture_output=True, text=True, check=False,
        )

    def assert_rejected(self, message):
        result = self.compare()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("[FAIL] " + message, result.stdout)
        self.assertNotIn("| corner |", result.stdout)

    def test_matching_reports_print_both_tables(self):
        result = self.compare()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("| corner |"), 2)

    def test_io_constraints_are_checked_even_when_reports_match(self):
        for name, delay in ((BASELINE, "input_delay_ns"), (SUCCESSOR, "output_delay_ns")):
            with self.subTest(request=name, delay=delay):
                original = self.read(name, "request")
                changed = {**original, "constraints": {**original["constraints"], delay: 5}}
                self.write(name, "request", changed)
                self.assert_rejected("baseline: request constraints" if name == BASELINE
                                     else "clk20ns: request constraints")
                self.write(name, "request", original)

    def test_report_coverage_is_checked_for_both_netlists(self):
        baseline = self.read(BASELINE, "report")
        corner = baseline["corners"][-1]
        corner["constraint_completeness"]["unclocked_registers"]["count"] = 1
        self.write(BASELINE, "report", baseline)
        self.assert_rejected(f"baseline: {corner['corner']} unclocked_registers")

        successor = self.read(SUCCESSOR, "report")
        corner = successor["corners"][0]
        corner["constraint_completeness"]["unconstrained_endpoints"]["count"] = 0
        self.write(SUCCESSOR, "report", successor)
        self.assert_rejected(f"clk20ns: {corner['corner']} unconstrained_endpoints")

    def test_deck_from_a_different_corner_is_rejected(self):
        report = self.read(SUCCESSOR, "report")
        typical, fast = report["corners"][0], report["corners"][-1]
        typical["deck"] = fast["deck"]
        self.write(SUCCESSOR, "report", report)
        self.assert_rejected(f"clk20ns: {typical['corner']} Liberty name")

    def test_matching_report_hashes_cannot_override_the_pinned_liberty(self):
        for name in (BASELINE, SUCCESSOR):
            report = self.read(name, "report")
            typical = report["corners"][0]
            typical["deck"]["content_hash"] = "sha256:" + "0" * 64
            self.write(name, "report", report)
        result = self.compare()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for label in ("baseline", "clk20ns"):
            self.assertIn(f"[FAIL] {label}: {typical['corner']} Liberty SHA-256", result.stdout)
        self.assertNotIn("| corner |", result.stdout)


if __name__ == "__main__":
    unittest.main()

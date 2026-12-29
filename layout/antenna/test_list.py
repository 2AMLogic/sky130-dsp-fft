"""Tests for list.py on a hand-written report and DEF. Standard library only."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LIST = Path(__file__).with_name("list.py")
PASSES = Path(__file__).with_name("passes.py")

REPORT = """\
Net: u/a[1]
  Pin:   u/_1_/D (sky130_fd_sc_hd__dfxtp_1)
    Layer: met2
      Partial area ratio:  186.29
      Required ratio:    0.00 (Gate area) 
      Cumulative area ratio:  257.62
      Required ratio:    0.00 (Cumulative area) 
      Partial area ratio:  928.91
      Required ratio:  400.00 (Side area) (VIOLATED)
      Cumulative area ratio:  930.00
      Required ratio:    0.00 (Cumulative side area) 

Net: ok
  Pin:   u/_2_/A (sky130_fd_sc_hd__inv_1)
    Layer: met1
      Partial area ratio:    1.00
      Required ratio:  400.00 (Side area) 
"""

DEF = """\
NETS 1 ;
    - u/a\\[1\\] ( u/_1_ D ) ( ANTENNA_7 DIODE ) ( u/_3_ Q )
      + ROUTED met1 ( 1 2 ) ( 3 * ) ;
END NETS
"""


class ListTest(unittest.TestCase):
    def run_list(self, *args):
        with tempfile.TemporaryDirectory() as tmp:
            report, design = Path(tmp, "r.rpt"), Path(tmp, "d.def")
            report.write_text(REPORT)
            design.write_text(DEF)
            return subprocess.run(
                [sys.executable, str(LIST), str(report), "--def", str(design), *args],
                capture_output=True,
                text=True,
            )

    def test_lists_only_violations_with_diode_count(self):
        result = self.run_list("--expect-nets", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "# nets=1 pins=1 rows=1")
        self.assertEqual(
            lines[2].split("\t"),
            ["u/a[1]", "u/_1_", "sky130_fd_sc_hd__dfxtp_1", "D", "met2",
             "partial_side_area", "928.91", "400.0", "1"],
        )

    def test_count_mismatch_fails(self):
        result = self.run_list("--expect-nets", "2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected 2", result.stderr)


class PassesTest(unittest.TestCase):
    def run_passes(self, found):
        log = (
            "===KLT_ANTENNA_CANDIDATES_BEGIN===\n" + REPORT
            + f"[INFO ANT-0002] Found {found} net violations.\n"
            + "===KLT_ANTENNA_CANDIDATES_END===\n"
            + "[WARNING GRT-0243] Unable to repair antennas on net with diodes.\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "stdout.log")
            path.write_text(log)
            return subprocess.run(
                [sys.executable, "-B", str(PASSES), str(path)],
                capture_output=True,
                text=True,
            )

    def test_lists_candidates_and_engine_messages(self):
        result = self.run_passes(1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("GRT-0243", result.stdout)
        self.assertEqual(result.stdout.splitlines()[-1], "u/a[1]\t1")

    def test_disagreement_with_engine_count_fails(self):
        self.assertNotEqual(self.run_passes(2).returncode, 0)


if __name__ == "__main__":
    unittest.main()

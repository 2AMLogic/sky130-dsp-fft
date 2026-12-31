"""Tests for the antenna scripts on hand-written inputs. Standard library only."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LIST = Path(__file__).with_name("list.py")
COMPARE = Path(__file__).with_name("compare.py")
CHECK = Path(__file__).with_name("check.sh")
PASSES = Path(__file__).with_name("passes.py")

REPORT = """\
Net: u/a\\[1\\]
  Pin:   u/_1_\\[0\\]/D\\[0\\] (sky130_fd_sc_hd__dfxtp_1)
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
COMPONENTS 2 ;
    - u/_1_\\[0\\] sky130_fd_sc_hd__dfxtp_1 + PLACED ( 0 0 ) N ;
    - u/_2_ sky130_fd_sc_hd__inv_1 + PLACED ( 100 0 ) N ;
END COMPONENTS
NETS 2 ;
    - u/a\\[1\\] ( u/_1_\\[0\\] D[0] ) ( ANTENNA_7 DIODE ) ( u/_3_ Q )
      + ROUTED met1 ( 1 2 ) ( 3 * ) ;
    - ok ( u/_2_ A ) ;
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
            [r"u/a\[1\]", r"u/_1_\[0\]", "sky130_fd_sc_hd__dfxtp_1", r"D\[0\]", "met2",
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


class CompareTest(unittest.TestCase):
    def run_compare(self, label, order):
        design = (
            "COMPONENTS 1 ;\n    - U sky130_fd_sc_hd__and2_1 + PLACED ( 0 0 ) N ;\nEND COMPONENTS\n"
            "NETS 1 ;\n    - n ( U A1 ) ( U A2 ) ( D X ) ;\nEND NETS\n"
        )
        ratio = {"A1": 500, "A2": 100}
        # The comparison also accepts pin-only lines and floating-point limits.
        report = "Net: n\n" + "".join(
            f"  Pin:   U/{pin}\n    Layer: met1\n      Partial area ratio: {ratio[pin]}\n"
            "      Required ratio: 4e2 (Side area)\n"
            for pin in order
        )
        return self.compare_rows(design, report, [self.gate(label)])[0]

    def gate(self, label, x=1, layer="met1"):
        level = {"layer": layer, "verdict": "violate", "antenna_ratio": 450, "antenna_ratio_max": 400}
        return {"gate_id": label, "net": label, "antenna_verdict": "violate",
                "bbox": {"left": x, "bottom": 1}, "levels": [level]}

    def compare_rows(self, design, report, gates):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp, name) for name in ("s.json", "d.def", "r.rpt")]
            for path, text in zip(paths, (json.dumps({"gates_not_passing": gates}), design, report)):
                path.write_text(text)
            result = subprocess.run(
                [sys.executable, str(COMPARE), *map(str, paths)], capture_output=True, text=True
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return [line.split("\t") for line in result.stdout.splitlines()[1:]]

    def test_selected_nets_include_passing_and_violating_side_ratios(self):
        report = "Net: ignored\n  Partial area ratio: unreadable\n" + REPORT
        rows = self.compare_rows(DEF, report, [self.gate("D[0]", layer="met2"), self.gate("A", x=101)])
        self.assertEqual([row[1:5] + row[7:] for row in rows], [
            ["u/_1_[0]", "u/a[1]", "D[0]", "met2", "928.91", "400.0"],
            ["u/_2_", "ok", "A", "met1", "1.0", "400.0"],
        ])

    def test_ratio_follows_the_labelled_pin_in_either_order(self):
        for order in (("A1", "A2"), ("A2", "A1")):
            row = self.run_compare("A1,X", order)
            self.assertEqual(row[2:4] + row[7:], ["n", "A1", "500.0", "400.0"])

    def test_two_labelled_pins_are_reported_as_ambiguous(self):
        for order in (("A1", "A2"), ("A2", "A1")):
            row = self.run_compare("A1,A2,X", order)
            self.assertEqual(row[2:4] + row[7:], ["n,n", "A1,A2", "ambiguous", "ambiguous"])


class CheckTest(unittest.TestCase):
    """check.sh against a stand-in `openroad` on PATH."""

    def run_check(self, body):
        with tempfile.TemporaryDirectory() as tmp:
            fake, design, report = Path(tmp, "openroad"), Path(tmp, "d.def"), Path(tmp, "out.rpt")
            fake.write_text("#!/usr/bin/env bash\n" + body)
            fake.chmod(0o755)
            design.write_text(DEF)
            report.write_text("stale\n")
            env = dict(os.environ, PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}")
            result = subprocess.run(
                ["bash", str(CHECK), str(design), str(report)], capture_output=True, text=True, env=env
            )
            text = report.read_text() if report.exists() else None
            leftovers = sorted(p.name for p in Path(tmp).glob(".antenna-check.*"))
        self.assertEqual(leftovers, [])
        return result.returncode, text

    # Writes a report to the path named in the script (the last argument).
    WRITE = '''out="$(sed -n 's/.*-report_file {\\(.*\\)}$/\\1/p' "${@: -1}")"\necho fresh >"$out"\n'''

    def test_completed_run_publishes_the_report(self):
        self.assertEqual(self.run_check(self.WRITE + "echo ===DONE===\n"), (0, "fresh\n"))

    def test_failure_with_zero_exit_leaves_no_report(self):
        for body in ("echo Error\n", self.WRITE, "echo ===DONE===\n", self.WRITE + "exit 1\n"):
            code, text = self.run_check(body)
            self.assertNotEqual(code, 0, body)
            self.assertIsNone(text, body)


if __name__ == "__main__":
    unittest.main()

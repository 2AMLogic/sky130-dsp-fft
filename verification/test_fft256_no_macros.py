"""Verify the FFT256 synthesis report and exercise both rejection paths."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_fft256_smoke import check_no_macros


class TestFFT256NoMacros(unittest.TestCase):
    def assert_rejected(self, report, diagnostic):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fft256.synth.report.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, diagnostic):
                check_no_macros(path)

    def test_committed_report_uses_only_standard_cells(self):
        check_no_macros()

    def test_every_committed_report_uses_only_standard_cells(self):
        # check_no_macros() reads the report of the netlist the route was
        # built from; the other mappings, the successors of issue #374
        # among them, get the same check here
        reports = sorted(Path(__file__).resolve().parents[1].glob("synth/fft256*.synth.report.json"))
        self.assertIn("fft256.en32.synth.report.json", [p.name for p in reports])
        self.assertIn("fft256.en32.clk20ns.synth.report.json", [p.name for p in reports])
        for report in reports:
            with self.subTest(report=report.name):
                check_no_macros(report)

    def test_rejects_nonzero_macro_count(self):
        self.assert_rejected(
            {
                "macro_instance_count": 1,
                "instance_counts_by_type": {"sky130_fd_sc_hd__buf_1": 3},
            },
            r"macro_instance_count=1",
        )

    def test_rejects_cell_outside_hd_library(self):
        self.assert_rejected(
            {
                "macro_instance_count": 0,
                "instance_counts_by_type": {"sky130_fd_sc_hs__buf_1": 1},
            },
            r"sky130_fd_sc_hs__buf_1",
        )

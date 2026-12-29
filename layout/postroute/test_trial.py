"""Refusal paths of trial.py, on small fixtures."""

import json
import tempfile
import unittest
from pathlib import Path

import postroute
import trial


class CheckStage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage = Path(tmp.name)
        (self.stage / "netlist.v").write_text("module fft256_stream; endmodule\n")
        self.sha = postroute.sha256(self.stage / "netlist.v")
        request = json.loads((postroute.ROOT / "layout/pnr_request.json").read_text())
        self.request = dict(request, netlist="netlist.v")
        self.write("pnr_request.json", self.request)
        self.response = {"status": "ok", "stage_reached": "route"}
        self.write("response.json", self.response)

    def write(self, name, doc):
        (self.stage / name).write_text(json.dumps(doc))

    def test_finished_route_of_the_named_netlist_passes(self):
        self.assertEqual(trial.check_stage(self.stage, self.sha), self.response)

    def test_other_netlist_is_refused(self):
        with self.assertRaisesRegex(SystemExit, "SHA-256"):
            trial.check_stage(self.stage, "0" * 64)

    def test_changed_setting_is_refused(self):
        self.write("pnr_request.json", dict(self.request, seed=2))
        with self.assertRaisesRegex(SystemExit, "differs"):
            trial.check_stage(self.stage, self.sha)

    def test_unfinished_route_is_refused(self):
        self.write("response.json", {"status": "failed", "stage_reached": "cts"})
        with self.assertRaisesRegex(SystemExit, "did not finish"):
            trial.check_stage(self.stage, self.sha)


class Paths(unittest.TestCase):
    def test_marked_lines_are_read_by_label(self):
        log = "noise\nKLT349\tworst\t-1.5000\ta/Q\tb/D\nKLT349\tenable\t-2.0000\tc/Q\td/DE\nKLT349CLASS enable 7\n"
        self.assertEqual(trial.paths(log), {
            "worst": [{"slack_ns": -1.5, "startpoint": "a/Q", "endpoint": "b/D"}],
            "enable": [{"slack_ns": -2.0, "startpoint": "c/Q", "endpoint": "d/DE", "endpoints_in_class": 7}],
        })

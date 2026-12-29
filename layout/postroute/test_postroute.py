"""Refusal paths of postroute.py and smoke.py, on small fixtures.

    python3 -m unittest discover -s layout/postroute
"""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import postroute
import smoke

ERROR = "SDF ERROR: /w/klt_sdf_safe.sdf:7: Could not find intermodpath!"
VPI = smoke.VPI_HEAD + "\n\tport1 = a, port1_has_index = 1, port1_bit_index = 0\n"
UNMATCHED = "SDF ERROR: /w/klt_sdf_safe.sdf:9: Unable to find _9_ in scope tb."
REFUSAL = "SDF back-annotation did not fully apply: {} diagnostic(s) in the icarus transcript"


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)


class Reference(Fixture):
    def test_working_copy_must_be_the_head_blob(self):
        ref = self.tmp / "ref.v"
        ref.write_text("committed\n")
        git = ["git", "-C", str(self.tmp), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
        for args in (["init", "-q"], ["add", "ref.v"], ["commit", "-qm", "ref"]):
            subprocess.run(git + args, check=True)
        postroute.require_committed(self.tmp, [ref])
        ref.write_text("rerun\n")
        with self.assertRaisesRegex(SystemExit, "differs from the committed"):
            postroute.require_committed(self.tmp, [ref])


class Evidence(Fixture):
    complete_coverage = {
        "annotated": 2, "eligible": 2, "unannotated": 0, "opensta_partially_unannotated_drivers": 0,
        "opensta_unannotated_drivers_by_category": {"loaded": 0, "not_an_instance_output": 0},
    }

    def test_incomplete_coverage_keeps_the_previous_record(self):
        path = self.tmp / "evidence.json"
        path.write_text("previous\n")
        cov = dict(self.complete_coverage, annotated=1, unannotated=1)
        with self.assertRaisesRegex(SystemExit, "1 of 2 eligible"):
            postroute.publish(path, {"coverage": cov})
        self.assertEqual(path.read_text(), "previous\n")
        cov = self.complete_coverage
        postroute.publish(path, {"coverage": cov})
        self.assertEqual(json.loads(path.read_text()), {"coverage": cov})

    def test_concurrent_writers_publish_complete_records(self):
        path = self.tmp / "evidence.json"
        previous = {"coverage": self.complete_coverage, "run": 0}
        postroute.publish(path, previous)
        records = [{"coverage": self.complete_coverage, "run": run} for run in (1, 2)]
        ready = Barrier(2, action=lambda: self.assertEqual(json.loads(path.read_text()), previous))
        replace = Path.replace

        def replace_together(source, destination):
            # Both writers have finished writing before either renames its file.
            ready.wait(timeout=5)
            replaced = replace(source, destination)
            self.assertIn(json.loads(destination.read_text()), records)
            return replaced

        with patch.object(Path, "replace", replace_together), ThreadPoolExecutor(max_workers=2) as pool:
            writers = [pool.submit(postroute.publish, path, record) for record in records]
            for writer in writers:
                writer.result()

        self.assertIn(json.loads(path.read_text()), records)
        self.assertEqual(list(self.tmp.iterdir()), [path])


class SmokeRun(Fixture):
    """A finished 16-sample run in a work directory, as `--collect` finds it."""

    previous = '{"previous": true}\n'

    def setUp(self):
        super().setUp()
        self.corner = "tt_025C_1v80"
        self.netlist = self.tmp / f"{smoke.TOP}.asbuilt.v"
        self.netlist.write_text("module fft256_stream; endmodule\n")
        self.netlist_sha = postroute.sha256(self.netlist)
        self.sdf = self.tmp / f"{smoke.TOP}.{self.corner}.sdf"
        self.sdf.write_text("(DELAYFILE)\n")
        (self.tmp / "evidence.json").write_text(json.dumps({
            "netlist": {"sha256": self.netlist_sha},
            "corners": {self.corner: {"sdf_sha256": postroute.sha256(self.sdf)}},
        }))
        run = self.tmp / "smoke"
        out = run / ".klt/functional-verification"
        out.mkdir(parents=True)
        self.staged_netlist = run / self.netlist.name
        self.staged_netlist.write_bytes(self.netlist.read_bytes())
        bench = b"module tb_sdf_smoke; endmodule\n"
        (self.tmp / "tb_sdf_smoke.v").write_bytes(bench)
        (run / "tb_sdf_smoke.v").write_bytes(bench)
        # KLT annotates the snapshot directly when it has no bus-port arcs to split.
        (out / "klt_sdf_snapshot.sdf").write_bytes(self.sdf.read_bytes())
        (run / "request.json").write_text(json.dumps({
            "options": {"sdf": {"file": str(self.sdf)}},
            "testbench": {"plusargs": ["+cycles=16"]},
        }))
        (run / "tools.json").write_text(json.dumps({"klt": "test", "icarus": "test"}))
        (run / "klt.stdout").write_text(json.dumps({"status": "pass", "environment": {"sdf": {}}}))
        (out / "build_icarus.log").write_text("")
        (out / "test_icarus.log").write_text(
            "ocnt0_delay_after_clk_ns=2.000\ncycles=16 accepted=16\nSDF_SMOKE_PASS\n")
        self.record = self.tmp / "smoke.json"
        self.record.write_text(self.previous)

    def run_smoke(self, *args, version_command=None):
        with (patch.multiple(smoke, ASBUILT=self.netlist, HERE=self.tmp),
              patch.object(sys, "argv", ["smoke.py", str(self.tmp), *args]),
              patch.object(smoke, "output", return_value="fixture 1", side_effect=version_command),
              patch.object(smoke, "pdk", side_effect=AssertionError("unexpected simulation")),
              redirect_stdout(io.StringIO())):
            smoke.main()


class SmokeIdentity(SmokeRun):
    def test_collect_records_the_netlist_digest_from_extraction(self):
        self.run_smoke("--collect")
        self.assertEqual(json.loads(self.record.read_text())["netlist_sha256"], self.netlist_sha)

    def test_both_modes_reject_a_modified_source_netlist(self):
        self.netlist.write_text("modified\n")
        for args in ((), ("--collect",)):
            with self.subTest(args=args):
                with self.assertRaisesRegex(SystemExit, "netlist SHA-256"):
                    self.run_smoke(*args)
                self.assertEqual(self.record.read_text(), self.previous)

    def test_simulate_checks_the_staged_netlist_before_running_klt(self):
        def version_after_edit(_):
            self.netlist.write_text("modified\n")
            return "fixture 1"

        with self.assertRaisesRegex(SystemExit, "netlist SHA-256"):
            self.run_smoke(version_command=version_after_edit)
        self.assertEqual(self.record.read_text(), self.previous)

    def test_collect_rejects_a_modified_staged_netlist(self):
        self.staged_netlist.write_text("modified\n")
        with self.assertRaisesRegex(SystemExit, "netlist SHA-256"):
            self.run_smoke("--collect")
        self.assertEqual(self.record.read_text(), self.previous)


class SmokeVerdict(SmokeRun):
    def test_failed_report_keeps_the_previous_record(self):
        (self.tmp / "smoke/klt.stdout").write_text(json.dumps({
            "status": "fail", "environment": {"sdf": {}},
            "tests": [{"error_message": "vvp exited with status 42"}]}))
        for args in (("--collect",), ()):
            with self.subTest(args=args), patch.object(smoke, "simulate"):
                with self.assertRaisesRegex(SystemExit, "status 42"):
                    self.run_smoke(*args)
                self.assertEqual(self.record.read_text(), self.previous)

    def append_to_transcript(self, text):
        with open(self.tmp / "smoke/.klt/functional-verification/test_icarus.log", "a") as log:
            log.write(text)

    def test_file_names_may_hold_spaces(self):
        self.append_to_transcript(
            "SDF WARNING: /w/space case/a.sdf:1: TIMINGCHECK not supported.\n"
            "/w/space case/run/tb_sdf_smoke.v:55: $finish called at 400000 (1ps)\n")
        self.run_smoke("--collect")
        self.assertNotEqual(self.record.read_text(), self.previous)

    def test_unrelated_line_around_an_expected_one_fails(self):
        for line in ("ERROR: x.v:1: $finish called at 4 (1ps)\n",
                     "SDF WARNING: a.sdf:2: Unable to find _9_. TIMINGCHECK not supported.\n"):
            with self.subTest(line=line):
                self.append_to_transcript(line)
                with self.assertRaisesRegex(SystemExit, "smoke failed"):
                    self.run_smoke("--collect")
                self.assertEqual(self.record.read_text(), self.previous)


class Refusal(unittest.TestCase):
    rejected = {"input_port_bit_source": 1, "internal_bus_bit_source": 0, "other": []}
    transcript = f"{ERROR}\n{VPI}SDF WARNING: x.sdf:1: TIMINGCHECK not supported.\n"

    def test_rejected_delay_under_a_path_with_a_space(self):
        line = ERROR.replace("/w/", "/w/space case/")
        self.assertTrue(smoke.REJECTED.fullmatch(line))

    def check(self, count, build="", rejected=rejected):
        return smoke.check_refusal(REFUSAL.format(count), [build], self.transcript, rejected)

    def test_tolerated_diagnostics_account_for_the_refusal(self):
        self.assertEqual(self.check(2), [])

    def test_diagnostic_in_the_build_log_fails(self):
        self.assertIn(UNMATCHED, self.check(3, build=UNMATCHED + "\n"))

    def test_unaccounted_count_fails(self):
        self.assertTrue(self.check(3))

    def test_refusal_without_a_rejected_delay_fails(self):
        self.assertTrue(self.check(2, rejected=dict(self.rejected, input_port_bit_source=0)))

    def test_other_refusal_fails(self):
        self.assertTrue(smoke.check_refusal("build failed", [""], "", self.rejected))


class Stimulus(Fixture):
    def test_transcript_must_match_a_positive_request(self):
        self.assertTrue(smoke.check_stimulus("cycles=16 accepted=16 x\n", 16))
        for transcript, cycles in (("cycles=0 accepted=0\n", 0), ("cycles=16 accepted=16\n", 64),
                                   ("cycles=16 accepted=15\n", 16), ("", 16)):
            with self.assertRaises(SystemExit):
                smoke.check_stimulus(transcript, cycles)

    def test_record_comes_from_the_saved_request(self):
        request = {"options": {"sdf": {"file": "/w/fft256_stream.tt_025C_1v80.sdf"}},
                   "testbench": {"plusargs": ["+cycles=16"]}}
        (self.tmp / "request.json").write_text(json.dumps(request))
        self.assertEqual(smoke.requested(self.tmp, None, None), ("tt_025C_1v80", 16))
        for corner, cycles in ((None, 64), ("ss_100C_1v60", None)):
            with self.assertRaisesRegex(SystemExit, "disagrees"):
                smoke.requested(self.tmp, corner, cycles)


if __name__ == "__main__":
    unittest.main()

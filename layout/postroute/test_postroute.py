"""Refusal paths of postroute.py and smoke.py, on small fixtures.

    python3 -m unittest discover -s layout/postroute
"""

import io
import json
import os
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


# Stands in for `klt functional-verification`: compiles nothing, runs `vvp` off
# PATH as klt does, and leaves the report and files prepared by the test.
FAKE_KLT = """#!{python}
import pathlib, shutil, subprocess, sys
fake = pathlib.Path({fake!r})
out = pathlib.Path(".klt/functional-verification").resolve()
out.mkdir(parents=True)
subprocess.run(["vvp", str(out / "sim.vvp")])
for name in ("klt_sdf_snapshot.sdf", "build_icarus.log", "test_icarus.log"):
    shutil.copy(fake / name, out / name)
sys.stdout.write((fake / "stdout").read_text())
sys.stderr.write((fake / "stderr").read_text())
"""


class SmokeRun(Fixture):
    """A 16-sample run against stand-ins for `klt` and `vvp`, in a work
    directory whose name holds a space."""

    previous = '{"previous": true}\n'

    def setUp(self):
        super().setUp()
        corner = "tt_025C_1v80"
        self.work = self.tmp / "space case"
        self.work.mkdir()
        self.netlist = self.tmp / f"{smoke.TOP}.asbuilt.v"
        self.netlist.write_text("module fft256_stream; endmodule\n")
        self.netlist_sha = postroute.sha256(self.netlist)
        sdf = self.work / f"{smoke.TOP}.{corner}.sdf"
        sdf.write_text("(DELAYFILE)\n")
        (self.tmp / "evidence.json").write_text(json.dumps({
            "netlist": {"sha256": self.netlist_sha},
            "corners": {corner: {"sdf_sha256": postroute.sha256(sdf)}},
        }))
        (self.tmp / "tb_sdf_smoke.v").write_text("module tb_sdf_smoke; endmodule\n")
        self.fake = self.tmp / "fake"
        self.fake.mkdir()
        self.report({"status": "pass", "environment": {"sdf": {}}})
        (self.fake / "klt_sdf_snapshot.sdf").write_bytes(sdf.read_bytes())
        (self.fake / "build_icarus.log").write_text("")
        (self.fake / "test_icarus.log").write_text(
            "ocnt0_delay_after_clk_ns=2.000\ncycles=16 accepted=16\nSDF_SMOKE_PASS\n")
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for name, text in (("klt", FAKE_KLT.format(python=sys.executable, fake=str(self.fake))),
                           ("vvp", '#!/bin/sh\nexit "${FAKE_VVP_EXIT:-0}"\n')):
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        env = patch.dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        env.start()
        self.addCleanup(env.stop)
        self.record = self.tmp / "smoke.json"
        self.record.write_text(self.previous)

    def report(self, stdout=None, stderr=None):
        for name, doc in (("stdout", stdout), ("stderr", stderr)):
            (self.fake / name).write_text("" if doc is None else json.dumps(doc))

    def run_smoke(self, version_command=lambda _: "fixture 1"):
        route = postroute.Route(stream=None, tracked=True, asbuilt=self.netlist, response=None,
                                evidence=self.tmp / "evidence.json", smoke=self.record)
        with (patch.multiple(smoke, selected_route=lambda _: route, HERE=self.tmp),
              patch.object(postroute, "selected_route", lambda _: route),
              patch.object(sys, "argv", ["smoke.py", str(self.work)]),
              patch.object(smoke, "output", side_effect=version_command),
              patch.object(smoke, "pdk", return_value=("fixture", self.tmp)),
              redirect_stdout(io.StringIO())):
            smoke.main()

    def assert_refused(self, message, **kwargs):
        with self.assertRaisesRegex(SystemExit, message):
            self.run_smoke(**kwargs)
        self.assertEqual(self.record.read_text(), self.previous)


class SmokeIdentity(SmokeRun):
    def test_record_holds_the_netlist_digest_from_extraction(self):
        self.run_smoke()
        self.assertEqual(json.loads(self.record.read_text())["netlist_sha256"], self.netlist_sha)

    def test_modified_source_netlist_is_rejected(self):
        self.netlist.write_text("modified\n")
        self.assert_refused("netlist SHA-256")

    def test_staged_netlist_is_checked_before_running_klt(self):
        def version_after_edit(_):
            self.netlist.write_text("modified\n")
            return "fixture 1"

        self.assert_refused("netlist SHA-256", version_command=version_after_edit)


class SmokeVerdict(SmokeRun):
    def refuse_two_net_delays(self):
        """A `klt` refusal that its logs and two tolerated delays account for."""
        log = self.fake / "test_icarus.log"
        vpi = smoke.VPI_HEAD + "\n\tport1 = a, port1_has_index = 1, x\n\tport2 = b\n"
        error = "SDF ERROR: /w/klt_sdf_bus.sdf:7: Could not find intermodpath!\n"
        log.write_text((vpi + error) * 2 + log.read_text())
        self.netlist.write_text("module fft256_stream;\n  input [1:0] a;\nendmodule\n")
        evidence = json.loads((self.tmp / "evidence.json").read_text())
        evidence["netlist"]["sha256"] = postroute.sha256(self.netlist)
        (self.tmp / "evidence.json").write_text(json.dumps(evidence))
        self.report(stderr={"error": {"message": REFUSAL.format(4), "sdf": {}}})

    def test_accounted_refusal_of_a_successful_run_is_recorded(self):
        self.refuse_two_net_delays()
        self.run_smoke()
        record = json.loads(self.record.read_text())
        self.assertEqual(record["rejected_interconnect_arcs"]["input_port_bit_source"], 2)

    def test_failed_simulator_under_a_refusal_keeps_the_previous_record(self):
        self.refuse_two_net_delays()
        with patch.dict(os.environ, FAKE_VVP_EXIT="42"):
            self.assert_refused("exit statuses \\['42'\\]")

    def test_unobserved_simulator_keeps_the_previous_record(self):
        klt = self.tmp / "bin/klt"
        klt.write_text(klt.read_text().replace('["vvp",', '["true",'))
        self.assert_refused("exit statuses \\[\\]")

    def test_failed_report_keeps_the_previous_record(self):
        self.report({"status": "fail", "environment": {"sdf": {}},
                     "tests": [{"error_message": "vvp exited with status 42"}]})
        self.assert_refused("status 42")

    def append_to_transcript(self, text):
        with open(self.fake / "test_icarus.log", "a") as log:
            log.write(text)

    def test_file_names_may_hold_spaces(self):
        self.append_to_transcript(
            "SDF WARNING: /w/space case/a.sdf:1: TIMINGCHECK not supported.\n"
            "/w/space case/run/tb_sdf_smoke.v:55: $finish called at 400000 (1ps)\n")
        self.run_smoke()
        self.assertNotEqual(self.record.read_text(), self.previous)

    def test_unrelated_line_around_an_expected_one_fails(self):
        transcript = (self.fake / "test_icarus.log").read_text()
        for line in ("ERROR: x.v:1: $finish called at 4 (1ps)\n",
                     "SDF WARNING: a.sdf:2: Unable to find _9_. TIMINGCHECK not supported.\n"):
            with self.subTest(line=line):
                (self.fake / "test_icarus.log").write_text(transcript + line)
                self.assert_refused("smoke failed")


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


if __name__ == "__main__":
    unittest.main()

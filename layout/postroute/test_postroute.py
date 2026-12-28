"""Refusal paths of postroute.py and smoke.py, on small fixtures.

    python3 -m unittest discover -s layout/postroute
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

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
    def test_incomplete_coverage_keeps_the_previous_record(self):
        path = self.tmp / "evidence.json"
        path.write_text("previous\n")
        cov = {"annotated": 1, "eligible": 2, "unannotated": 1, "opensta_partially_unannotated_drivers": 0,
               "opensta_unannotated_drivers_by_category": {"loaded": 0, "not_an_instance_output": 0}}
        with self.assertRaisesRegex(SystemExit, "1 of 2 eligible"):
            postroute.publish(path, {"coverage": cov})
        self.assertEqual(path.read_text(), "previous\n")
        cov.update(annotated=2, unannotated=0)
        postroute.publish(path, {"coverage": cov})
        self.assertEqual(json.loads(path.read_text()), {"coverage": cov})


class Refusal(unittest.TestCase):
    rejected = {"input_port_bit_source": 1, "internal_bus_bit_source": 0, "other": []}
    transcript = f"{ERROR}\n{VPI}SDF WARNING: x.sdf:1: TIMINGCHECK not supported.\n"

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

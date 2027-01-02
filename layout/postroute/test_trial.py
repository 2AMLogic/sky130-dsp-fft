"""Refusal paths of trial.py, on small fixtures."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        self.response = {"status": "ok", "stage_reached": "route",
                         "provenance": {"input": {"content_hash": f"sha256:{self.sha}"}}}
        self.write("response.json", self.response)

    def write(self, name, doc):
        (self.stage / name).write_text(json.dumps(doc))

    def test_finished_route_of_the_named_netlist_passes(self):
        self.assertEqual(trial.check_stage(self.stage, self.sha), self.response)

    def test_other_netlist_is_refused(self):
        with self.assertRaisesRegex(SystemExit, "SHA-256"):
            trial.check_stage(self.stage, "0" * 64)

    def test_pipeline4_response_cannot_describe_the_committed_netlist(self):
        netlist = self.stage / "netlist.v"
        netlist.unlink()
        netlist.symlink_to(postroute.ROOT / "netlist/fft256_stream.sky130_fd_sc_hd.v")
        response = postroute.ROOT / "layout/trial/pipeline4/pnr_response.json"
        (self.stage / "response.json").write_bytes(response.read_bytes())
        with self.assertRaisesRegex(SystemExit, "content_hash"):
            trial.check_stage(self.stage, postroute.sha256(netlist))

    def test_missing_batch_input_hash_is_refused(self):
        for provenance in ({}, {"input": None}, {"input": {}}):
            with self.subTest(provenance=provenance):
                self.write("response.json", dict(self.response, provenance=provenance))
                with self.assertRaisesRegex(SystemExit, "content_hash"):
                    trial.check_stage(self.stage, self.sha)

    def test_changed_setting_is_refused(self):
        self.write("pnr_request.json", dict(self.request, seed=2))
        with self.assertRaisesRegex(SystemExit, "differs"):
            trial.check_stage(self.stage, self.sha)

    def test_unfinished_route_is_refused(self):
        self.write("response.json", {"status": "failed", "stage_reached": "cts"})
        with self.assertRaisesRegex(SystemExit, "did not finish"):
            trial.check_stage(self.stage, self.sha)


class TrialDestinations(unittest.TestCase):
    def test_protected_destinations_are_refused_before_writing(self):
        for kept, held in (("out", "pnr_response.json"), ("revisions/r1", "artifacts.manifest.json")):
            with self.subTest(kept=kept):
                self.check_refused(kept, held)

    def test_revision_directory_is_protected_before_it_exists_and_through_its_own_link(self):
        for linked in (False, True):
            with self.subTest(linked=linked), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "layout").mkdir()
                revisions = root / "layout/revisions"
                target = revisions
                if linked:
                    target = root / "elsewhere"
                    target.mkdir()
                    revisions.symlink_to(target, target_is_directory=True)
                before = set(root.rglob("*"))
                for path in (revisions, revisions / "r1/evidence.json", target / "r1/evidence.json"):
                    for work, evidence in ((path, root / "evidence.json"), (root / "work", path)):
                        self.refuse(root, work, evidence)
                        self.assertEqual(set(root.rglob("*")), before)

    def test_evidence_directory_redirected_during_timing_does_not_reach_a_revision(self):
        response = {"corners": [], "engine_version": "stub",
                    "environment": {"remote": dict.fromkeys(("job_id", "runner_klt_version", "client_klt_version"))}}
        for replaced in ("a symlink in the path", "the directory itself"):
            with self.subTest(replaced=replaced), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                revision = root / "layout/revisions/r1"
                scratch, run = root / "scratch", root / "stage/.klt/place-and-route"
                for directory in (revision, scratch, run):
                    directory.mkdir(parents=True)
                for path in (revision / "summary.json", run / f"{trial.TOP}.def", run / f"{trial.TOP}.v"):
                    path.write_text("original")
                latest = root / "latest"
                latest.symlink_to(scratch, target_is_directory=True)

                def time_route(work, *args, **kwargs):
                    for corner in postroute.CORNERS:
                        (work / f"sta_{corner}.log").write_text("")
                    moved = latest
                    if replaced == "the directory itself":
                        moved = scratch
                        scratch.rmdir()
                    else:
                        latest.unlink()
                    moved.symlink_to(revision, target_is_directory=True)
                    return {"tools": {}, "pdk": {}, "rc": {}, "spef": {}, "constraints": {},
                            "corners": {},
                            "coverage": {"annotated": 1, "eligible": 1, "unannotated": 0,
                                         "opensta_partially_unannotated_drivers": 0,
                                         "opensta_unannotated_drivers_by_category": {
                                             "loaded": 0, "not_an_instance_output": 0}}}

                argv = ["trial.py", str(root / "stage"), str(root / "work"), "--netlist-sha256", "0" * 64,
                        "--evidence", str(latest / "summary.json")]
                with mock.patch.object(trial, "ROOT", root), mock.patch.object(sys, "argv", argv), \
                        mock.patch.object(trial, "check_stage", return_value=response), \
                        mock.patch.object(postroute, "output", return_value="stub 0"), \
                        mock.patch.object(postroute, "time_route", side_effect=time_route), \
                        contextlib.redirect_stdout(io.StringIO()):
                    if replaced == "the directory itself":
                        with self.assertRaisesRegex(SystemExit, "outside layout/out and layout/revisions"):
                            trial.main()
                    else:
                        trial.main()
                        self.assertTrue(json.loads((scratch / "summary.json").read_text())["trial"])
                self.assertEqual((revision / "summary.json").read_text(), "original")

    def test_revisions_of_another_checkout_are_protected_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, other = Path(tmp) / "a", Path(tmp) / "b"
            root.mkdir()
            subprocess.run(["git", "init", "-q", str(other)], check=True)
            path = other / "layout/revisions/r1/evidence.json"
            for work, evidence in ((path, root / "evidence.json"), (root / "work", path)):
                self.refuse(root, work, evidence)
            self.assertFalse((other / "layout").exists())

    def refuse(self, root, work, evidence):
        argv = ["trial.py", str(root / "stage"), str(work), "--netlist-sha256", "0" * 64, "--evidence", str(evidence)]
        with mock.patch.object(trial, "ROOT", root), mock.patch.object(sys, "argv", argv), \
                self.assertRaisesRegex(SystemExit, "outside layout/out and layout/revisions|committed route's evidence"):
            trial.main()

    def check_refused(self, kept, held):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "layout" / kept
            out.mkdir(parents=True)
            alias = root / "alias"
            alias.symlink_to(out, target_is_directory=True)
            response = out / held
            response.write_text("original")
            link_in_out = out / "link"
            link_in_out.symlink_to(root / "elsewhere.json")
            link_to_response = root / "response-link"
            link_to_response.symlink_to(response)
            work = root / "work"
            evidence = root / "evidence.json"
            cases = [(work, alias / response.name), (out, evidence),
                     (work, link_in_out), (work, link_to_response), (alias / "subdir", evidence),
                     (work, root / "layout/postroute/evidence.json")]
            for work_arg, evidence_arg in cases:
                with self.subTest(work=work_arg, evidence=evidence_arg):
                    self.refuse(root, work_arg, evidence_arg)
                    self.assertEqual(response.read_text(), "original")
                    self.assertEqual(set(out.iterdir()), {response, link_in_out})
                    self.assertFalse(work.exists())
                    self.assertFalse(evidence.exists())


class Paths(unittest.TestCase):
    def test_marked_lines_are_read_by_label(self):
        log = "noise\nKLT349\tworst\t-1.5000\ta/Q\tb/D\nKLT349\tenable\t-2.0000\tc/Q\td/DE\nKLT349CLASS enable 7\n"
        self.assertEqual(trial.paths(log), {
            "worst": [{"slack_ns": -1.5, "startpoint": "a/Q", "endpoint": "b/D"}],
            "enable": [{"slack_ns": -2.0, "startpoint": "c/Q", "endpoint": "d/DE", "endpoints_in_class": 7}],
        })

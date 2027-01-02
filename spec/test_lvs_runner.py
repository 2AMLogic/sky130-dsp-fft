"""Exercise LVS report publication with a stub producer and real gzip reports."""

import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPORT = "fft256_stream.lvs.report.json.gz"


class TestLvsRunner(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.lvs = self.root / "lvs"
        self.lvs.mkdir()
        for name in ("lvs/run.sh", "lvs/fft256_stream.lvs.request.json", "layout/revision.py"):
            (self.root / name).parent.mkdir(exist_ok=True)
            shutil.copy2(ROOT / name, self.root / name)
        self.select_tracked_stream()
        uvx = self.root / "uvx"
        uvx.write_text(
            '#!/bin/sh\nset -eu\n'
            'while [ "$1" != "-o" ]; do shift; done\n'
            'cp "$TEST_LVS_REPORT" "$2"\n'
            'exit "$TEST_LVS_EXIT"\n',
            encoding="utf-8",
        )
        uvx.chmod(0o755)
        self.report = self.lvs / REPORT
        self.original = gzip.compress(b'{"status":"match","power_connectivity":{"status":"match"}}')
        self.report.write_bytes(self.original)

    def select_tracked_stream(self):
        """A committed record whose item 2 selects a stream in layout/out."""
        stream = "layout/out/fft256_stream.gds.gz"
        (self.root / stream).parent.mkdir()
        (self.root / stream).write_bytes(b"stream")
        (self.root / "layout/out/fft256_stream.asbuilt.v").write_bytes(b"as-built")
        pin = f"sha256:{hashlib.sha256(b'stream').hexdigest()}"
        (self.root / "manifests").mkdir()
        for name, doc in (
            ("layout/out/pnr_response.json", {"provenance": {"input": {"content_hash": pin}}}),
            ("manifests/item2.json", {"provenance": {"input": {"path": stream, "content_hash": pin}}}),
            ("manifests/sky130-dsp-fft.json",
             {"evidence": {"2": {"file": "manifests/item2.json", "content_hash": pin}}}),
        ):
            (self.root / name).write_text(json.dumps(doc), encoding="utf-8")
        git = ["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
        for args in (["init", "-q"], ["add", "layout", "manifests"], ["commit", "-qm", "a route"]):
            subprocess.run(git + args, check=True)

    def run_lvs(self, verdicts, *, force=True, producer_exit=0, layout=b"stream", reference=b"as-built"):
        candidate = self.root / "candidate.gz"
        read = hashlib.sha256(layout).hexdigest()
        verdicts = {**verdicts, "reference": {}, "provenance": {"input": {"content_hash": f"sha256:{read}"}},
                    "environment": {"layout_sha256": read, "reference_sha256": hashlib.sha256(reference).hexdigest()}}
        candidate.write_bytes(gzip.compress(json.dumps(verdicts).encode("utf-8")))
        result = subprocess.run(
            [self.lvs / "run.sh"],
            cwd=self.root,
            env={
                **os.environ,
                "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
                "FFT256_LVS_FORCE": str(int(force)),
                "TEST_LVS_REPORT": str(candidate),
                "TEST_LVS_EXIT": str(producer_exit),
            },
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result, candidate.read_bytes()

    def test_only_two_matches_can_replace_the_report(self):
        cases = (
            ({"status": "match", "power_connectivity": {"status": "mismatch"}}, 0),
            ({"status": "match", "power_connectivity": {"status": "unchecked"}}, 0),
            ({"status": "match"}, 0),
            ({"status": "mismatch", "power_connectivity": {"status": "match"}}, 0),
            ({"status": "mismatch", "power_connectivity": {"status": "match"}}, 3),
        )
        saved = set()
        for verdicts, producer_exit in cases:
            with self.subTest(verdicts=verdicts):
                result, candidate = self.run_lvs(verdicts, producer_exit=producer_exit)
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(self.report.read_bytes(), self.original)
                reports = set(self.lvs.glob(f".run-lvs.*/{REPORT}"))
                self.assertTrue(saved <= reports, "prior diagnostic reports must remain available")
                self.assertEqual(len(reports - saved), 1)
                diagnostic = (reports - saved).pop()
                self.assertEqual(diagnostic.read_bytes(), candidate)
                self.assertIn(str(diagnostic.relative_to(self.root)), result.stderr)
                saved = reports

    def test_passing_report_requires_force_to_replace_existing_evidence(self):
        verdicts = {"status": "match", "power_connectivity": {"status": "match"}}
        result, _ = self.run_lvs(verdicts, force=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.report.read_bytes(), self.original)

        result, candidate = self.run_lvs(verdicts)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.report.read_bytes(), candidate)
        self.assertFalse(list(self.lvs.glob(".run-lvs.*")))

    def test_match_of_other_inputs_cannot_replace_the_report(self):
        verdicts = {"status": "match", "power_connectivity": {"status": "match"}}
        for other in ({"layout": b"another stream"}, {"reference": b"another as-built"}):
            with self.subTest(other=other):
                result, _ = self.run_lvs(verdicts, **other)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("report kept at", result.stderr)
                self.assertEqual(self.report.read_bytes(), self.original)

    def test_passing_report_can_be_created_without_force(self):
        self.report.unlink()
        verdicts = {"status": "match", "power_connectivity": {"status": "match"}}
        result, candidate = self.run_lvs(verdicts, force=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.report.read_bytes(), candidate)
        self.assertFalse(list(self.lvs.glob(".run-lvs.*")))

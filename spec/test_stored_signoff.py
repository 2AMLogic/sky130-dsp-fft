"""Grade a synthetic revision whose stream is not in the checkout (issue #371).

The fixture is a copy of this repository's tracked files with one more revision,
selected by the block manifest: a small generated GDS over the 5 MB limit, the
real reports of the committed route rewritten to name it, and a store
verification report written by this test. That report and everything bound to it
are SYNTHETIC: no store held the stream, and nothing here is evidence.

It runs manifests/check.py, as CI does, with the real graders:

    FFT256_STORED_KLT    a klt that grades a store-held layout offline
    FFT256_TRACKED_KLT   the grading pin of the tracked record (and of its ERC report)
    FFT256_ITEM9_KLT     the pin of item 9's envelope

Skipped when they are not set; signoff.yml sets all three.
"""

import gzip
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
KLT = {name: os.environ.get(f"FFT256_{name}_KLT") for name in ("STORED", "TRACKED", "ITEM9")}
TOP = "fft256_stream"
BLOCK = "manifests/sky130-dsp-fft.json"
VERDICT = "manifests/sky130-dsp-fft.signoff.json"
HISTORICAL = f"layout/out/{TOP}.gds.gz"
RUN = "layout/revisions/synthetic"
STREAM = f"{RUN}/{TOP}.gds"
ATTESTATION = f"{RUN}/item2-attestation.json"
STORE_MANIFEST = f"{RUN}/artifacts.manifest.json"
VERIFICATION = f"{RUN}/artifact-verification.json"
DRC, LVS, ERC = f"{RUN}/drc-report.json", f"{RUN}/{TOP}.lvs.report.json.gz", f"{RUN}/{TOP}.erc.report.json.gz"
LIMIT = 5_000_000


def synthetic_gds():
    """One cell of 1 um met1 squares, just over LIMIT bytes."""
    def record(kind, data=b""):
        data += b"\0" * (len(data) % 2)
        return struct.pack(">HH", len(data) + 4, kind) + data
    when = struct.pack(">12h", *([2027, 1, 1, 0, 0, 0] * 2))
    square = struct.pack(">10i", 0, 0, 1000, 0, 1000, 1000, 0, 1000, 0, 0)
    shape = (record(0x0800) + record(0x0D02, struct.pack(">h", 68)) + record(0x0E02, struct.pack(">h", 20))
             + record(0x1003, square) + record(0x1100))
    units = bytes.fromhex("3e4189374bc6a7f03944b82fa09b5a54")  # 0.001 um, 1e-9 m
    return b"".join((record(0x0002, struct.pack(">h", 600)), record(0x0102, when), record(0x0206, b"SYNTHETIC"),
                     record(0x0305, units), record(0x0502, when), record(0x0606, TOP.encode()),
                     shape * (LIMIT // len(shape) + 1), record(0x0700), record(0x0400)))


def sha(data):
    return hashlib.sha256(data).hexdigest()


@unittest.skipUnless(all(KLT.values()), "set FFT256_STORED_KLT, FFT256_TRACKED_KLT and FFT256_ITEM9_KLT")
class StoredSignoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name).resolve() / "base"
        names = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], check=True, capture_output=True,
                               text=True).stdout.split("\0")
        for name in names:
            if name and not name.startswith((".loom/", ".claude/", ".agents/")) and (ROOT / name).is_file():
                (cls.base / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / name, cls.base / name)
        cls.git_in(cls.base, "init", "-q")
        cls.commit_in(cls.base, "the tracked record")
        cls.add_revision()

    @staticmethod
    def git_in(root, *args):
        return subprocess.run(
            ["git", "-C", str(root), "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            check=True, capture_output=True, text=True).stdout.strip()

    @classmethod
    def commit_in(cls, root, message):
        cls.git_in(root, "add", "-A")
        cls.git_in(root, "commit", "-q", "--allow-empty", "-m", message)

    @classmethod
    def add_revision(cls):
        """Select a revision stored nowhere, with every report bound to its stream."""
        root, data = cls.base, synthetic_gds()
        assert len(data) > LIMIT
        cls.digest = sha(data)
        (root / RUN).mkdir(parents=True)
        (root / STREAM).write_bytes(data)
        # Minted by the real attester, which reads the stream.
        subprocess.run([KLT["STORED"], "signoff", "--attest", "2", "--input", STREAM, "-o", ATTESTATION],
                       cwd=root, check=True, capture_output=True)
        asbuilt = f"module {TOP}; endmodule\n".encode()
        (root / RUN / f"{TOP}.asbuilt.v").write_bytes(asbuilt)
        shutil.copy(root / "layout/out/pnr_response.json", root / RUN)
        old = json.loads((root / BLOCK).read_text())["evidence"]
        swaps = {old["2"]["content_hash"].removeprefix("sha256:"): cls.digest,
                 sha((root / f"layout/out/{TOP}.asbuilt.v").read_bytes()): sha(asbuilt),
                 HISTORICAL: STREAM, f"layout/out/{TOP}.asbuilt.v": f"{RUN}/{TOP}.asbuilt.v"}
        erc = next(p["file"] for p in old["11"] if isinstance(p, dict) and ".erc." in p["file"])
        for source, target in ((old["3"]["file"], DRC), (old["4"]["file"], LVS), (erc, ERC)):
            with (gzip.open if source.endswith(".gz") else open)(root / source, "rt") as f:
                report = json.load(f)
            # Per-net rows are 30 MB of the LVS report and no verdict reads them.
            text = json.dumps({k: v[:10] if isinstance(v, list) and len(v) > 1000 else v for k, v in report.items()})
            for a, b in swaps.items():
                text = text.replace(a, b)
            blob = text.encode()
            (root / target).write_bytes(gzip.compress(blob, 1, mtime=0) if target.endswith(".gz") else blob)

        key = f"evidence/fixture__synthetic/{cls.digest[:2]}/{cls.digest}"
        identity = {"sha256": cls.digest, "name": STREAM, "size": len(data), "uri": f"artifact:{key}"}
        cls.entry = {**identity, "kind": "evidence", "media_type": "application/x-gdsii",
                     "producer": {"tool": "synthetic", "version": "0", "loom.repo": "fixture/synthetic",
                                  "commit": "0" * 40}}
        cls.write(root, STORE_MANIFEST, {"schema_version": 1, "entries": [cls.entry]})
        cls.verification = {"schema_version": 1, "manifest": STORE_MANIFEST, "status": "ok", "mode": "store",
                            "entry_count": 1, "failed_count": 0, "entries": [{**identity, "status": "ok"}]}
        cls.write(root, VERIFICATION, cls.verification)
        routed = json.loads((root / RUN / "pnr_response.json").read_text())["provenance"]["input"]["content_hash"]
        cls.write(root, f"{RUN}/summary.json", {"SYNTHETIC": True, "stream": identity, "design": {
            "netlist": {"sha256": routed.removeprefix("sha256:")}}})

        pin = {"content_hash": f"sha256:{cls.digest}"}
        block = json.loads((root / BLOCK).read_text())
        block["evidence"].update({
            "2": {"file": ATTESTATION, **pin, "artifact_manifest": STORE_MANIFEST, "artifact_verification": VERIFICATION},
            "3": {**old["3"], "file": DRC, **pin},
            "4": {"file": LVS, **pin},
            "11": [{"file": ERC, **pin}, {"file": LVS, **pin}, f"{RUN}/pnr_response.json"],
        })
        cls.write(root, BLOCK, block)
        (root / STREAM).unlink()
        cls.commit_in(root, "select the synthetic revision")
        cls.regrade(root)
        cls.commit_in(root, "its verdict")

    @staticmethod
    def write(root, name, doc):
        (root / name).write_text(json.dumps(doc, indent=2) + "\n")

    @classmethod
    def env(cls, **extra):
        # No broker, and no checklist override: the grader's own copy counts.
        kept = {k: v for k, v in os.environ.items() if not k.startswith("KLT_")}
        return {**kept, **extra}

    @classmethod
    def regrade(cls, root):
        graded = subprocess.run([KLT["STORED"], "signoff", "--manifest", BLOCK, "--format", "json"],
                                cwd=root, env=cls.env(), capture_output=True)
        assert graded.returncode in (0, 3), graded.stderr
        (root / VERDICT).write_bytes(graded.stdout)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "checkout"
        # A clean checkout: what Git does not hold is not in it.
        self.git_in(self.base, "clone", "-q", "--shared", "--no-hardlinks", str(self.base), str(self.root))

    def edit(self, name, change):
        doc = json.loads((self.root / name).read_text())
        change(doc)
        self.write(self.root, name, doc)

    def check(self, verb, klt=None, **extra):
        argv = [sys.executable, "manifests/check.py", verb, "--klt", klt or KLT["STORED"]]
        if verb == "evidence":
            argv += ["--klt-item9", KLT["ITEM9"], "--klt-erc", extra.pop("klt_erc", KLT["TRACKED"])]
        return subprocess.run(argv, cwd=self.root, env=self.env(**extra), capture_output=True, text=True)

    def items(self):
        record = json.loads((self.root / VERDICT).read_text())
        return {i["id"]: i for i in record["items"] if i["tier"] == "T1"}

    def assert_passes(self, *verbs):
        for verb in verbs:
            result = self.check(verb)
            self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-3000:])

    def assert_evidence_refused(self, message):
        result = self.check("evidence")
        self.assertEqual(result.returncode, 1, result.stdout[-2000:] + result.stderr[-2000:])
        self.assertIn(message, result.stderr)

    def assert_item_2_unmet(self):
        """The grader agrees: regrading gives no `met`, so the record is stale."""
        committed = (self.root / VERDICT).read_bytes()
        self.regrade(self.root)
        self.assertNotEqual((self.root / VERDICT).read_bytes(), committed)
        self.assertEqual(self.items()[2]["status"], "unmet")

    def assert_custody_refused(self, message):
        """By the step `evidence` runs for it, without the checks of other items."""
        result = subprocess.run([sys.executable, "layout/revision.py", "custody"], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(message, result.stderr)

    def test_verdict_is_reproduced_offline_with_and_without_the_historical_stream(self):
        self.assertFalse((self.root / STREAM).exists())
        self.assertTrue((self.root / HISTORICAL).is_file())
        committed = (self.root / VERDICT).read_bytes()
        for label in ("with", "without"):
            with self.subTest(f"{label} the historical gzip"):
                if label == "without":
                    self.git_in(self.root, "rm", "-q", "--", HISTORICAL)
                    self.commit_in(self.root, "drop the historical stream")
                # An inherited override must not choose the checklist.
                result = self.check("verdict", KLT_TIERS_DOC=str(self.root / "manifests/design-evidence-tiers.md"))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assert_passes("evidence")
                self.regrade(self.root)
                self.assertEqual((self.root / VERDICT).read_bytes(), committed)
                spec = subprocess.run([sys.executable, "-I", "-m", "unittest", "discover", "-s", "spec", "-p",
                                       "test_signoff_record.py"], cwd=self.root, capture_output=True, text=True)
                self.assertEqual(spec.returncode, 0, spec.stderr)
        items = self.items()
        for item in (2, 3, 4, 11):
            self.assertEqual(items[item]["status"], "met", item)
        cited = items[2]["citation"]
        self.assertEqual(cited["content_hash_basis"], "artifact_verification")
        self.assertIs(cited["artifact_verification"]["layout_read"], False)
        self.assertIsNone(cited["input_verified"])
        self.assertIsNone(cited["artifact_binding"]["input_verified"])

    def test_custody_needs_committed_store_evidence_for_this_entry(self):
        def verification(**changes):
            return lambda: self.write(self.root, VERIFICATION, {**self.verification, **changes})

        def row(**changes):
            return verification(entries=[{**self.verification["entries"][0], **changes}])

        def rows(*others, **changes):
            """The layout's own row, others beside it, and the counts they give unless changed."""
            entries = [self.verification["entries"][0], *others]
            failed = sum(r["status"] != "ok" for r in others)
            return {"entries": entries, "entry_count": len(entries), "failed_count": failed,
                    "status": "failed" if failed else "ok", **changes}

        def checks(change):
            """An attestation whose counts still agree with its edited checks."""
            def edit(doc):
                made = doc["attestation"]
                change(made["checks"])
                made.update(check_count=len(made["checks"]), passed_count=len(made["checks"]))
            return lambda: self.edit(ATTESTATION, edit)

        other = "0" * 64
        neighbour = {"name": f"{RUN}/other.gds", "sha256": other, "size": 1,
                     "uri": f"artifact:evidence/fixture__synthetic/00/{other}", "status": "missing"}
        inconsistent, incomplete = "is not a finished verification", "is not a passing item 2 attestation"
        cases = {
            "no verification cited": (lambda: self.edit(BLOCK, lambda d: d["evidence"]["2"].pop("artifact_verification")),
                                      "names no artifact_verification"),
            "missing": (lambda: (self.root / VERIFICATION).unlink(), "is not committed in Git"),
            "test store only": (verification(mode="test_store", test_store=True), "only a verification against the store"),
            "--local only": (verification(mode="local"), "only a verification against the store"),
            "a report without a mode": (verification(mode=None), "only a verification against the store"),
            "another manifest": (verification(manifest="other.manifest.json"), "verified 'other.manifest.json'"),
            "aborted": (verification(error={"code": "broker_refused"}), inconsistent),
            "a failure its rows do not show": (verification(status="failed", failed_count=1), inconsistent),
            "failed_count alone": (verification(failed_count=1), inconsistent),
            "a row fewer than counted": (verification(entry_count=2), inconsistent),
            "a failed neighbour not counted": (verification(**rows(neighbour, failed_count=0)), inconsistent),
            "a failed neighbour called ok": (verification(**rows(neighbour, status="ok")), inconsistent),
            "another schema": (verification(schema_version=2), inconsistent),
            "entry missing from the store": (
                lambda: self.write(self.root, VERIFICATION, {**self.verification, "status": "failed", "failed_count": 1,
                                   "entries": [{**self.verification["entries"][0], "status": "missing"}]}),
                "does not say the store held"),
            "another entry": (row(name=f"{RUN}/other.gds"), "does not say the store held"),
            "another digest": (row(sha256=other, uri=neighbour["uri"]), "does not say the store held"),
            "a digest its uri does not name": (row(sha256=other), inconsistent),
            "another size": (row(size=1), "does not say the store held"),
            "another object": (row(uri=self.entry["uri"].replace("synthetic", "elsewhere")), "does not say the store held"),
            "only the stream was readable": (checks(lambda c: c.__delitem__(slice(1, None))), incomplete),
            "a check left out": (checks(lambda c: c.pop()), incomplete),
            "a check replaced": (checks(lambda c: c[2].update(check="stream_readable")), incomplete),
            "no top cell": (checks(lambda c: c[1].update(top_cells=[])), incomplete),
            "off the grid": (checks(lambda c: c[2].update(dbu=0.0003)), incomplete),
            "counts of other checks": (lambda: self.edit(ATTESTATION, lambda d: d["attestation"].update(check_count=4)),
                                       incomplete),
            "attestation of another path": (lambda: self.edit(ATTESTATION, lambda d: d.update(source="other.gds")),
                                            incomplete),
            "failed attestation": (lambda: self.edit(ATTESTATION, lambda d: d.update(status="fail")),
                                   "is not a passing item 2 attestation"),
            "failed attestation check": (
                lambda: self.edit(ATTESTATION, lambda d: d["attestation"]["checks"][1].update(passed=False)),
                "is not a passing item 2 attestation"),
            "stale block pin": (lambda: self.edit(BLOCK, lambda d: d["evidence"]["2"].update(content_hash=f"sha256:{other}")),
                                "is not the selected entry's"),
            "manifest of other bytes": (
                lambda: self.edit(STORE_MANIFEST, lambda d: d["entries"][0].update(
                    sha256=other, uri=f"artifact:evidence/fixture__synthetic/00/{other}")),
                "is not the selected entry's"),
        }
        start = self.git_in(self.root, "rev-parse", "HEAD")
        for label, (damage, message) in cases.items():
            with self.subTest(label):
                damage()
                self.commit_in(self.root, label)
                self.assert_custody_refused(message)
                self.assert_item_2_unmet()
                if label in ("only the stream was readable", "failed_count alone"):
                    # A regenerated verdict is fresh, and is refused all the same.
                    self.commit_in(self.root, "the regenerated verdict")
                    result = self.check("verdict")
                    self.assertEqual(result.returncode, 1, result.stdout[-2000:])
                    self.assertIn("is unmet", result.stderr)
                    self.assert_evidence_refused(message)
                self.git_in(self.root, "reset", "-q", "--hard", start)
        with self.subTest("an unrelated entry may fail"):
            verification(**rows(neighbour))()
            self.regrade(self.root)
            self.commit_in(self.root, "a neighbour is missing from the store")
            self.assertEqual(self.items()[2]["status"], "met")
            self.assert_passes("verdict", "evidence")
            self.git_in(self.root, "reset", "-q", "--hard", start)
        for name in (VERIFICATION, STORE_MANIFEST, ATTESTATION):
            with self.subTest("on disk but untracked", name=name):
                self.git_in(self.root, "rm", "-q", "--cached", "--", name)
                self.git_in(self.root, "commit", "-q", "-m", "untrack it")
                self.assertTrue((self.root / name).is_file())
                self.assert_custody_refused("is not committed in Git")
                self.assert_item_2_unmet()
                self.git_in(self.root, "reset", "-q", "--hard", start)
        self.assert_passes("verdict", "evidence")

    def test_matching_bytes_outside_the_store_are_not_custody(self):
        """A rebuild, or a public copy, put where the stream belongs."""
        self.edit(BLOCK, lambda d: d["evidence"]["2"].pop("artifact_verification"))
        self.commit_in(self.root, "no store verification")
        self.regrade(self.root)
        self.assertEqual(self.items()[2]["status"], "unmet")
        (self.root / STREAM).write_bytes(synthetic_gds())
        self.assert_evidence_refused("names no artifact_verification")

    def test_verdict_is_not_taken_from_a_checkout_with_a_local_copy(self):
        (self.root / STREAM).write_bytes(synthetic_gds())
        result = self.check("verdict")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Remove the local copy", result.stderr)

    def test_reports_of_another_stream_fail(self):
        stale = json.loads((self.root / "layout/drc-report.json").read_text())["provenance"]["input"]["content_hash"]
        start = self.git_in(self.root, "rev-parse", "HEAD")

        def rebind(name):
            packed = name.endswith(".gz")
            path = self.root / name
            text = (gzip.decompress(path.read_bytes()) if packed else path.read_bytes()).decode()
            blob = text.replace(self.digest, stale.removeprefix("sha256:")).encode()
            path.write_bytes(gzip.compress(blob, 1, mtime=0) if packed else blob)

        def refused(items, message):
            """By `verdict` until it is regenerated, and by `evidence` even after."""
            self.commit_in(self.root, "stale")
            self.assertEqual(self.check("verdict").returncode, 1)
            self.assert_evidence_refused(message)
            self.regrade(self.root)
            self.commit_in(self.root, "the regenerated verdict")
            for item in items:
                self.assertEqual(self.items()[item]["status"], "unmet", item)
            self.assert_evidence_refused(message)
            self.git_in(self.root, "reset", "-q", "--hard", start)

        for name, items in ((DRC, (3,)), (LVS, (4, 11)), (ERC, (11,))):
            with self.subTest("report", name=name):
                rebind(name)
                refused(items, "read the stream")
        for item, part in (("3", None), ("4", None), ("11", 0), ("11", 1)):
            with self.subTest("pin", item=item, part=part):
                def repin(doc):
                    cite = doc["evidence"][item]
                    (cite if part is None else cite[part])["content_hash"] = stale
                self.edit(BLOCK, repin)
                refused((int(item),), f"item {item} of {BLOCK} pins")

    def test_erc_report_is_checked_by_the_pin_that_produced_it(self):
        self.assertEqual(self.check("evidence").returncode, 0)
        # The offline grader ships another sky130 extraction deck.
        result = self.check("evidence", klt_erc=KLT["STORED"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("provenance.deck.content_hash does not match", result.stderr)
        self.edit("erc/fft256_stream.erc.spec.json", lambda d: d.update(_comment="edited"))
        self.assert_evidence_refused("provenance.spec.content_hash does not match")

    def test_checklist_is_the_one_the_grader_ships(self):
        graded = subprocess.run([KLT["STORED"], "signoff", "--manifest", BLOCK, "--tiers-doc",
                                 "manifests/design-evidence-tiers.md", "--format", "json"],
                                cwd=self.root, env=self.env(), capture_output=True)
        (self.root / VERDICT).write_bytes(graded.stdout)
        self.assertEqual(self.check("verdict").returncode, 1)

    def test_the_tracked_pin_cannot_grade_a_stored_stream(self):
        graded = subprocess.run([KLT["TRACKED"], "signoff", "--manifest", BLOCK, "--format", "json"],
                                cwd=self.root, env=self.env(), capture_output=True)
        (self.root / VERDICT).write_bytes(graded.stdout)
        self.assertEqual((self.items()[2]["status"], self.items()[2]["reason"]), ("unmet", "unverifiable_provenance"))

    def test_tracked_control(self):
        """The record as it was before the revision, under its own pins."""
        self.git_in(self.root, "checkout", "-q", "--detach", "HEAD~2")
        for verb in ("verdict", "evidence"):
            result = self.check(verb, KLT["TRACKED"])
            self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])
        for item in (2, 3, 4, 11):
            self.assertEqual(self.items()[item]["status"], "met", item)
        self.assertIs(self.items()[2]["citation"]["input_verified"], True)
        (self.root / HISTORICAL).write_bytes(b"another stream")
        for verb in ("verdict", "evidence"):
            self.assertEqual(self.check(verb, KLT["TRACKED"]).returncode, 1)


if __name__ == "__main__":
    unittest.main()

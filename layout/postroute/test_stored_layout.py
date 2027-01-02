"""A stream over the Git limit: collection into the artifact store, the offline
regeneration check and the replays that fetch it (issue #371).

Every case runs twice: against the stub `klt artifact put` and `get` of
test_route_runner.py, and against `klt artifact test-store`, the loopback
stand-in the installed klt ships, when it has one. Neither is evidence storage,
and no test reaches the fleet's broker.
"""

import gzip
import hashlib
import json
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from postroute import ROOT, TOP
from test_route_runner import SAME_GEOMETRY, RouteFixture

LIMIT = 5_000_000  # bytes as produced; one more goes to the store


def noise(size):
    """Bytes gzip cannot shrink, the same on every run."""
    return random.Random(371).randbytes(size)


STREAMS = (("compressible", bytes), ("incompressible", noise))

# The pinned `klt` the replays start with uvx. It reads every input it is given,
# logs the digests to $CHECKED and writes a passing report where one is asked for.
# As the real client does, a batch run refuses an input Git does not track.
STUB_UVX = r"""#!/usr/bin/env python3
import gzip, hashlib, json, os, subprocess, sys
from pathlib import Path
argv = sys.argv[sys.argv.index("klt") + 1:]
def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def after(flag):
    return argv[argv.index(flag) + 1]
def reads(digest, **more):
    return {"provenance": {"input": {"content_hash": f"sha256:{digest}"}}, **more}
if os.environ.get("STUB_DURING_RUN"):
    subprocess.run(["sh", "-c", os.environ["STUB_DURING_RUN"]], check=True)
verb, seen = argv[0], {"argv": argv}
if verb == "lvs" and "--check" in argv:
    seen.update(stream=sha(after("--layout")), reference=sha(after("--reference")))
elif verb == "lvs":
    request = json.loads(Path(argv[1]).read_text())
    base = Path(argv[1]).parent
    stream = os.path.relpath(base / request["layout"]["file"])
    seen.update(stream=sha(stream), reference=sha(base / request["reference"]["netlist"]))
    Path(after("-o")).write_bytes(gzip.compress(json.dumps(
        reads(seen["stream"], status="match", power_connectivity={"status": "match"}, reference={}, environment={
            "layout_sha256": seen["stream"], "reference_sha256": seen["reference"]})).encode()))
elif verb == "erc" and "--check" in argv:
    seen["stream"] = sha(json.loads(gzip.decompress(Path(after("--check")).read_bytes()))["stream"])
elif verb == "erc" and "--pnr-response" in argv:
    seen["response"] = after("--pnr-response")
elif verb == "erc":
    seen["stream"] = sha(argv[1])
    ties = [f'erc.missing_tie:["{t["name"]}"]' for t in json.loads(Path(argv[2]).read_text())["ties"]]
    Path(after("-o")).write_bytes(gzip.compress(json.dumps(
        reads(seen["stream"], stream=argv[1], erc_findings=[], erc_coverage={"checked": ties})).encode()))
elif verb == "signoff":
    seen.update(stream=sha(after("--input")), attestation=after("--check"))
elif verb == "drc" and "--check" in argv:
    seen.update(stream=sha(argv[1]), report=after("--check"))
elif verb == "drc":
    request, root = json.loads(Path(argv[1]).read_text()), Path(after("--batch-root"))
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "--full-name"], check=True,
                             capture_output=True, text=True).stdout.splitlines()
    top = Path(subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], check=True,
                              capture_output=True, text=True).stdout.strip())
    url = request["file"] if "://" in request["file"] else None
    inputs = {k: (Path(argv[1]).parent / request[k]).resolve()
              for k in ("file", "negative_control", "expect_rule_categories_file") if not (url and k == "file")}
    for path in inputs.values():
        assert path.is_relative_to(root.resolve()) and path.relative_to(top).as_posix() in tracked, path
    seen.update(uploaded=sum((top / name).stat().st_size for name in tracked), url=url,
                client=sys.argv[sys.argv.index("--from") + 1])
    if url:
        seen["stream"] = request["expect_input_hash"].removeprefix("sha256:")
    else:
        seen.update(stream=sha(inputs["file"]), name=inputs["file"].relative_to(top).as_posix())
    (Path(argv[1]).parent / request["output"]).write_text(json.dumps(reads(seen["stream"])))
with open(os.environ["CHECKED"], "a") as log:
    log.write(json.dumps(seen) + "\n")
"""


class StoredLayoutCases:
    """Mixed into a RouteFixture that provides start_store / break_uploads / mend_uploads."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Path(tmp.name)
        self.start_store()
        # The historical stream of an earlier route, tracked in Git.
        self.git("remote", "add", "origin", "https://github.com/fixture/sky130-dsp-fft.git")
        self.historical = self.track(b"historical stream\n")

    def tree(self):
        """Every file of the committed directories, by content."""
        return {p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for top in ("layout", "manifests", "netlist")
                for p in sorted((self.root / top).rglob("*")) if p.is_file()}

    def collect(self, revision, data, mode="attach", **overrides):
        out = self.root / "layout/revisions" / revision
        overrides = dict(overrides, FFT256_PNR_OUT=out, STUB_STREAM=self.stream(data))
        if mode == "direct":
            return self.invoke("run.sh", **overrides), out
        return self.invoke("run.sh", "--attach", self.submit(**overrides), **overrides), out

    def entry(self, out):
        [entry] = json.loads((out / "artifacts.manifest.json").read_text())["entries"]
        return entry

    def publish_and_select(self, data, revision="r1"):
        """Store DATA as REVISION, make it the record's stream and commit it."""
        result, out = self.collect(revision, data)
        self.assertEqual(result.returncode, 0, result.stderr)
        rel = out.relative_to(self.root).as_posix()
        self.select({"file": "manifests/item2-attestation.json",
                     "artifact_manifest": f"{rel}/artifacts.manifest.json"},
                    f"{rel}/{TOP}.gds", f"sha256:{self.entry(out)['sha256']}")
        self.commit("select the stored revision")
        # A clean checkout has no copy of a stream the store holds, nor its rule.
        (out / f"{TOP}.gds").unlink()
        (out / ".gitignore").unlink()
        return out

    # --- collection ---------------------------------------------------------

    def test_stream_at_the_limit_stays_eligible_for_git(self):
        for label, make in STREAMS:
            with self.subTest(stream=label):
                data = make(LIMIT)
                result, out = self.collect(f"at-limit-{label}", data)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(sorted(p.name for p in out.iterdir()),
                                 [f"{TOP}.asbuilt.v", f"{TOP}.gds.gz", "pnr_response.json"])
                self.assertEqual(gzip.decompress((out / f"{TOP}.gds.gz").read_bytes()), data)
        self.assertNotIn("artifact", self.calls.read_text())

    def test_stream_one_byte_over_the_limit_is_stored_under_a_new_manifest(self):
        for mode in ("direct", "attach"):
            for label, make in STREAMS:
                with self.subTest(mode=mode, stream=label):
                    data = make(LIMIT + 1)
                    digest = hashlib.sha256(data).hexdigest()
                    result, out = self.collect(f"{mode}-{label}", data, mode)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    rel = out.relative_to(self.root).as_posix()

                    # However well it compresses, no gzip of it is left to commit.
                    self.assertFalse(list(out.glob("*.gz")))
                    entry = self.entry(out)
                    self.assertEqual({k: entry[k] for k in ("name", "sha256", "size", "media_type")},
                                     {"name": f"{rel}/{TOP}.gds", "sha256": digest, "size": LIMIT + 1,
                                      "media_type": "application/x-gdsii"})
                    self.assertEqual(entry["uri"], f"artifact:evidence/fixture__sky130-dsp-fft/{digest[:2]}/{digest}")
                    self.assertEqual((self.store / "objects" / entry["uri"].removeprefix("artifact:")).read_bytes(), data)

                    # Git is offered the manifest, the summary and the small neighbours, not the stream.
                    self.assertEqual((out / f"{TOP}.gds").read_bytes(), data)
                    self.git("add", "--", "layout")
                    self.assertEqual(sorted(self.git("ls-files", "--", rel).splitlines()),
                                     sorted(f"{rel}/{name}" for name in (
                                         "artifacts.manifest.json", f"{TOP}.asbuilt.v",
                                         "pnr_response.json", "summary.json")))

                    summary = json.loads((out / "summary.json").read_text())
                    netlist = hashlib.sha256(self.committed.read_bytes()).hexdigest()
                    self.assertEqual(summary["design"]["commit"], self.git("rev-parse", "HEAD"))
                    self.assertEqual(summary["design"]["netlist"],
                                     {"path": f"netlist/{TOP}.sky130_fd_sc_hd.v", "sha256": netlist})
                    self.assertEqual(summary["design"]["request"]["path"], "layout/pnr_request.json")
                    self.assertEqual({k: summary["stream"][k] for k in ("manifest", "name", "sha256", "size", "uri", "media_type")},
                                     {"manifest": f"{rel}/artifacts.manifest.json",
                                      **{k: entry[k] for k in ("name", "sha256", "size", "uri", "media_type")}})
                    self.assertEqual(summary["tools"]["engine_version"], "stub-engine")
                    self.assertEqual(summary["tools"]["klt_version"], "0.0.0+runner")
                    self.assertEqual(summary["tools"]["collector_klt_version"], entry["producer"]["version"])
                    self.assertEqual(summary["pdk"], {"name": "sky130A", "version": "stub-pdk",
                                                      "deck": {"name": "stub-lib", "content_hash": "sha256:lib"}})
                    self.assertEqual(summary["command"]["argv"],
                                     ["layout/run.sh"] + (["--attach", "STAGE_DIR"] if mode == "attach" else []))
                    self.assertEqual(summary["command"]["env"], {"FFT256_PNR_OUT": rel})
                    self.assertEqual([c["check"] for c in summary["checks"] if c["passed"]],
                                     ["route_completed", "response_names_staged_netlist", "netlist_is_committed",
                                      "request_is_committed", "pins_recorded", "stream_stored"])
                    self.assertEqual(len(summary["checks"]), 6)

    def test_failed_upload_publishes_nothing_and_the_stage_collects_once_the_store_answers(self):
        data = bytes(LIMIT + 1)
        out = self.root / "layout/revisions/r1"
        overrides = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(data))
        stage = self.submit(**overrides)
        before = self.tree()
        self.break_uploads()
        for mode, args in (("attach", ("--attach", stage)), ("direct", ())):
            with self.subTest(mode=mode):
                result = self.invoke("run.sh", *args, **overrides)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("nothing was published", result.stderr)
                self.assertFalse((self.layout / "revisions").exists())
                self.assertEqual(self.tree(), before)
        self.mend_uploads()
        result = self.invoke("run.sh", "--attach", stage, **overrides)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.entry(out)["sha256"], hashlib.sha256(data).hexdigest())

    def test_route_that_fails_a_check_is_not_uploaded_or_published(self):
        out = self.root / "layout/revisions/r1"
        overrides = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(bytes(LIMIT + 1)))
        stage = self.submit(**overrides)

        def refused(check, **extra):
            result = self.invoke("run.sh", "--attach", stage, **overrides, **extra)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f"{check} failed", result.stderr)
            self.assertFalse((self.layout / "revisions").exists())

        refused("route_completed", STUB_STATUS="failed")
        refused("response_names_staged_netlist", STUB_INPUT_SUFFIX="0")
        refused("response_names_staged_netlist", STUB_NO_INPUT="1")
        # A stream that stays in Git is a revision too, and is held to the same route.
        small = self.stream(bytes(LIMIT))
        overrides["STUB_STREAM"] = small
        refused("route_completed", STUB_STATUS="failed")
        refused("response_names_staged_netlist", STUB_INPUT_SUFFIX="0")
        overrides["STUB_STREAM"] = self.stream(bytes(LIMIT + 1))
        # The netlist that was routed is not the one the recorded commit holds.
        self.git("rm", "-q", "--cached", "--", f"netlist/{TOP}.sky130_fd_sc_hd.v")
        self.git("commit", "-q", "-m", "a revision without this netlist")
        refused("netlist_is_committed")
        self.assertNotIn("artifact", self.calls.read_text())

    def test_a_new_revision_leaves_earlier_manifests_and_outputs_as_they_were(self):
        first, r1 = self.collect("r1", bytes(LIMIT + 1))
        self.assertEqual(first.returncode, 0, first.stderr)
        before = self.tree()
        # A directory that holds a run is not collected into again, whatever it holds.
        for held in (self.out, r1):
            with self.subTest(held=held.name):
                overrides = dict(FFT256_PNR_OUT=held, STUB_STREAM=self.stream(noise(LIMIT + 1)))
                for args in (("--submit-only",), ()):
                    result = self.invoke("run.sh", *args, **overrides)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("already holds a run", result.stderr)
                self.assertEqual(self.tree(), before)
        second, r2 = self.collect("r2", noise(LIMIT + 1))
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith("layout/revisions/r2/")}, before)
        self.assertEqual(self.entry(r2)["name"], f"layout/revisions/r2/{TOP}.gds")
        self.assertNotEqual(self.entry(r2)["sha256"], self.entry(r1)["sha256"])

    def test_destination_inside_another_run_is_refused(self):
        first, r1 = self.collect("r1", bytes(LIMIT + 1))
        self.assertEqual(first.returncode, 0, first.stderr)
        self.commit("hold r1")
        self.calls.unlink()
        stage = self.submit(FFT256_PNR_OUT=self.layout / "revisions/r2")
        self.calls.unlink()

        def refused(label, *outs, code=1, message="is inside the directory of another run"):
            before = self.tree()
            for out in outs:
                for size in (LIMIT, LIMIT + 1):
                    overrides = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(noise(size)))
                    for args in (("--submit-only",), (), ("--attach", stage)):
                        with self.subTest(label, out=out.name, size=size, args=args[:1]):
                            result = self.invoke("run.sh", *args, **overrides)
                            self.assertEqual(result.returncode, code, result.stderr)
                            self.assertIn(message, result.stderr)
                            self.assertEqual(self.tree(), before)
            self.assertFalse(self.calls.exists())

        refused("on disk", self.out / "new", r1 / "sub", r1 / "a/b")
        self.git("sparse-checkout", "set", "--cone", "layout/postroute", "netlist", "manifests")
        self.assertFalse(r1.exists())
        refused("in Git only", self.out / "new", r1 / "sub")
        self.git("sparse-checkout", "disable")
        # .gitignore hides everything below layout/out even when it holds no run.
        self.git("rm", "-r", "-q", "--", "layout/out")
        self.commit("drop the historical run")
        refused("empty layout/out", self.out / "new", code=2, message="is not a place for a revision")

    def test_collection_that_loses_the_race_leaves_the_winner_as_it_was(self):
        sizes = {"small": LIMIT, "large": LIMIT + 1}
        for loser, winner in (("small", "large"), ("large", "small"), ("small", "small"), ("large", "large")):
            with self.subTest(loser=loser, winner=winner):
                out = self.root / "layout/revisions" / f"{loser}-{winner}"
                won = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(bytes(sizes[winner])))
                lost = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(noise(sizes[loser])))
                winning, losing = self.submit(**won), self.submit(**lost)
                # The winner runs start to finish when the loser has only its rename left.
                aside = self.root / f"{loser}-{winner}.published"
                result = self.invoke(
                    "run.sh", "--attach", losing, **lost, STUB_BEFORE_PUBLISH=(
                        f"STUB_STREAM='{won['STUB_STREAM']}' '{self.layout}/run.sh' --attach '{winning}' >&2"
                        f" && cp -a '{out}' '{aside}'"))
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("cannot publish", result.stderr)
                self.assertNotIn("gds:", result.stdout)
                held = {p.name: p.read_bytes() for p in out.iterdir()}
                self.assertEqual(held, {p.name: p.read_bytes() for p in aside.iterdir()})
                self.assertEqual(f"{TOP}.gds.gz" in held, winner == "small")
                self.assertEqual("artifacts.manifest.json" in held, winner == "large")
                self.assertFalse(list(out.parent.glob(".*.collecting.*")))

    def test_concurrent_attach_cannot_reinstall_artifacts_in_a_busy_stage(self):
        data = bytes(LIMIT + 1)
        out = self.layout / "revisions/r1"
        options = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(data))
        stage = self.submit(**options)
        # The first attach has finished klt and is still reading the shared
        # stage. A second one must stop before even truncating response.json.
        log = self.root / "second-attach.log"
        result = self.invoke("run.sh", "--attach", stage, **options, STUB_DURING_BUILD=(
            f"timeout 10 '{self.layout}/run.sh' --attach '{stage}' >'{log}' 2>&1\ntest $? -eq 1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cannot lock", log.read_text())
        self.assertEqual(self.calls.read_text().count("--attach"), 1)
        self.assertEqual((stage / "response.json").read_bytes(), (out / "pnr_response.json").read_bytes())
        self.assertEqual(self.entry(out)["sha256"], hashlib.sha256(data).hexdigest())
        self.assertFalse((out / f"{TOP}.gds.gz").exists())

    def test_collector_called_directly_and_an_attach_exclude_each_other(self):
        data = bytes(LIMIT + 1)
        out = self.layout / "revisions/r1"
        options = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(data))
        stage = self.submit(**options)
        self.break_uploads()
        self.assertEqual(self.invoke("run.sh", "--attach", stage, **options).returncode, 1)
        self.mend_uploads()
        self.calls.unlink()
        log = self.root / "refused.log"
        collector = f"'{self.layout}/revision.py'"

        def files():
            return {p.relative_to(stage).as_posix(): p.read_bytes() for p in stage.rglob("*") if p.is_file()}

        def refused(command):
            """A hook that runs COMMAND and fails its caller unless it was refused."""
            return f"timeout 10 {command} >>'{log}' 2>&1\ntest $? -eq 1 || exit 1"

        before = files()
        # The collector holds the stage: an attach may not reinstall the stream
        # between the check of the response and the read of the stream, or later.
        for hook in ("STUB_BEFORE_BUILD", "STUB_DURING_BUILD", "STUB_BEFORE_PUBLISH"):
            with self.subTest("attach during a direct call", hook=hook):
                log.write_text("")
                result = self.invoke("revision.py", "collect", stage, out, **options,
                                     **{hook: refused(f"'{self.layout}/run.sh' --attach '{stage}'")})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("cannot lock", log.read_text())
                self.assertEqual(files(), before)
                self.assertNotIn("--attach", self.calls.read_text())
                self.assertEqual(self.entry(out)["sha256"], hashlib.sha256(data).hexdigest())
                shutil.rmtree(out)
        # run.sh holds it: neither direct call may read or move its files.
        for mode, args in (("attach", ("--attach", stage)), ("direct", ())):
            with self.subTest("direct calls during run.sh", mode=mode):
                log.write_text("")
                other = self.layout / "revisions/r2"
                # The collector runs in the stage.
                result = self.invoke("run.sh", *args, **options, STUB_DURING_BUILD="\n".join((
                    refused(f"{collector} collect . '{other}' --kind revision"),
                    refused(f"{collector} set-aside ."))))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(log.read_text().count("cannot lock"), 2)
                self.assertFalse(other.exists())
                self.assertEqual(self.entry(out)["sha256"], hashlib.sha256(data).hexdigest())
                shutil.rmtree(out)
        # A descriptor of something else is not the stage's lock.
        fd = os.open(self.root, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        result = subprocess.run([self.layout / "revision.py", "set-aside", stage, "--lock-fd", str(fd)],
                                pass_fds=(fd,), capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertTrue((stage / ".klt/place-and-route" / f"{TOP}.gds").is_file())

    def test_local_copies_stay_out_of_git_when_another_commit_is_checked_out(self):
        before = self.git("rev-parse", "HEAD")  # has no ignore rules at all
        shutil.copyfile(ROOT / ".gitignore", self.root / ".gitignore")
        self.git("add", "--", ".gitignore")
        self.commit("the ignore rules of this repository")
        rules = self.git("rev-parse", "HEAD")
        data = bytes(LIMIT + 1)
        copies = []
        for name in ("r1", "group/r2"):
            result, out = self.collect(name, data)
            self.assertEqual(result.returncode, 0, result.stderr)
            copies.append(out / f"{TOP}.gds")
        scratch = self.layout / "check/run"
        options = dict(FFT256_PNR_SCRATCH="1", FFT256_PNR_OUT=scratch, STUB_STREAM=self.stream(data))
        self.assertEqual(self.invoke("run.sh", **options).returncode, 0)
        copies.append(scratch / f"{TOP}.gds.gz")
        small, at_limit = self.collect("small", bytes(LIMIT))
        self.assertEqual(small.returncode, 0, small.stderr)
        self.commit("the collected runs")
        held = self.git("ls-files", "--", "layout").splitlines()
        rel = at_limit.relative_to(self.root).as_posix()
        self.assertIn(f"{rel}/{TOP}.gds.gz", held)
        for target in (rules, before):
            with self.subTest(target="rules" if target == rules else "before the rules"):
                self.git("checkout", "-q", "--detach", target)
                self.git("add", "--", "layout")
                self.assertTrue(all(copy.is_file() for copy in copies))
                self.assertEqual(self.git("diff", "--cached", "--name-only"), "")
                self.git("checkout", "-q", "main")
        # A copy fetched into a fresh checkout has no rule beside it.
        for copy in copies[:2]:
            (copy.parent / ".gitignore").unlink()
        self.git("add", "--", "layout")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")

    def test_committed_revision_absent_from_disk_keeps_its_name(self):
        out = self.publish_and_select(bytes(LIMIT + 1))
        rel = out.relative_to(self.root).as_posix()

        def refused(label):
            self.assertFalse(out.exists())
            before = self.git("status", "--porcelain", "--", "layout", "manifests", "netlist")
            for size in (LIMIT, LIMIT + 1):
                overrides = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(noise(size)))
                for args in (("--submit-only",), (), ("--attach", stage)):
                    with self.subTest(label, size=size, args=args[:1]):
                        result = self.invoke("run.sh", *args, **overrides)
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn("already holds a run in Git, though not on disk", result.stderr)
                        self.assertFalse(out.exists())
            self.assertFalse(self.calls.exists())
            self.assertEqual(self.git("status", "--porcelain", "--", "layout", "manifests", "netlist"), before)

        stage = self.submit(FFT256_PNR_OUT=self.root / "layout/revisions/r2")
        self.calls.unlink()
        self.git("sparse-checkout", "set", "--cone", "layout/postroute", "netlist", "manifests")
        self.assertEqual(self.git("status", "--porcelain", "--", "layout", "manifests", "netlist"), "")
        refused("omitted by a sparse checkout")
        self.git("sparse-checkout", "disable")
        self.git("rm", "-r", "-q", "--", rel)
        refused("in HEAD only")
        self.git("commit", "-q", "-m", "drop the revision")
        self.git("checkout", "-q", "HEAD~1", "--", rel)
        shutil.rmtree(out)
        refused("in the index only")
        # A name Git holds nowhere is free, whatever shares its prefix.
        result, _ = self.collect("r", noise(LIMIT + 1))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_name_committed_while_the_revision_is_built_is_kept(self):
        free = self.git("rev-parse", "HEAD")
        out = self.publish_and_select(bytes(LIMIT + 1))
        reserved = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "--detach", free)
        self.git("sparse-checkout", "set", "--cone", "layout/postroute", "netlist", "manifests")
        for size in (LIMIT, LIMIT + 1):
            self.git("checkout", "-q", free)
            overrides = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(noise(size)))
            stage = self.submit(**overrides)
            for args in ((), ("--attach", stage)):
                with self.subTest(size=size, args=args[:1]):
                    self.git("checkout", "-q", free)
                    result = self.invoke("run.sh", *args, **overrides,
                                         STUB_DURING_BUILD=f"git -C '{self.root}' checkout -q {reserved}")
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("already holds a run in Git, though not on disk", result.stderr)
                    self.assertEqual(self.git("rev-parse", "HEAD"), reserved)
                    self.assertFalse(out.parent.exists())
                    self.assertEqual(self.git("status", "--porcelain", "--", "layout", "manifests", "netlist"), "")

    def test_trial_and_scratch_collections_store_and_publish_nothing(self):
        stream = self.stream(bytes(LIMIT + 1))
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        before = self.tree()
        cases = {
            "trial": dict(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "trial-out"),
            "scratch": dict(FFT256_PNR_SCRATCH="1", FFT256_PNR_OUT=self.root / "scratch-out"),
            "outside the checkout": dict(FFT256_PNR_SCRATCH="1", FFT256_PNR_OUT=Path(outside.name) / "run"),
        }
        for label, overrides in cases.items():
            with self.subTest(label):
                overrides = dict(overrides, STUB_STREAM=stream)
                result = self.invoke("run.sh", "--attach", self.submit(**overrides), **overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(sorted(p.name for p in Path(overrides["FFT256_PNR_OUT"]).iterdir()),
                                 [".gitignore", f"{TOP}.asbuilt.v", f"{TOP}.gds.gz", "pnr_response.json"])
        self.assertNotIn("artifact", self.calls.read_text())
        self.assertEqual(self.tree(), before)
        self.assertFalse(list((self.store / "objects").rglob("*")) if (self.store / "objects").exists() else [])
        # Neither may be collected where committed runs are kept.
        self.calls.unlink()
        for overrides in (dict(FFT256_PNR_NETLIST=self.trial), dict(FFT256_PNR_SCRATCH="1")):
            for kept in ("layout/out/x", "layout/revisions/x"):
                result = self.invoke("run.sh", "--submit-only", FFT256_PNR_OUT=kept, **overrides)
                self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(self.calls.exists())

    def test_oversized_trial_and_scratch_files_are_not_offered_to_git(self):
        large, small = self.stream(bytes(LIMIT + 1)), self.stream(bytes(LIMIT))
        bulky = self.root / "bulky.v"
        bulky.write_bytes(b"/" * (LIMIT + 1))
        scratch = dict(FFT256_PNR_SCRATCH="1")
        cases = {
            "scratch": ("run.sh", dict(scratch, STUB_STREAM=large), {"v"}),
            "trial": ("run.sh", dict(FFT256_PNR_NETLIST=self.trial, STUB_STREAM=large), {"v"}),
            "bulky-trial": ("run.sh", dict(FFT256_PNR_NETLIST=bulky, STUB_STREAM=small), {"gz"}),
            "small": ("run.sh", dict(scratch, STUB_STREAM=small), {"gz", "v"}),
            "verification": ("verify.sh", dict(STUB_STREAM=large, STUB_GEOMETRY=SAME_GEOMETRY), {"v"}),
        }
        for label, (script, overrides, offered) in cases.items():
            for mode in ("direct", "attach"):
                with self.subTest(label, mode=mode):
                    out = self.layout / "check" / f"{label}-{mode}" / "run"
                    overrides = dict(overrides, FFT256_PNR_OUT=out, FFT256_PNR_VERIFY_DIR=out.parent)
                    args = () if mode == "direct" else ("--attach", self.submit(script, **overrides))
                    result = self.invoke(script, *args, **overrides)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue((out / f"{TOP}.gds.gz").is_file())
                    self.git("add", "--", "layout")
                    staged = self.git("ls-files", "--", out.relative_to(self.root).as_posix()).splitlines()
                    self.assertEqual({name.rsplit(".", 1)[1] for name in staged if TOP in name}, offered)

    def test_submission_of_the_design_stays_a_revision_when_the_checkout_changes(self):
        committed = self.committed.read_bytes()
        for size in (LIMIT, LIMIT + 1):
            with self.subTest(size=size):
                out = self.layout / "revisions" / f"r{size}"
                overrides = dict(STUB_STREAM=self.stream(bytes(size)))
                stage = self.submit(FFT256_PNR_OUT=out, **overrides)
                before = self.git("status", "--porcelain")

                def refused(code, message, **extra):
                    result = self.invoke("run.sh", "--attach", stage, **overrides, **extra)
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertFalse(out.exists())

                for extra in (dict(FFT256_PNR_NETLIST=self.trial), dict(FFT256_PNR_SCRATCH="1")):
                    refused(2, "was submitted as a route of the design", **extra)
                self.committed.write_bytes(committed + b"// a comment\n")
                if size > LIMIT:
                    self.break_uploads()
                    refused(1, "nothing was published")
                    refused(1, "nothing was published", FFT256_PNR_OUT=out)
                    self.mend_uploads()
                # The design itself has moved on: this is no route of it.
                self.commit("another netlist")
                refused(1, "netlist_is_committed failed")
                self.git("reset", "-q", "--soft", "HEAD~1")
                self.git("reset", "-q")
                # Only the working copy differs. The stage holds what HEAD holds.
                result = self.invoke("run.sh", "--attach", stage, **overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((out / "artifacts.manifest.json").exists(), size > LIMIT)
                self.assertEqual((out / f"{TOP}.gds.gz").exists(), size == LIMIT)
                self.committed.write_bytes(committed)
                shutil.rmtree(out)
                self.assertEqual(self.git("status", "--porcelain").splitlines()[:1], before.splitlines()[:1])

    def test_files_of_an_earlier_attach_do_not_stand_in_for_missing_ones(self):
        data = bytes(LIMIT + 1)
        self.publish_and_select(data)
        overrides = dict(STUB_STREAM=self.stream(data))
        for script in ("run.sh", "verify.sh"):
            for name in (f"{TOP}.gds", f"{TOP}.v"):
                with self.subTest(script=script, missing=name):
                    label = f"{script}-{name}"

                    def attach(run, **extra):
                        out = self.layout / "revisions" / f"{label}-{run}"
                        if script == "verify.sh":
                            out = self.root / f"{label}-{run}" / "run"
                        return self.invoke(script, "--attach", stage, **overrides, **extra, FFT256_PNR_OUT=out,
                                           FFT256_PNR_VERIFY_DIR=out.parent), out

                    stage = self.submit(script, **overrides, FFT256_PNR_OUT=self.layout / "revisions/unused")
                    first, _ = attach("first")
                    self.assertEqual(first.returncode, 0, first.stderr)
                    installed = stage / ".klt/place-and-route" / name
                    held = installed.read_bytes()
                    second, out = attach("second", STUB_OMIT=name)
                    self.assertEqual(second.returncode, 1, second.stderr)
                    self.assertIn(f"{installed} is missing", second.stderr)
                    self.assertNotIn("reproduced", second.stdout)
                    self.assertFalse(out.exists())
                    self.assertEqual((stage / ".klt/previous" / name).read_bytes(), held)
                    # The stage still collects once everything arrives.
                    third, _ = attach("third")
                    self.assertEqual(third.returncode, 0, third.stderr)

    def test_revision_describes_one_input_when_the_stage_changes_during_collection(self):
        old = self.git("rev-parse", "HEAD")
        routed = hashlib.sha256(self.committed.read_bytes()).hexdigest()
        self.committed.write_text("a later netlist\n")
        self.commit("the design moves on")
        new = self.git("rev-parse", "HEAD")
        for mode in ("direct", "attach"):
            with self.subTest(mode=mode):
                self.git("checkout", "-q", "--detach", old)
                # The collector runs in the stage.
                result, out = self.collect(mode, bytes(LIMIT + 1), mode, STUB_BEFORE_BUILD=(
                    f"git -C '{self.root}' checkout -q {new} && cp '{self.committed}' netlist.v"))
                self.assertEqual(self.git("rev-parse", "HEAD"), new)
                self.assertEqual(result.returncode, 0, result.stderr)
                summary = json.loads((out / "summary.json").read_text())
                response = json.loads((out / "pnr_response.json").read_text())
                self.assertEqual(response["provenance"]["input"]["content_hash"], f"sha256:{routed}")
                self.assertEqual(summary["design"]["netlist"]["sha256"], routed)
                self.assertEqual(summary["design"]["commit"], old)
                self.assertEqual(self.entry(out)["producer"]["commit"], old)

    def test_stage_inside_the_checkout_offers_git_nothing_and_deletes_no_collection(self):
        shutil.copyfile(ROOT / ".gitignore", self.root / ".gitignore")
        # With no historical run, layout/out can hold a stored revision too.
        self.git("rm", "-r", "-q", "--", "layout/out")
        self.git("add", "--", ".gitignore")
        self.commit("the ignore rules of this repository")
        scratch = self.layout / "scratch"
        for out in (self.layout / "revisions/r1", self.out):
            with self.subTest(out=out.name):
                scratch.mkdir()
                overrides = dict(TMPDIR=scratch, STUB_STREAM=self.stream(bytes(LIMIT + 1)))
                stage = self.submit(FFT256_PNR_OUT=out, **overrides)
                self.break_uploads()
                self.assertEqual(self.invoke("run.sh", "--attach", stage, **overrides).returncode, 1)
                self.mend_uploads()
                result = self.invoke("run.sh", "--attach", stage, **overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((stage / ".klt/previous" / f"{TOP}.gds").is_file())
                self.git("add", "--", "layout")
                self.assertEqual(self.git("ls-files", "--", "layout/scratch"), "")
                rel = out.relative_to(self.root).as_posix()
                self.assertEqual(sorted(self.git("ls-files", "--", rel).splitlines()),
                                 sorted(f"{rel}/{name}" for name in (
                                     "artifacts.manifest.json", f"{TOP}.asbuilt.v",
                                     "pnr_response.json", "summary.json")))
                shutil.rmtree(scratch)
        # A collection beside the stage's own files outlives later attaches, and
        # none goes where those keep the files they replace.
        stream = self.stream(b"stream\n")
        stage = self.submit(FFT256_PNR_SCRATCH="1", FFT256_PNR_OUT=self.root / "unused")
        for name in ("previous", "second", "third"):
            result = self.invoke("run.sh", "--attach", stage, FFT256_PNR_OUT=stage / name, STUB_STREAM=stream)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((stage / "previous" / f"{TOP}.gds.gz").is_file())
        shutil.rmtree(stage / ".klt/previous")
        for place in (".klt/previous", ".klt/place-and-route/run"):
            result = self.invoke("run.sh", "--attach", stage, FFT256_PNR_OUT=stage / place)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("inside a .klt directory", result.stderr)
            self.assertFalse((stage / place).exists())

    def test_revision_submitted_in_one_worktree_is_one_in_the_worktree_that_collects(self):
        data = bytes(LIMIT + 1)
        overrides = dict(STUB_STREAM=self.stream(data))
        sibling = tempfile.TemporaryDirectory()
        self.addCleanup(sibling.cleanup)
        trees = {"primary": self.root, "nested": self.root / ".loom/worktrees/nested",
                 "sibling": Path(sibling.name).resolve() / "b"}
        for label in ("nested", "sibling"):
            self.git("worktree", "add", "-q", "--detach", trees[label])
        rel = Path("layout/revisions")
        for submitter, collector in (("primary", "sibling"), ("sibling", "primary"), ("nested", "primary"),
                                     ("primary", "nested"), ("sibling", "sibling")):
            with self.subTest(submitter=submitter, collector=collector):
                a, b = trees[submitter], trees[collector]
                name = f"{submitter}-{collector}"
                stage = self.submit(checkout=a, FFT256_PNR_OUT=rel / name)
                if a != b:
                    # Named by its path, the submitter's directory is no place for b's revision.
                    result = self.invoke("run.sh", "--attach", stage, checkout=b, **overrides,
                                         FFT256_PNR_OUT=a / rel / name)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("is not a place for a revision", result.stderr)
                result = self.invoke("run.sh", "--attach", stage, checkout=b, **overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.entry(b / rel / name)["name"], f"{rel}/{name}/{TOP}.gds")
                self.assertEqual(self.entry(b / rel / name)["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual((a / rel / name).exists(), a == b)
        # A scratch run does not take a name that another worktree's Git holds, either.
        b = trees["sibling"]
        (b / "layout/check").mkdir()
        (b / "layout/check/note").write_text("kept")
        self.git("-C", str(b), "add", "--", "layout/check")
        shutil.rmtree(b / "layout/check")
        for out, code in ((b / "layout/check", 1), (b / rel / "new", 2)):
            result = self.invoke("run.sh", "--submit-only", FFT256_PNR_SCRATCH="1", FFT256_PNR_OUT=out)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertFalse(out.exists())

    def test_collector_called_directly_keeps_what_the_stage_was_submitted_for(self):
        data = bytes(LIMIT + 1)
        self.publish_and_select(data)
        stream = self.stream(data)
        revisions = self.layout / "revisions"
        stages = {
            "verification": ("verify.sh", dict(FFT256_PNR_VERIFY_DIR=self.root / "verification")),
            "scratch": ("run.sh", dict(FFT256_PNR_SCRATCH="1", FFT256_PNR_OUT=self.root / "scratch-out")),
            "trial": ("run.sh", dict(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "trial-out")),
            "revision": ("run.sh", dict(FFT256_PNR_OUT=revisions / "r2")),
        }
        for label, (script, overrides) in stages.items():
            stage = self.submit(script, **overrides)
            result = self.invoke(script, "--attach", stage, STUB_STREAM=stream, **overrides)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.calls.unlink()
            before = self.tree()
            kind = "scratch" if label == "verification" else label
            others = {"revision", "trial", "scratch"} - {kind}
            runs = [(self.layout / "elsewhere", "--kind", other) for other in others]
            if label == "revision":
                runs.append((self.layout / "elsewhere",))
            else:
                runs += [(revisions / "r3",), (revisions / "r3", "--kind", kind), (revisions / "r3", "--kind", "revision")]
            for args in runs:
                with self.subTest(label, args=args):
                    result = self.invoke("revision.py", "collect", stage, *args)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(self.tree(), before)
            self.assertFalse(self.calls.exists())
            if label == "scratch":
                (stage / "scratch-output").unlink()
                result = self.invoke("revision.py", "collect", stage, revisions / "r3")
                self.assertIn("does not say how it was submitted", result.stderr)
                self.assertEqual(self.tree(), before)

    def test_revision_is_collected_only_where_trials_may_not_write(self):
        stage = self.submit(FFT256_PNR_OUT=self.layout / "revisions/r1")
        self.calls.unlink()
        for out in (self.layout / "r1", self.layout / "trial/r1", self.layout / "revisions", self.root / "r1"):
            for size in (LIMIT, LIMIT + 1):
                overrides = dict(FFT256_PNR_OUT=out, STUB_STREAM=self.stream(bytes(size)))
                for args in (("--submit-only",), (), ("--attach", stage)):
                    with self.subTest(out=out, size=size, args=args[:1]):
                        result = self.invoke("run.sh", *args, **overrides)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn("is not a place for a revision", result.stderr)
                        self.assertFalse(out.exists())
        self.assertFalse(self.calls.exists())

    # --- regeneration -------------------------------------------------------

    def test_scratch_submission_stays_scratch_in_a_fresh_shell(self):
        stream = self.stream(bytes(LIMIT + 1))
        for script in ("run.sh", "verify.sh"):
            with self.subTest(script=script):
                scratch = self.root / script
                if script == "verify.sh":
                    stage = self.submit(script, FFT256_PNR_VERIFY_DIR=scratch)
                else:
                    stage = self.submit(script, FFT256_PNR_SCRATCH="1", FFT256_PNR_OUT=scratch / "run")
                self.calls.unlink()
                out = self.layout / "revisions" / script
                result = self.invoke("run.sh", "--attach", stage, FFT256_PNR_OUT=out, STUB_STREAM=stream)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("scratch", result.stderr)
                self.assertFalse(out.exists())
                self.assertFalse(self.calls.exists())
                result = self.invoke("run.sh", "--attach", stage, STUB_STREAM=stream)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((scratch / "run" / f"{TOP}.gds.gz").is_file())
                self.assertNotIn("artifact", self.calls.read_text())
                if script == "verify.sh":
                    (stage / "scratch-output").unlink()
                    self.calls.unlink()
                    result = self.invoke("run.sh", "--attach", stage, FFT256_PNR_OUT=out, STUB_STREAM=stream)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertFalse(self.calls.exists())

    def test_selection_is_preserved_between_submission_and_attach(self):
        historical = self.git("rev-parse", "HEAD")
        data = bytes(LIMIT + 1)
        changed = data[:-1] + b"x"
        self.publish_and_select(data)
        r1 = self.git("rev-parse", "HEAD")
        stage = self.submit("verify.sh")
        self.publish_and_select(changed, "r2")
        self.calls.unlink()
        # Same netlist. The rerun would pass against r2 by bytes and the
        # historical gzip by geometry, but was submitted to verify r1.
        for target in (self.git("rev-parse", "HEAD"), historical):
            with self.subTest(target=target):
                self.git("checkout", "-q", "--detach", target)
                result = self.invoke("verify.sh", "--attach", stage, STUB_STREAM=self.stream(changed),
                                     STUB_GEOMETRY=SAME_GEOMETRY, FFT256_PNR_VERIFY_DIR=self.root / target)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("before the rerun and now selects", result.stderr)
                self.assertNotIn("reproduced", result.stdout)
                self.assertFalse(self.calls.exists())
        self.git("checkout", "-q", "--detach", r1)
        (self.layout / "note").write_text("unrelated change")
        self.commit("keep the selection")
        result = self.invoke("verify.sh", "--attach", stage, STUB_STREAM=self.stream(data))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("reproduced", result.stdout)

    def test_redirected_scratch_parent_does_not_substitute_an_old_run(self):
        data = bytes(LIMIT + 1)
        self.publish_and_select(data)
        old = self.root / "old"
        result = self.invoke("verify.sh", FFT256_PNR_VERIFY_DIR=old, STUB_STREAM=self.stream(data))
        self.assertEqual(result.returncode, 0, result.stderr)
        latest = self.root / "latest"
        changed = data[:-1] + b"x"
        for mode in ("direct", "attach"):
            with self.subTest(mode=mode):
                fresh = self.root / mode
                fresh.mkdir()
                latest.symlink_to(fresh, target_is_directory=True)
                args = () if mode == "direct" else ("--attach", self.submit("verify.sh"))
                result = self.invoke("verify.sh", *args, STUB_STREAM=self.stream(changed),
                                     FFT256_PNR_VERIFY_DIR=latest,
                                     STUB_DURING_BUILD=f"ln -sfn '{old}' '{latest}'")
                self.assertEqual(latest.resolve(), old)
                latest.unlink()
                self.assertEqual(gzip.decompress((fresh / "run" / f"{TOP}.gds.gz").read_bytes()), changed)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("not byte for byte", result.stderr)
                self.assertNotIn("reproduced", result.stdout)

    def test_regenerated_stream_is_compared_with_the_selected_entry_offline(self):
        data = noise(LIMIT + 1)
        self.publish_and_select(data)
        self.stop_store()
        self.calls.unlink()
        before = self.tree()
        for mode in ("direct", "attach"):
            with self.subTest(mode=mode):
                # Equal bytes pass although the stub reports another geometry for each stream.
                result = self.verify(mode, STUB_STREAM=self.stream(data))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("reproduced: the regenerated stream has the selected entry's SHA-256 and size",
                              result.stdout)
        calls = self.calls.read_text()
        self.assertNotIn("artifact", calls)
        self.assertNotIn("stats", calls)
        # The rerun is scratch: the checkout is as it was committed.
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.git("status", "--porcelain", "--", "layout", "manifests", "netlist"), "")

    def test_one_changed_byte_fails_even_with_equal_geometry(self):
        data = noise(LIMIT + 1)
        self.publish_and_select(data)
        changed = data[:-1] + bytes([data[-1] ^ 1])
        # The historical gzip holds exactly the changed bytes: it is not the selection.
        self.historical.write_bytes(gzip.compress(changed))
        self.commit("an earlier route that the rerun happens to equal")
        before = self.tree()
        for mode in ("direct", "attach"):
            with self.subTest(mode=mode):
                result = self.verify(mode, STUB_STREAM=self.stream(changed), STUB_GEOMETRY=SAME_GEOMETRY)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("not byte for byte the entry layout/revisions/r1/artifacts.manifest.json names",
                              result.stderr)
                self.assertNotIn("reproduced", result.stdout)
        self.assertEqual(self.tree(), before)

    def test_rerun_that_did_not_route_the_expected_netlist_does_not_count(self):
        # The regenerated stream is byte for byte the selected one throughout.
        data = bytes(LIMIT + 1)
        self.publish_and_select(data)
        self.assert_only_a_route_of_the_expected_netlist_counts(STUB_STREAM=self.stream(data))

    def test_dropped_store_reference_does_not_select_the_geometry_comparison(self):
        data = noise(LIMIT + 1)
        out = self.publish_and_select(data)
        # The ignored copy the collector leaves is at the attested path, with the attested bytes.
        (out / f"{TOP}.gds").write_bytes(data)
        (out / ".gitignore").write_text(f"/.gitignore\n/{TOP}.gds\n")
        rerun = dict(STUB_STREAM=self.stream(data[:-1] + bytes([data[-1] ^ 1])), STUB_GEOMETRY=SAME_GEOMETRY)
        for mode in ("direct", "attach"):
            self.assertEqual(self.verify(mode, **rerun).returncode, 1)
        stage = self.submit("verify.sh", **rerun)
        self.calls.unlink()
        block = self.manifests / "sky130-dsp-fft.json"
        doc = json.loads(block.read_text())
        del doc["evidence"]["2"]["artifact_manifest"]
        block.write_text(json.dumps(doc))
        self.commit("lose the store reference")
        self.assertEqual(self.git("status", "--porcelain", "--", "layout"), "")
        for args in (("--submit-only",), (), ("--attach", stage)):
            with self.subTest(args=args[:1]):
                result = self.invoke("verify.sh", *args, **rerun)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("names no artifact_manifest", result.stderr)
                self.assertNotIn("reproduced", result.stdout)
        self.assertFalse(self.calls.exists())

    def test_selection_that_changes_during_the_rerun_is_not_verified(self):
        historical = self.git("rev-parse", "HEAD")
        data = noise(LIMIT + 1)
        other = data[:-1] + bytes([data[-1] ^ 1])
        self.publish_and_select(data)
        r1 = self.git("rev-parse", "HEAD")
        self.committed.write_text("a later netlist\n")
        self.commit("the design moves on")
        self.publish_and_select(other, "r2")
        r2 = self.git("rev-parse", "HEAD")
        # Each rerun routes the netlist of the selection it started from, and its
        # geometry never differs. Its bytes are the ones either selection names.
        for before, after in ((historical, r1), (r1, r2), (r1, historical), (r2, r1)):
            for mode in ("direct", "attach"):
                for stream in (data, other):
                    with self.subTest(before=before, after=after, mode=mode, changed=stream is other):
                        self.git("checkout", "-q", "--detach", before)
                        result = self.verify(mode, STUB_STREAM=self.stream(stream), STUB_GEOMETRY=SAME_GEOMETRY,
                                             STUB_BEFORE_PUBLISH=f"git -C '{self.root}' checkout -q {after}")
                        self.assertEqual(self.git("rev-parse", "HEAD"), after)
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertIn("before the rerun and now selects", result.stderr)
                        self.assertNotIn("reproduced", result.stdout)
        # A commit that leaves the selection alone does not cost the rerun.
        for before, stream in ((historical, data), (r1, data)):
            self.git("checkout", "-q", "--detach", before)
            (self.layout / "note").write_text(before)
            self.commit("something else")
            after = self.git("rev-parse", "HEAD")
            self.git("checkout", "-q", "--detach", before)
            result = self.verify("attach", STUB_STREAM=self.stream(stream), STUB_GEOMETRY=SAME_GEOMETRY,
                                 STUB_BEFORE_PUBLISH=f"git -C '{self.root}' checkout -q {after}")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.git("rev-parse", "HEAD"), after)

    def test_stage_routed_from_another_netlist_is_rejected(self):
        self.publish_and_select(bytes(LIMIT + 1))
        stage = self.submit(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "trial-out")
        self.calls.unlink()
        result = self.invoke("verify.sh", "--attach", stage)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("input netlist", result.stderr)
        # The design has moved on since the selected revision was routed.
        self.committed.write_text("a later netlist\n")
        for args in (("--submit-only",), ()):
            result = self.invoke("verify.sh", *args)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("was routed from a netlist with SHA-256", result.stderr)
        self.assertFalse(self.calls.exists())

    def test_selection_that_does_not_hold_together_is_refused(self):
        out = self.publish_and_select(bytes(LIMIT + 1))
        block = self.manifests / "sky130-dsp-fft.json"
        attestation = self.manifests / "item2-attestation.json"

        def edit(path, change):
            doc = json.loads(path.read_text())
            change(doc)
            path.write_text(json.dumps(doc))

        stale = "sha256:" + "0" * 64
        cases = {
            "block manifest pin": lambda: edit(block, lambda d: d["evidence"]["2"].update(content_hash=stale)),
            "content_hash": lambda: edit(attestation, lambda d: d["provenance"]["input"].update(content_hash=stale)),
            "artifact_member": lambda: edit(block, lambda d: d["evidence"]["2"].update(artifact_member="other.gds")),
            "nowhere": lambda: edit(out / "artifacts.manifest.json", lambda d: d["entries"][0].update(name="other.gds")),
            "more than once": lambda: edit(out / "artifacts.manifest.json", lambda d: d["entries"].append(
                dict(d["entries"][0], sha256="1" * 64))),
            "stream.sha256": lambda: edit(out / "summary.json", lambda d: d["stream"].update(sha256="1" * 64)),
            "says was routed": lambda: edit(out / "summary.json", lambda d: d["design"]["netlist"].update(
                sha256="1" * 64)),
            "names no input netlist": lambda: edit(out / "pnr_response.json", lambda d: d["provenance"].pop("input")),
            "P&R response layout/revisions/r1/pnr_response.json is not committed": (out / "pnr_response.json").unlink,
            "revision summary layout/revisions/r1/summary.json is not committed": (out / "summary.json").unlink,
            "artifact manifest layout/revisions/r1/artifacts.manifest.json is not committed":
                (out / "artifacts.manifest.json").unlink,
            "outside the checkout": lambda: edit(block, lambda d: d["evidence"]["2"].update(
                artifact_manifest="../elsewhere.json")),
        }
        self.calls.unlink()

        def refused(message):
            # The historical gzip is present throughout and is never what gets compared.
            for script, args in (("revision.py", ("selected",)), ("verify.sh", ()), ("verify.sh", ("--submit-only",))):
                result = self.invoke(script, *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)

        for message, damage in cases.items():
            with self.subTest(message):
                damage()
                refused("is not as HEAD holds it")
                self.commit("damage")
                refused(message)
                self.git("reset", "-q", "--hard", "HEAD~1")
        # A second row with the same digest and another size, in either order.
        for order in (1, -1):
            with self.subTest("same digest, another size", order=order):
                edit(out / "artifacts.manifest.json", lambda d: d.update(
                    entries=[d["entries"][0], dict(d["entries"][0], size=LIMIT + 11)][::order]))
                self.commit("damage")
                refused("more than once")
                self.git("reset", "-q", "--hard", "HEAD~1")
        with self.subTest("the input netlist is the committed summary's"):
            self.committed.write_text("another netlist\n")
            edit(out / "summary.json", lambda d: d["design"]["netlist"].update(
                sha256=hashlib.sha256(self.committed.read_bytes()).hexdigest()))
            refused("summary.json is not as HEAD holds it")
            self.git("checkout", "-q", "--", "layout", "netlist")
        self.assertFalse(self.calls.exists())
        self.assertEqual(json.loads(self.invoke("revision.py", "selected").stdout)["storage"], "store")


    # --- replay -------------------------------------------------------------

    REPLAYS = (("attest.sh",), ("drc.sh",), ("drc.sh", "--check"), ("../lvs/run.sh",), ("../lvs/run.sh", "--check"),
               ("../erc/run.sh",), ("../erc/run.sh", "--check"))

    def add_replays(self):
        for name in ("layout/attest.sh", "layout/drc.sh", "layout/drc-request.json", "layout/drc-negctl.gds",
                     "layout/drc-rule-categories.txt", "lvs/run.sh", "lvs/fft256_stream.lvs.request.json",
                     "erc/run.sh", "erc/fft256_stream.erc.spec.json"):
            (self.root / name).parent.mkdir(exist_ok=True)
            shutil.copy2(ROOT / name, self.root / name)
        shutil.copyfile(ROOT / ".gitignore", self.root / ".gitignore")
        (self.root / f"layout/out/{TOP}.asbuilt.v").write_text("historical as-built\n")
        uvx = self.root / "uvx"
        uvx.write_text(STUB_UVX)
        uvx.chmod(0o755)
        self.checked = self.root / "checked"
        self.git("add", "--", ".gitignore", "lvs", "erc")
        self.git("add", "-f", "--", f"layout/out/{TOP}.asbuilt.v")
        self.commit("the replays")

    def replay(self, script, *args, **overrides):
        """Run SCRIPT; return its result and what the pinned klt read, if it was started."""
        self.checked.write_text("")
        result = self.invoke(script, *args, CHECKED=str(self.checked), FFT256_ATTEST_KLT="", **overrides)
        return result, [json.loads(line) for line in self.checked.read_text().splitlines()]

    def select_for_replay(self, data):
        self.add_replays()
        out = self.publish_and_select(data)
        attestation = json.loads((self.manifests / "item2-attestation.json").read_text())
        attestation["provenance"]["klt_reinstall_spec"] = "klayout-tools==0.0.0"
        (self.manifests / "item2-attestation.json").write_text(json.dumps(attestation))
        self.commit("say what minted the attestation")
        return out

    def test_replays_read_the_selected_revision_while_the_historical_stream_is_there(self):
        data = noise(LIMIT + 1)
        out = self.select_for_replay(data)
        digest = hashlib.sha256(data).hexdigest()
        rel = out.relative_to(self.root).as_posix()
        self.assertTrue(self.historical.is_file())
        before = {k: v for k, v in self.tree().items() if not k.startswith(rel)}
        for local in ("absent", "left by another run"):
            for args in self.REPLAYS:
                with self.subTest(args=args, local=local):
                    stream = out / f"{TOP}.gds"
                    stream.unlink(missing_ok=True)
                    if local != "absent":
                        stream.write_bytes(b"something else")
                    self.calls.write_text("")
                    result, [seen] = self.replay(*args, FFT256_LVS_FORCE="1", FFT256_ERC_FORCE="1")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(seen["stream"], digest)
                    self.assertIn(f"artifact get {rel}/artifacts.manifest.json#{rel}/{TOP}.gds", self.calls.read_text())
                    self.assertEqual(stream.read_bytes(), data)
                    if args[0] == "../lvs/run.sh":
                        # Request and reference go with the stream.
                        self.assertEqual(seen["reference"], hashlib.sha256((out / f"{TOP}.asbuilt.v").read_bytes()).hexdigest())
                    if args == ("drc.sh",):
                        self.assertEqual(seen["name"], f"{rel}/{TOP}.gds")
        # Each report is beside the stream; the historical ones and their requests stay.
        for name in ("drc-request.json", "drc-report.json", f"{TOP}.lvs.request.json", f"{TOP}.lvs.report.json.gz",
                     f"{TOP}.erc.report.json.gz"):
            self.assertTrue((out / name).is_file(), name)
        self.assertEqual({k: v for k, v in self.tree().items() if not k.startswith(rel)}, before)
        self.assertEqual(self.git("status", "--porcelain", "--", "lvs", "erc"), "")
        self.assertEqual(list(self.root.glob("fft256-drc-tree.*")), [])
        self.git("add", "--", "layout")
        self.assertNotIn(f"{rel}/{TOP}.gds", self.git("ls-files").splitlines())
        _, [seen] = self.replay("../erc/run.sh", "--generate-spec")
        self.assertEqual(seen["response"], f"{rel}/pnr_response.json")

    def test_replay_stops_when_the_store_does_not_deliver_the_selected_bytes(self):
        data = noise(LIMIT + 1)
        out = self.select_for_replay(data)
        for args in self.REPLAYS:  # so that each --check has a report
            result, _ = self.replay(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
        before = self.tree()
        stored = self.store / "objects" / self.entry(out)["uri"].removeprefix("artifact:")

        def refused(label):
            for args in self.REPLAYS:
                with self.subTest(label, args=args):
                    result, seen = self.replay(*args, FFT256_LVS_FORCE="1", FFT256_ERC_FORCE="1")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("klt artifact get", result.stderr)
                    # A good copy from before, or the historical gzip, is no substitute.
                    self.assertEqual(seen, [])
                    self.assertEqual(self.tree(), before)

        self.break_downloads()
        refused("refused by the broker")
        self.mend_downloads()
        stored.write_bytes(data[:-1] + b"x")
        refused("corrupt object")
        stored.unlink()
        refused("missing object")

    CHECKS = tuple(args for args in REPLAYS if args[-1] == "--check")
    FRESH = tuple(args for args in REPLAYS if len(args) == 1 and args[0] != "attest.sh")
    REPORTS = ("drc-report.json", f"{TOP}.lvs.report.json.gz", f"{TOP}.erc.report.json.gz")

    def test_check_refuses_a_report_of_the_historical_route_beside_the_selected_stream(self):
        self.add_replays()
        for args in self.FRESH:
            self.assertEqual(self.replay(*args)[0].returncode, 0)
        historical = (self.layout, self.root / "lvs", self.root / "erc")
        held = [(top / name).read_bytes() for top, name in zip(historical, self.REPORTS)]
        out = self.publish_and_select(noise(LIMIT + 1))
        for name, blob in zip(self.REPORTS, held):
            (out / name).write_bytes(blob)
        for args in self.CHECKS:
            with self.subTest(args=args):
                result, seen = self.replay(*args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("read the stream", result.stderr)
                self.assertEqual(seen, [])
        # The right stream against another as-built netlist is not the route either.
        self.assertEqual(self.replay("../lvs/run.sh", FFT256_LVS_FORCE="1")[0].returncode, 0)
        (out / f"{TOP}.asbuilt.v").write_text("another as-built\n")
        result, seen = self.replay("../lvs/run.sh", "--check")
        self.assertEqual((result.returncode, seen), (1, []))
        self.assertIn("read the reference netlist", result.stderr)

    def test_selection_that_changes_during_a_replay_publishes_nothing(self):
        self.add_replays()
        historical = self.git("rev-parse", "HEAD")
        out = self.publish_and_select(noise(LIMIT + 1))
        selected = self.git("rev-parse", "HEAD")
        # Keep the revision's files: only the record moves.
        switch = (f"git -C '{self.root}' -c core.hooksPath=/dev/null update-ref HEAD {historical} && "
                  f"git -C '{self.root}' checkout -q {historical} -- manifests")
        for when in ("STUB_DURING_GET", "STUB_DURING_RUN"):
            for args in self.FRESH + (self.CHECKS if when == "STUB_DURING_GET" else ()):
                with self.subTest(when=when, args=args):
                    before = self.tree()
                    result, seen = self.replay(*args, **{when: switch})
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("now selects", result.stderr)
                    self.assertEqual(len(seen), when == "STUB_DURING_RUN")
                    self.assertEqual([name for name in self.REPORTS if (out / name).exists()], [])
                    after = self.tree()
                    for name in [n for n in after if n.startswith("manifests/") or n not in before]:
                        after.pop(name)
                    self.assertEqual({k: v for k, v in before.items() if k in after}, after)
                    self.assertFalse((self.layout / "drc-report.json").exists())
                    self.assertFalse((self.root / f"lvs/{TOP}.lvs.report.json.gz").exists())
                    self.git("reset", "-q", "--hard", selected)
                    (out / f"{TOP}.gds").unlink(missing_ok=True)

    def test_fetch_does_not_write_through_a_link(self):
        data = noise(LIMIT + 1)
        out = self.publish_and_select(data)
        selection = self.invoke("revision.py", "selected").stdout
        stream, tracked = out / f"{TOP}.gds", self.historical.read_bytes()
        stream.symlink_to(self.historical)
        result = self.invoke("revision.py", "fetch", selection)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("by a symbolic link", result.stderr)
        self.assertTrue(stream.is_symlink())
        self.assertEqual(self.historical.read_bytes(), tracked)
        # A directory on the way is no different.
        stream.unlink()
        moved = out.with_name("elsewhere")
        out.rename(moved)
        out.symlink_to(moved, target_is_directory=True)
        self.assertEqual(self.invoke("revision.py", "fetch", selection).returncode, 1)
        self.assertFalse((moved / stream.name).exists())
        out.unlink()
        moved.rename(out)
        self.assertEqual(self.invoke("revision.py", "fetch", selection).returncode, 0)
        self.assertEqual(stream.read_bytes(), data)
        # Nor is the request written through one to the committed template.
        template = self.layout / "drc-request.json"
        shutil.copy2(ROOT / "layout/drc-request.json", template)
        held = template.read_bytes()
        (out / template.name).symlink_to(template)
        self.assertEqual(self.invoke("revision.py", "request", "layout/drc-request.json", selection).returncode, 0)
        self.assertEqual(template.read_bytes(), held)
        self.assertFalse((out / template.name).is_symlink())

    def test_stored_stream_in_layout_out_is_replayed_from_there(self):
        self.add_replays()
        self.git("rm", "-r", "-q", "--", "layout/out")
        self.commit("drop the historical run")
        data = noise(LIMIT + 1)
        overrides = dict(FFT256_PNR_OUT=self.out, STUB_STREAM=self.stream(data))
        result = self.invoke("run.sh", "--attach", self.submit(**overrides), **overrides)
        self.assertEqual(result.returncode, 0, result.stderr)
        digest = hashlib.sha256(data).hexdigest()
        self.select({"file": "manifests/item2-attestation.json",
                     "artifact_manifest": "layout/out/artifacts.manifest.json"},
                    f"layout/out/{TOP}.gds", f"sha256:{digest}")
        self.commit("select it")
        for args in self.FRESH + self.CHECKS:
            with self.subTest(args=args):
                result, [seen] = self.replay(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(seen["stream"], digest)
        self.git("add", "--", "layout")
        held = self.git("ls-files", "--", "layout/out").splitlines()
        for name in (*self.REPORTS, "drc-request.json", f"{TOP}.lvs.request.json"):
            self.assertIn(f"layout/out/{name}", held)
        self.assertNotIn(f"layout/out/{TOP}.gds", held)
        # What belongs to the historical route is not written.
        self.assertFalse((self.layout / "drc-report.json").exists())
        self.assertEqual(self.git("status", "--porcelain", "--", "lvs", "erc"), "")

    def test_drc_of_a_stream_over_the_upload_cap_reads_the_pinned_public_copy(self):
        self.add_replays()
        data = bytes((64 << 20) + 1)
        out = self.publish_and_select(data)
        digest = hashlib.sha256(data).hexdigest()
        result, seen = self.replay("drc.sh")
        self.assertEqual((result.returncode, seen), (1, []))
        self.assertIn("FFT256_DRC_STREAM_URL", result.stderr)
        url = f"https://example.invalid/releases/download/r1/{TOP}.gds"
        result, [seen] = self.replay("drc.sh", FFT256_DRC_STREAM_URL=url)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((seen["url"], seen["stream"]), (url, digest))
        self.assertEqual(seen["client"], "klayout-tools==0.10.18")
        self.assertLess(seen["uploaded"], 1 << 20)
        request = json.loads((out / "drc-request.json").read_text())
        self.assertEqual((request["file"], request["expect_input_hash"]), (url, f"sha256:{digest}"))
        self.assertEqual(self.replay("drc.sh", "--check")[0].returncode, 0)

    def test_drc_of_a_tracked_stream_takes_no_url(self):
        self.add_replays()
        result, seen = self.replay("drc.sh", FFT256_DRC_STREAM_URL="https://example.invalid/x.gds")
        self.assertEqual((result.returncode, seen), (1, []))
        self.assertIn("is in Git", result.stderr)

    def test_tracked_stream_is_replayed_without_the_store(self):
        self.add_replays()
        self.calls.write_text("")
        digest = hashlib.sha256(self.historical.read_bytes()).hexdigest()
        for args in self.REPLAYS[1:]:
            with self.subTest(args=args):
                result, [seen] = self.replay(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(seen["stream"], digest)
        self.assertEqual(self.calls.read_text(), "")
        for report in ("layout/drc-report.json", f"lvs/{TOP}.lvs.report.json.gz", f"erc/{TOP}.erc.report.json.gz"):
            self.assertTrue((self.root / report).is_file(), report)
        self.historical.write_bytes(b"rewritten")
        for args in self.REPLAYS:
            result, seen = self.replay(*args, FFT256_LVS_FORCE="1", FFT256_ERC_FORCE="1")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(seen, [])


class StubStore(StoredLayoutCases, RouteFixture):
    """The stub `klt artifact put`: runs wherever the flow scripts do."""

    def start_store(self):
        self.store_env = {"STUB_STORE_DIR": str(self.store)}

    def break_uploads(self):
        self.store_env["STUB_PUT_FAIL"] = "1"

    def mend_uploads(self):
        del self.store_env["STUB_PUT_FAIL"]

    stop_store = break_uploads

    def break_downloads(self):
        self.store_env["STUB_GET_FAIL"] = "1"

    def mend_downloads(self):
        del self.store_env["STUB_GET_FAIL"]

    def test_bytes_klt_reports_as_verified_are_checked_again(self):
        data = noise(LIMIT + 1)
        out = self.publish_and_select(data)
        stored = self.store / "objects" / self.entry(out)["uri"].removeprefix("artifact:")
        stored.write_bytes(b"other bytes")
        selection = self.invoke("revision.py", "selected").stdout
        result = self.invoke("revision.py", "fetch", selection, STUB_GET_UNCHECKED="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("did not deliver the bytes", result.stderr)
        self.assertFalse((out / f"{TOP}.gds").exists())


class TestStore(StoredLayoutCases, RouteFixture):
    """The installed klt's own client against its loopback test store."""

    @classmethod
    def setUpClass(cls):
        cls.real_klt = shutil.which("klt")
        if not cls.real_klt or subprocess.run([cls.real_klt, "artifact", "test-store", "--help"],
                                              capture_output=True).returncode:
            raise unittest.SkipTest("the installed klt has no `klt artifact test-store`")

    def start_store(self):
        self.server = subprocess.Popen(
            [self.real_klt, "artifact", "test-store", "--dir", str(self.store), "--format", "json"],
            stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.stop_store)
        serving = json.loads(self.server.stdout.readline())
        self.assertTrue(serving["test_store"])
        self.store_env = {"REAL_KLT": self.real_klt, "KLT_ARTIFACT_BROKER": serving["broker"]}

    def stop_store(self):
        if self.server.poll() is None:
            self.server.terminate()
            self.server.wait(timeout=30)
        self.server.stdout.close()

    def break_uploads(self):
        (self.store / "faults.json").write_text(json.dumps({"refuse": {"status": 403, "ops": ["put"]}}))

    def mend_uploads(self):
        (self.store / "faults.json").unlink()

    def break_downloads(self):
        (self.store / "faults.json").write_text(json.dumps({"refuse": {"status": 403, "ops": ["get"]}}))

    mend_downloads = mend_uploads

    def test_published_entry_verifies_against_the_store_and_is_marked_as_a_test(self):
        result, out = self.collect("r1", noise(LIMIT + 1))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("not evidence", result.stderr)
        [stored] = [c for c in json.loads((out / "summary.json").read_text())["checks"] if c["check"] == "stream_stored"]
        self.assertTrue(stored["test_store"])
        rel = out.relative_to(self.root).as_posix()

        def verify():
            return subprocess.run(
                [self.real_klt, "artifact", "verify", f"{rel}/artifacts.manifest.json", "--format", "json"],
                cwd=self.root, capture_output=True, text=True,
                env={"PATH": "/usr/bin:/bin", "KLT_ARTIFACT_BROKER": self.store_env["KLT_ARTIFACT_BROKER"]})

        report = verify()
        self.assertEqual(report.returncode, 0, report.stderr)
        verified = json.loads(report.stdout)
        self.assertEqual((verified["status"], verified["mode"]), ("ok", "test_store"))
        self.assertEqual(verified["entries"][0]["name"], f"{rel}/{TOP}.gds")
        # A corrupted object is caught by the store-backed check, which the offline one cannot see.
        stored_object = self.store / "objects" / self.entry(out)["uri"].removeprefix("artifact:")
        stored_object.write_bytes(bytes(LIMIT + 1))
        self.assertEqual(verify().returncode, 3)


if __name__ == "__main__":
    unittest.main()

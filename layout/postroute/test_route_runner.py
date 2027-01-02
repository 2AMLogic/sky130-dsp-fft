"""Exercise submission and cross-session collection with a local batch stub."""

import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from postroute import ROOT, TOP

SAME_GEOMETRY = "sha256:" + "a" * 64

# `klt artifact put` and `get` as the stub `klt` answers them when no real one is
# named: one object under $STUB_STORE_DIR/objects/<key> and a one-entry manifest.
STUB_PUT = r"""
import argparse, hashlib, json, os, shutil, sys
from pathlib import Path
if sys.argv[2] == "get":
    _, _, ref, _, out, _, _ = sys.argv[1:]  # artifact get MANIFEST#NAME -o OUT --format json
    manifest, name = ref.split("#", 1)
    [entry] = [e for e in json.loads(Path(manifest).read_text())["entries"] if e["name"] == name]
    stored = Path(os.environ["STUB_STORE_DIR"], "objects", entry["uri"].removeprefix("artifact:"))
    if os.environ.get("STUB_GET_FAIL") or not stored.is_file():
        sys.exit('{"error": {"command": "artifact get", "code": "broker_refused"}}')
    data = stored.read_bytes()
    if hashlib.sha256(data).hexdigest() != entry["sha256"] and not os.environ.get("STUB_GET_UNCHECKED"):
        sys.exit('{"error": {"command": "artifact get", "code": "hash_mismatch"}}')
    Path(out).write_bytes(data)
    print(json.dumps({"schema_version": 1, "status": "verified", "sha256": entry["sha256"], "output": out}))
    sys.exit()
ap = argparse.ArgumentParser()
ap.add_argument("verb", choices=["put"])
ap.add_argument("file", type=Path)
for flag in ("--name", "--media-type", "--manifest", "--commit", "--format"):
    ap.add_argument(flag, required=True)
args = ap.parse_args(sys.argv[2:])
if os.environ.get("STUB_PUT_FAIL"):
    sys.exit('{"error": {"command": "artifact put", "code": "broker_refused"}}')
assert not Path(args.manifest).exists(), "a revision gets a new manifest"
digest = hashlib.sha256(args.file.read_bytes()).hexdigest()
key = f"evidence/fixture__sky130-dsp-fft/{digest[:2]}/{digest}"
stored = Path(os.environ["STUB_STORE_DIR"], "objects", key)
stored.parent.mkdir(parents=True, exist_ok=True)
shutil.copyfile(args.file, stored)
entry = {"sha256": digest, "size": args.file.stat().st_size, "kind": "evidence",
         "producer": {"tool": "klt", "version": "0.0.0+stub", "loom.repo": "fixture/sky130-dsp-fft",
                      "commit": args.commit},
         "uri": f"artifact:{key}", "name": args.name, "media_type": args.media_type}
Path(args.manifest).write_text(json.dumps({"schema_version": 1, "entries": [entry]}, indent=2) + "\n")
print(json.dumps({"schema_version": 1, "status": "stored", "manifest": args.manifest, "entries": [entry],
                  "objects": [{"sha256": digest, "key": key, "uploaded": True}],
                  "merge": {"appended": 1, "restamped": 0}}))
"""


# Loaded by every python3 the flow starts. Each hook is a shell command run once:
# $STUB_BEFORE_BUILD when the response has been checked and nothing is written yet,
# $STUB_DURING_BUILD when the stream is about to be compressed or uploaded,
# $STUB_DURING_GET once a stored stream has been downloaded, and
# $STUB_BEFORE_PUBLISH just before the rename that publishes $FFT256_PNR_OUT.
SITE_HOOK = r"""
import os, subprocess, tempfile
rename, run, mkdtemp = os.rename, subprocess.run, tempfile.mkdtemp
def hook(name):
    command = os.environ.pop(name, None)
    if command:
        run(["sh", "-c", command], check=True)
def hooked_rename(src, dst, **kwargs):
    if os.fspath(dst) == os.path.realpath(os.environ.get("FFT256_PNR_OUT", "")):
        hook("STUB_BEFORE_PUBLISH")
    return rename(src, dst, **kwargs)
def hooked_run(argv, *args, **kwargs):
    if argv[0] == "gzip" or argv[:3] == ["klt", "artifact", "put"]:
        hook("STUB_DURING_BUILD")
    result = run(argv, *args, **kwargs)
    if argv[:3] == ["klt", "artifact", "get"]:
        hook("STUB_DURING_GET")
    return result
def hooked_mkdtemp(suffix=None, prefix=None, dir=None):
    if ".collecting." in (prefix or ""):
        hook("STUB_BEFORE_BUILD")
    return mkdtemp(suffix, prefix, dir)
os.rename, subprocess.run, tempfile.mkdtemp = hooked_rename, hooked_run, hooked_mkdtemp
"""


class RouteFixture(unittest.TestCase):
    """A Git checkout of the flow scripts in a scratch tree, with a stub `klt` first on PATH."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Resolved, as the flow prints its paths: TMPDIR may be a symlink.
        self.root = Path(tmp.name).resolve()
        self.layout = self.root / "layout"
        self.out = self.layout / "out"
        self.out.mkdir(parents=True)
        for name in ("run.sh", "verify.sh", "revision.py", "pnr_request.json"):
            shutil.copy2(ROOT / "layout" / name, self.layout / name)
        # Item 2 of the block manifest selects the stream verify.sh compares with.
        self.manifests = self.root / "manifests"
        self.manifests.mkdir()
        self.store_env = {}
        self.committed = self.root / "netlist/fft256_stream.sky130_fd_sc_hd.v"
        self.committed.parent.mkdir()
        self.committed.write_text("committed netlist\n")
        self.trial = self.root / "trial.v"
        self.trial.write_text("trial netlist\n")
        self.calls = self.root / "calls"
        klt = self.root / "klt"
        klt.write_text("""#!/bin/sh
set -eu
echo "$*" >> "$CALLS"
if [ "$1" = stats ]; then
    if [ -n "${STUB_STATS:-}" ]; then
        echo "$STUB_STATS"
        exit 0
    fi
    digest=${STUB_GEOMETRY:-sha256:$(gzip -dc "$5" | sha256sum | cut -d' ' -f1)}
    printf '{"geometry_digest":"%s"}\\n' "$digest"
    exit 0
fi
if [ "$1" = artifact ]; then
    [ -z "${REAL_KLT:-}" ] || exec "$REAL_KLT" "$@"
    exec python3 "$STUB_PUT" "$@"
fi
test -s pnr_request.json
run=.klt/place-and-route
mkdir -p "$run"
# The job routes what was uploaded at submission, whatever the stage holds later.
# klt merges what it received into the run directory; $STUB_OMIT was not delivered.
route() {
    input=.klt/uploaded.v
    [ -f "$input" ] || input=netlist.v
    [ "${STUB_OMIT:-}" = fft256_stream.v ] || cp "$input" "$run/fft256_stream.v"
    if [ "${STUB_OMIT:-}" = fft256_stream.gds ]; then
        :
    elif [ -n "${STUB_STREAM:-}" ]; then
        cp "$STUB_STREAM" "$run/fft256_stream.gds"
    else
        echo stream > "$run/fft256_stream.gds"
    fi
    bound=$(printf ',"input":{"content_hash":"sha256:%s%s","role":"netlist"}' \\
        "$(sha256sum < "$input" | cut -d' ' -f1)" "${STUB_INPUT_SUFFIX:-}")
    [ -z "${STUB_NO_INPUT:-}" ] || bound=
    printf '{"status":"%s","stage_reached":"%s","engine":"openroad","engine_version":"stub-engine","provenance":{"klt_version":"0.0.0+runner","pdk":{"name":"sky130A","version":"stub-pdk"},"deck":{"name":"stub-lib","content_hash":"sha256:lib"}%s},"environment":{"remote":{"job_id":"test-job"}}}\\n' \\
        "${STUB_STATUS:-ok}" "${STUB_STAGE_REACHED:-route}" "$bound"
}
case " $* " in
    *" --submit-only "*)
        cp netlist.v .klt/uploaded.v
        echo '{"job_id":"test-job"}' | tee "$run/par-submit.json" ;;
    *" --attach "*) route ;;
    *" place-and-route "*) route ;;
    *) exit 2 ;;
esac
""")
        klt.chmod(0o755)
        self.stub_put = self.root / "stub_put.py"
        self.stub_put.write_text(STUB_PUT)
        self.site = self.root / "site"
        self.site.mkdir()
        (self.site / "sitecustomize.py").write_text(SITE_HOOK)
        self.git("init", "-q", "-b", "main")
        self.commit("the design")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
             "-c", "commit.gpgsign=false", *args],
            env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"},
            check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        self.git("add", "--", "layout", "manifests", "netlist")
        self.git("commit", "-q", "-m", message)

    def track(self, data):
        """Commit DATA as the gzip-compressed stream of layout/out, routed from the
        committed netlist, and select it."""
        stream = self.out / f"{TOP}.gds.gz"
        stream.write_bytes(gzip.compress(data))
        netlist = hashlib.sha256(self.committed.read_bytes()).hexdigest()
        (self.out / "pnr_response.json").write_text(
            json.dumps({"provenance": {"input": {"content_hash": f"sha256:{netlist}"}}}))
        self.select({"file": "manifests/item2-attestation.json"}, f"layout/out/{TOP}.gds.gz",
                    f"sha256:{hashlib.sha256(stream.read_bytes()).hexdigest()}")
        self.commit("a route tracked in Git")
        return stream

    def select(self, cite, stream, content_hash):
        """Point item 2 of the fixture's block manifest at STREAM."""
        bound = {"path": {"path": stream, "scope": "repo"}, "content_hash": content_hash}
        cite = dict(cite, content_hash=content_hash)
        (self.root / cite["file"]).write_text(json.dumps({"provenance": {"input": bound}}))
        (self.manifests / "sky130-dsp-fft.json").write_text(json.dumps({"evidence": {"2": cite}}))

    def invoke(self, script, *args, checkout=None, **overrides):
        """Run SCRIPT of this checkout, or of the worktree CHECKOUT."""
        checkout = checkout or self.root
        # No inherited setting may route a test to the fleet's artifact store.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("FFT256_", "KLT_ARTIFACT_", "STUB_", "REAL_KLT"))}
        env.update(PATH=f"{self.root}{os.pathsep}{env['PATH']}", TMPDIR=str(self.root),
                   CALLS=str(self.calls), STUB_PUT=str(self.stub_put), PYTHONPATH=str(self.site),
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env.update(self.store_env)
        env.update(overrides)
        return subprocess.run([checkout / "layout" / script, *args], cwd=checkout, env=env,
                              text=True, capture_output=True, timeout=120)

    def submit(self, script="run.sh", **overrides):
        result = self.invoke(script, "--submit-only", **overrides)
        self.assertEqual(result.returncode, 0, result.stderr)
        return Path(next(line.removeprefix("stage: ") for line in result.stdout.splitlines()
                         if line.startswith("stage: ")))

    def verify(self, mode, **overrides):
        """verify.sh in one blocking run, or as --submit-only then --attach."""
        scratch = tempfile.mkdtemp(dir=self.root, prefix="regenerated.")
        overrides = dict(overrides, FFT256_PNR_VERIFY_DIR=scratch)
        if mode == "direct":
            return self.invoke("verify.sh", **overrides)
        return self.invoke("verify.sh", "--attach", self.submit("verify.sh", **overrides), **overrides)

    def stream(self, data):
        """A file the stub route writes out as its stream."""
        fd, name = tempfile.mkstemp(dir=self.root, prefix="stream.")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return name

    def assert_only_a_route_of_the_expected_netlist_counts(self, **overrides):
        """Whatever its stream equals, verify.sh judges a rerun by its response first."""
        cases = {
            "another input": (dict(STUB_INPUT_SUFFIX="0"), "response_names_staged_netlist failed"),
            "no input hash": (dict(STUB_NO_INPUT="1"), "response_names_staged_netlist failed"),
            "failed route": (dict(STUB_STATUS="failed"), "route_completed failed"),
            "stopped early": (dict(STUB_STAGE_REACHED="cts"), "route_completed failed"),
        }
        for mode in ("direct", "attach"):
            self.assertEqual(self.verify(mode, **overrides).returncode, 0)
            for label, (answer, message) in cases.items():
                with self.subTest(label, mode=mode):
                    result = self.verify(mode, **overrides, **answer)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertNotIn("reproduced", result.stdout)
        with self.subTest("expected netlist put into the stage of another route"):
            stage = self.submit(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "trial-out")
            shutil.copyfile(self.committed, stage / "netlist.v")
            # Even copying a matching selection into the trial stage cannot
            # change the input the batch job actually routed.
            verification = self.submit("verify.sh", **overrides)
            shutil.copyfile(verification / "verification.json", stage / "verification.json")
            result = self.invoke("verify.sh", "--attach", stage, **overrides,
                                 FFT256_PNR_VERIFY_DIR=tempfile.mkdtemp(dir=self.root, prefix="regenerated."))
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("response_names_staged_netlist failed", result.stderr)
            self.assertNotIn("reproduced", result.stdout)


class RouteRunner(RouteFixture):
    def test_fresh_shell_attaches_to_saved_trial_destination(self):
        stage = self.submit(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT="layout/out trial")
        result = self.invoke("run.sh", "--attach", stage.relative_to(self.root))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.layout / "out trial" / f"{TOP}.asbuilt.v").read_bytes(),
                         self.trial.read_bytes())
        self.assertFalse(list(self.out.iterdir()))

    def test_protected_trial_destination_is_refused_on_submit_and_attach(self):
        alias = self.root / "alias"
        alias.symlink_to(self.out, target_is_directory=True)
        for destination in (alias, alias / "subdir"):
            with self.subTest(destination=destination):
                result = self.invoke("run.sh", "--submit-only", FFT256_PNR_NETLIST=self.trial,
                                     FFT256_PNR_OUT=destination)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.calls.exists())

        stage = self.submit(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "trial-out")
        result = self.invoke("run.sh", "--attach", stage, FFT256_PNR_OUT=alias)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("--attach", self.calls.read_text())
        self.assertFalse(list(self.out.iterdir()))

    def test_old_stage_can_collect_into_committed_out_only_with_committed_input(self):
        stage = self.root / "legacy-stage"
        run = stage / ".klt/place-and-route"
        run.mkdir(parents=True)
        (run / "par-submit.json").write_text('{"job_id":"test-job"}')
        request = json.loads((self.layout / "pnr_request.json").read_text())
        (stage / "pnr_request.json").write_text(json.dumps(dict(request, netlist="netlist.v")))
        staged = stage / "netlist.v"
        shutil.copyfile(self.trial, staged)
        result = self.invoke("run.sh", "--attach", stage)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not say how it was submitted", result.stderr)
        self.assertFalse(self.calls.exists())
        self.assertFalse(list(self.out.iterdir()))
        # Named as a trial it is collected as one.
        result = self.invoke("run.sh", "--attach", stage, FFT256_PNR_NETLIST=staged,
                             FFT256_PNR_OUT=self.root / "trial-out")
        self.assertEqual(result.returncode, 0, result.stderr)
        shutil.copyfile(self.committed, staged)
        result = self.invoke("run.sh", "--attach", stage)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.out / f"{TOP}.asbuilt.v").read_bytes(), self.committed.read_bytes())

    def test_verify_reproduces_committed_input_despite_inherited_trial_settings(self):
        self.track(b"stream\n")
        stage = self.submit("verify.sh", FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "wrong")
        self.assertEqual((stage / "netlist.v").read_bytes(), self.committed.read_bytes())
        result = self.invoke("verify.sh", "--attach", stage)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("reproduced:", result.stdout)

    def test_verify_rejects_trial_stage_before_attaching(self):
        self.track(b"stream\n")
        stage = self.submit(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "trial-out")
        result = self.invoke("verify.sh", "--attach", stage)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("--attach", self.calls.read_text())

    def test_verify_needs_the_selection_saved_at_submission(self):
        self.track(b"stream\n")
        stage = self.submit("verify.sh")
        saved = stage / "verification.json"
        saved.unlink()
        for contents in (None, "{", "null", "{}"):
            with self.subTest(contents=contents):
                if contents is not None:
                    saved.write_text(contents)
                result = self.invoke("verify.sh", "--attach", stage)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("verify.sh --submit-only", result.stderr)
                self.assertNotIn("--attach", self.calls.read_text())

    def test_tracked_stream_is_compared_by_geometry_not_by_bytes(self):
        self.track(b"stream written at 12:00\n")
        rerun = self.stream(b"stream written at 12:01\n")
        for mode in ("direct", "attach"):
            with self.subTest(mode=mode):
                same = self.verify(mode, STUB_STREAM=rerun, STUB_GEOMETRY=SAME_GEOMETRY)
                self.assertEqual(same.returncode, 0, same.stderr)
                self.assertIn("reproduced: the regenerated stream has the committed stream's geometry", same.stdout)
                # The stub digests the bytes unless told otherwise: the geometry has drifted.
                drifted = self.verify(mode, STUB_STREAM=rerun)
                self.assertEqual(drifted.returncode, 1, drifted.stderr)
                self.assertIn("does not reproduce the committed geometry", drifted.stderr)

    def test_unusable_geometry_digests_do_not_count_as_equal(self):
        self.track(b"reference\n")
        # klt stats can succeed and return null for an unavailable digest.
        invalid = (None, 1, "", "sha256:same", "a" * 64, "sha256:" + "g" * 64)
        reports = [{}] + [{"geometry_digest": value} for value in invalid]
        for report in reports:
            with self.subTest(report=report):
                result = self.verify("direct", STUB_STATS=json.dumps(report))
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("geometry_digest", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("reproduced", result.stdout)

    def test_rerun_that_did_not_route_the_expected_netlist_does_not_count(self):
        # The regenerated stream equals the tracked one throughout.
        self.track(b"stream\n")
        self.assert_only_a_route_of_the_expected_netlist_counts()

    def test_reference_stream_must_be_the_one_git_holds(self):
        rerun = dict(STUB_GEOMETRY=SAME_GEOMETRY)
        stream = self.track(b"stream\n")
        rel = stream.relative_to(self.root).as_posix()

        def refused(message):
            for args in (("--submit-only",), ()):
                result = self.invoke("verify.sh", *args, **rerun)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(message, result.stderr)
            self.assertFalse(self.calls.exists())

        tracked = stream.read_bytes()
        for label, damage in {"rewritten": lambda: stream.write_bytes(gzip.compress(b"other\n")),
                              "missing": stream.unlink}.items():
            with self.subTest(label):
                damage()
                refused("is missing" if label == "missing" else "is not the committed stream's")
                stream.write_bytes(tracked)
        with self.subTest("pinned to other bytes"):
            self.select({"file": "manifests/item2-attestation.json"}, rel, "sha256:" + "0" * 64)
            refused("is not as HEAD holds it")
            self.commit("a wrong pin")
            refused("block manifest pin")
            self.git("reset", "-q", "--hard", "HEAD~1")
        with self.subTest("staged, never committed"):
            self.git("rm", "-q", "--cached", "--", rel)
            self.git("commit", "-q", "-m", "a revision without this stream")
            self.git("add", "--", rel)
            refused("is not committed in Git")

    def test_tracked_stream_is_verified_only_from_the_netlist_it_was_routed_from(self):
        # Geometry is equal throughout: a comment in the netlist does not move a shape.
        self.track(b"stream\n")
        same = dict(STUB_GEOMETRY=SAME_GEOMETRY)
        original = self.committed.read_bytes()
        good = self.submit("verify.sh", **same)
        changed = original + b"// a comment\n"
        self.trial.write_bytes(changed)
        stage = self.submit(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "trial-out")
        self.calls.unlink()

        def refused(message, *runs):
            for args in runs:
                with self.subTest(message, args=args):
                    result = self.invoke("verify.sh", *args, **same)
                    self.assertIn(result.returncode, (1, 2), result.stderr)
                    self.assertIn(message, result.stderr)
                    self.assertNotIn("reproduced", result.stdout)
            self.assertFalse(self.calls.exists())

        everything = (("--submit-only",), (), ("--attach", stage), ("--attach", good))
        self.committed.write_bytes(changed)
        refused("was routed from a netlist with SHA-256", *everything)
        self.commit("the design moves on")
        refused("was routed from a netlist with SHA-256", *everything)
        self.committed.write_bytes(original)
        refused("requires a stage with the selected stream's input netlist", ("--attach", stage))

        # What the stream was routed from is what Git holds beside it, or nothing.
        response = self.out / "pnr_response.json"
        digest = hashlib.sha256(changed).hexdigest()
        response.write_text(json.dumps({"provenance": {"input": {"content_hash": f"sha256:{digest}"}}}))
        refused("pnr_response.json is not as HEAD holds it", *everything)
        for content in ({}, {"input": None}, {"input": {"content_hash": "sha256:"}}):
            response.write_text(json.dumps({"provenance": content}))
            self.commit("a response without an input")
            refused("names no input netlist", *everything)
        self.git("rm", "-q", "--", "layout/out/pnr_response.json")
        self.git("commit", "-q", "-m", "no response")
        refused("pnr_response.json is not committed", *everything)

    def test_verify_needs_a_selected_stream(self):
        (self.manifests / "sky130-dsp-fft.json").write_text('{"evidence": {}}')
        (self.out / f"{TOP}.gds.gz").write_bytes(gzip.compress(b"stream\n"))
        self.commit("no item 2")
        result = self.invoke("verify.sh", "--submit-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no layout is selected", result.stderr)
        self.assertFalse(self.calls.exists())

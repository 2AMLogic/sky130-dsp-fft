"""Exercise submission and cross-session collection with a local batch stub."""

import gzip
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from postroute import ROOT, TOP

# `klt artifact put` as the stub `klt` answers it when no real one is named:
# one object under $STUB_STORE_DIR/objects/<key> and a one-entry manifest.
STUB_PUT = r"""
import argparse, hashlib, json, os, shutil, sys
from pathlib import Path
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


class RouteFixture(unittest.TestCase):
    """A copy of the flow scripts in a scratch tree, with a stub `klt` first on PATH."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.layout = self.root / "layout"
        self.out = self.layout / "out"
        self.out.mkdir(parents=True)
        for name in ("run.sh", "verify.sh", "revision.py", "pnr_request.json"):
            shutil.copy2(ROOT / "layout" / name, self.layout / name)
        # Item 2 of the block manifest selects the stream verify.sh compares with.
        self.manifests = self.root / "manifests"
        self.manifests.mkdir()
        self.select({"file": "manifests/item2-attestation.json"}, f"layout/out/{TOP}.gds.gz")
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
    digest=${STUB_GEOMETRY:-$(gzip -dc "$5" | sha256sum | cut -d' ' -f1)}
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
route() {
    cp netlist.v "$run/fft256_stream.v"
    if [ -n "${STUB_STREAM:-}" ]; then
        cp "$STUB_STREAM" "$run/fft256_stream.gds"
    else
        echo stream > "$run/fft256_stream.gds"
    fi
    printf '{"status":"%s","stage_reached":"route","engine":"openroad","engine_version":"stub-engine","provenance":{"klt_version":"0.0.0+runner","pdk":{"name":"sky130A","version":"stub-pdk"},"deck":{"name":"stub-lib","content_hash":"sha256:lib"},"input":{"content_hash":"sha256:%s%s","role":"netlist"}},"environment":{"remote":{"job_id":"test-job"}}}\\n' \\
        "${STUB_STATUS:-ok}" "$(sha256sum < netlist.v | cut -d' ' -f1)" "${STUB_INPUT_SUFFIX:-}"
}
case " $* " in
    *" --submit-only "*)
        echo '{"job_id":"test-job"}' | tee "$run/par-submit.json" ;;
    *" --attach "*) route ;;
    *" place-and-route "*) route ;;
    *) exit 2 ;;
esac
""")
        klt.chmod(0o755)
        self.stub_put = self.root / "stub_put.py"
        self.stub_put.write_text(STUB_PUT)

    def select(self, cite, stream, content_hash=None):
        """Point item 2 of the fixture's block manifest at STREAM."""
        bound = {"path": {"path": stream, "scope": "repo"}}
        if content_hash:
            cite, bound = dict(cite, content_hash=content_hash), dict(bound, content_hash=content_hash)
        (self.root / cite["file"]).write_text(json.dumps({"provenance": {"input": bound}}))
        (self.manifests / "sky130-dsp-fft.json").write_text(json.dumps({"evidence": {"2": cite}}))

    def invoke(self, script, *args, **overrides):
        # No inherited setting may route a test to the fleet's artifact store.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("FFT256_", "KLT_ARTIFACT_", "STUB_", "REAL_KLT"))}
        env.update(PATH=f"{self.root}{os.pathsep}{env['PATH']}", TMPDIR=str(self.root),
                   CALLS=str(self.calls), STUB_PUT=str(self.stub_put),
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env.update(self.store_env)
        env.update(overrides)
        return subprocess.run([self.layout / script, *args], cwd=self.root, env=env,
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
        shutil.copyfile(self.layout / "pnr_request.json", stage / "pnr_request.json")
        staged = stage / "netlist.v"
        shutil.copyfile(self.trial, staged)
        result = self.invoke("run.sh", "--attach", stage)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.calls.exists())
        self.assertFalse(list(self.out.iterdir()))
        shutil.copyfile(self.committed, staged)
        result = self.invoke("run.sh", "--attach", stage)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.out / f"{TOP}.asbuilt.v").read_bytes(), self.committed.read_bytes())

    def test_verify_reproduces_committed_input_despite_inherited_trial_settings(self):
        (self.out / f"{TOP}.gds.gz").write_bytes(gzip.compress(b"stream\n"))
        stage = self.submit("verify.sh", FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "wrong")
        self.assertEqual((stage / "netlist.v").read_bytes(), self.committed.read_bytes())
        result = self.invoke("verify.sh", "--attach", stage)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("reproduced:", result.stdout)

    def test_verify_rejects_trial_stage_before_attaching(self):
        (self.out / f"{TOP}.gds.gz").touch()
        stage = self.submit(FFT256_PNR_NETLIST=self.trial, FFT256_PNR_OUT=self.root / "trial-out")
        result = self.invoke("verify.sh", "--attach", stage)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("--attach", self.calls.read_text())

    def test_tracked_stream_is_compared_by_geometry_not_by_bytes(self):
        (self.out / f"{TOP}.gds.gz").write_bytes(gzip.compress(b"stream written at 12:00\n"))
        rerun = self.stream(b"stream written at 12:01\n")
        for mode in ("direct", "attach"):
            with self.subTest(mode=mode):
                same = self.verify(mode, STUB_STREAM=rerun, STUB_GEOMETRY="sha256:same")
                self.assertEqual(same.returncode, 0, same.stderr)
                self.assertIn("reproduced: the regenerated stream has the committed stream's geometry", same.stdout)
                # The stub digests the bytes unless told otherwise: the geometry has drifted.
                drifted = self.verify(mode, STUB_STREAM=rerun)
                self.assertEqual(drifted.returncode, 1, drifted.stderr)
                self.assertIn("does not reproduce the committed geometry", drifted.stderr)

    def test_verify_needs_a_selected_stream(self):
        (self.manifests / "sky130-dsp-fft.json").write_text('{"evidence": {}}')
        (self.out / f"{TOP}.gds.gz").write_bytes(gzip.compress(b"stream\n"))
        result = self.invoke("verify.sh", "--submit-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no layout is selected", result.stderr)
        self.assertFalse(self.calls.exists())

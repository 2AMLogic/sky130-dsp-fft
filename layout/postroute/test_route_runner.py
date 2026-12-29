"""Exercise submission and cross-session collection with a local batch stub."""

import gzip
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from postroute import ROOT, TOP


class RouteRunner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.layout = self.root / "layout"
        self.out = self.layout / "out"
        self.out.mkdir(parents=True)
        for name in ("run.sh", "verify.sh", "pnr_request.json"):
            shutil.copy2(ROOT / "layout" / name, self.layout / name)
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
    digest=$(gzip -dc "$5" | sha256sum | cut -d' ' -f1)
    printf '{"geometry_digest":"%s"}\\n' "$digest"
    exit 0
fi
test -s pnr_request.json
run=.klt/place-and-route
mkdir -p "$run"
case " $* " in
    *" --submit-only "*)
        echo '{"job_id":"test-job"}' | tee "$run/par-submit.json" ;;
    *" --attach "*)
        cp netlist.v "$run/fft256_stream.v"
        echo stream > "$run/fft256_stream.gds"
        echo '{"status":"ok"}' ;;
    *) exit 2 ;;
esac
""")
        klt.chmod(0o755)

    def invoke(self, script, *args, **overrides):
        env = {k: v for k, v in os.environ.items() if not k.startswith("FFT256_")}
        env.update(PATH=f"{self.root}{os.pathsep}{env['PATH']}", TMPDIR=str(self.root),
                   CALLS=str(self.calls), **overrides)
        return subprocess.run([self.layout / script, *args], cwd=self.root, env=env,
                              text=True, capture_output=True, timeout=10)

    def submit(self, script="run.sh", **overrides):
        result = self.invoke(script, "--submit-only", **overrides)
        self.assertEqual(result.returncode, 0, result.stderr)
        return Path(next(line.removeprefix("stage: ") for line in result.stdout.splitlines()
                         if line.startswith("stage: ")))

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

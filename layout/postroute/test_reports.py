"""postroute.py and trial.py end to end on a three-net design, with stand-ins
for `openroad` and `klt`: the exact record each writes, and the refusals that
must leave the previous record in place."""

import gzip
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import postroute
import trial
from postroute import CORNERS, TOP, sha256

PREVIOUS = '{"previous": true}\n'
PIN = {"variant": "sky130A", "revision": "fixture"}
REMOTE = {"job_id": "klt-par-fixture", "runner_klt_version": "0.1", "client_klt_version": "0.2"}
SLACK = {c: {"setup": -1.5 - i, "hold": 0.25 + i, "setup_tns": -30.125 * i, "hold_tns": 0.0}
         for i, c in enumerate(CORNERS)}

SPEF = '*SPEF "IEEE 1481-1998"\n*DATE "run"\n*NAME_MAP\n*1 clk\n*2 n1\n*PORTS\n*1 I\n*D_NET *1 0.5\n*D_NET *2 0.25\n'
# clk and n1 are driven and loaded; n2 drives nothing and is not extracted.
CENSUS = "clk\tSIGNAL\t0\t1\t1\t0\nn1\tSIGNAL\t1\t1\t0\t0\nn2\tSIGNAL\t1\t0\t0\t0\n"
DRIVERS = "u1/X\tloaded\nu2/X\tnet_without_load\nu3/X\tunconnected\n"
UNANNOTATED = "Found 2 unannotated drivers.\n u2/X\n u3/X\nFound 0 partially unannotated drivers.\n"
COVERAGE = {
    "linked_design_nets": 3,
    "excluded": {"supply": 0, "no_pins": 0, "driver_without_load": 1, "load_without_driver": 0},
    "eligible": 2,
    "annotated": 2,
    "unannotated": 0,
    "unannotated_by_category": {"absent_from_spef": {"count": 0, "examples": []},
                                "zero_capacitance_in_spef": {"count": 0, "examples": []}},
    "spef_d_nets": 2,
    "spef_d_nets_not_in_linked_design": 0,
    "opensta_unannotated_drivers": 2,
    "opensta_partially_unannotated_drivers": 0,
    "opensta_unannotated_drivers_by_category": {"unconnected": 1, "net_without_load": 1, "loaded": 0,
                                                "not_an_instance_output": 0},
}
PATHS = {"worst": [{"slack_ns": -1.5, "startpoint": "u1/Q", "endpoint": "u2/D"}],
         "enable": [{"slack_ns": 0.5, "startpoint": "u1/Q", "endpoint": "u3/DE", "endpoints_in_class": 7}]}

# Each session leaves what the test prepared for it under FAKE/<script name>:
# the file its script writes, the census tables and the log.
FAKE_OPENROAD = """#!{python}
import pathlib, re, shutil, sys
if sys.argv[1:] == ["-version"]:
    print("fixture-openroad 0000000")
    sys.exit()
script = pathlib.Path(sys.argv[-1])
session = pathlib.Path({fake!r}) / script.stem
written = re.search(r"^write_(?:spef|sdf) .*\\{{(.*)\\}}$", script.read_text(), re.M).group(1)
shutil.copy(session / "written", written)
for table in session.glob("*.tsv"):
    shutil.copy(table, table.name)
sys.stdout.write((session / "log").read_text())
"""
FAKE_KLT = """#!{python}
import gzip, hashlib, json, pathlib, sys
if sys.argv[1:] == ["--version"]:
    print("klt 0.3")
    sys.exit()
if sys.argv[1:3] == ["artifact", "get"]:
    stored = pathlib.Path({fake!r}) / "stored"
    if not stored.is_file():
        sys.exit("broker_refused")
    pathlib.Path(sys.argv[5]).write_bytes(stored.read_bytes())
    print(json.dumps({{"status": "verified"}}))
    sys.exit()
data = pathlib.Path(sys.argv[-1]).read_bytes()
if sys.argv[-1].endswith(".gz"):
    data = gzip.decompress(data)
print(json.dumps({{"geometry_digest": hashlib.sha256(data).hexdigest()}}))
"""


class Reports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.root, self.work, self.fake = self.tmp / "root", self.tmp / "work", self.tmp / "fake"
        out = self.root / "layout/out"
        self.asbuilt, self.gds, baseline = out / f"{TOP}.asbuilt.v", out / f"{TOP}.gds.gz", out / "pnr_response.json"
        self.run_dir = self.tmp / "stage/.klt/place-and-route"
        self.response = {
            "status": "ok", "stage_reached": "route", "engine_version": "route-openroad",
            "provenance": {"input": {"content_hash": None}}, "environment": {"remote": REMOTE},
            "corners": [{"name": c, "setup_slack_ns": -1.0 - i, "hold_slack_ns": 0.5 + i}
                        for i, c in enumerate(CORNERS)],
        }
        self.write(self.root / "verification/toolchain.json", json.dumps({"pdk": PIN}))
        self.write(self.root / "layout/pnr_request.json", json.dumps({"netlist": "mapped.v", "seed": 1}))
        self.write(self.asbuilt, "module fft256_stream; endmodule\n")
        self.gds.write_bytes(gzip.compress(b"stream\n", mtime=0))
        # Item 2 of the block manifest selects the route.
        self.write(baseline, json.dumps({**self.response, "provenance": {"input": {
            "content_hash": f"sha256:{'0' * 64}"}}}))
        pin = f"sha256:{sha256(self.gds)}"
        bound = {"path": f"layout/out/{TOP}.gds.gz", "content_hash": pin}
        self.write(self.root / "manifests/item2.json", json.dumps({"provenance": {"input": bound}}))
        self.write(self.root / "manifests/sky130-dsp-fft.json", json.dumps(
            {"evidence": {"2": {"file": "manifests/item2.json", "content_hash": pin}}}))
        self.git("init", "-q")
        self.git("add", "layout/out", "manifests")
        self.git("commit", "-qm", "route")
        self.committed_evidence = self.write(self.root / "layout/postroute/evidence.json", PREVIOUS)
        self.trial_evidence = self.write(self.tmp / "trial/evidence.json", PREVIOUS)

        # The rerun of the committed route, which a trial reads as its own route.
        self.write(self.run_dir / f"{TOP}.v", self.asbuilt.read_text())
        self.write(self.run_dir / f"{TOP}.gds", "stream\n")
        self.routed_def = self.write(self.run_dir / f"{TOP}.def", "routed\n")
        self.write(self.run_dir / "par-submit.json", json.dumps({"job_id": REMOTE["job_id"]}))
        self.mapped = self.write(self.tmp / "stage/netlist.v", "module fft256_stream; wire mapped; endmodule\n")
        self.response["provenance"]["input"]["content_hash"] = f"sha256:{sha256(self.mapped)}"
        self.write(self.tmp / "stage/pnr_request.json", json.dumps({"netlist": "netlist.v", "seed": 1}))
        self.write(self.tmp / "stage/response.json", json.dumps(self.response))

        base = self.tmp / "pdk/ciel/sky130/versions" / PIN["revision"] / PIN["variant"]
        hd = base / "libs.ref/sky130_fd_sc_hd"
        self.extraction_inputs = [hd / "techlef/sky130_fd_sc_hd__nom.tlef", hd / "lef/sky130_fd_sc_hd.lef",
                                  base / "libs.tech/librelane/rules.openrcx.sky130A.nom.calibre"]
        self.libs = {c: hd / f"lib/sky130_fd_sc_hd__{c}.lib" for c in CORNERS}
        for path in (*self.extraction_inputs, *self.libs.values()):
            self.write(path, f"{path.name}\n")

        self.session("extract", written=SPEF, log="===DONE===\n")
        for corner, slack in SLACK.items():
            marks = "".join(f"KLT342 {key} {value}\n" for key, value in slack.items())
            found = "".join(f"KLT349\t{label}\t{p['slack_ns']}\t{p['startpoint']}\t{p['endpoint']}\n"
                            for label, (p,) in PATHS.items()) + "KLT349CLASS enable 7\n"
            self.session(f"sta_{corner}", written=f'(DELAYFILE\n (DATE "run")\n (DESIGN "{corner}")\n)\n',
                         log=UNANNOTATED + marks + found + "===DONE===\n",
                         **{"census.tsv": CENSUS, "drivers.tsv": DRIVERS})
        for name, text in (("openroad", FAKE_OPENROAD), ("klt", FAKE_KLT)):
            tool = self.write(self.tmp / "bin" / name, text.format(python=sys.executable, fake=str(self.fake)))
            tool.chmod(0o755)
        env = patch.dict(os.environ, PATH=f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}",
                         PDK_ROOT=str(self.tmp / "pdk"))
        env.start()
        self.addCleanup(env.stop)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args], check=True)

    def select_stored(self):
        """A later revision whose stream the store holds, with the rerun of it in
        the stage. The historical route stays in layout/out."""
        run = self.root / "layout/revisions/r1"
        name = f"layout/revisions/r1/{TOP}.gds"
        stream = self.write(self.run_dir / f"{TOP}.gds", "the revision's stream\n")
        self.write(self.fake / "stored", stream.read_text())
        digest = sha256(stream)
        entry = {"name": name, "sha256": digest, "size": stream.stat().st_size,
                 "uri": f"artifact:evidence/fixture/{digest[:2]}/{digest}"}
        asbuilt = self.write(run / f"{TOP}.asbuilt.v", "module fft256_stream; wire revised; endmodule\n")
        self.write(self.run_dir / f"{TOP}.v", asbuilt.read_text())
        self.write(run / "pnr_response.json", json.dumps(self.response))
        self.write(run / "artifacts.manifest.json", json.dumps({"entries": [entry]}))
        self.write(run / "summary.json", json.dumps({"stream": entry, "design": {
            "netlist": {"sha256": sha256(self.mapped)}}}))
        pin = f"sha256:{digest}"
        self.write(self.root / "manifests/item2.json", json.dumps({"provenance": {"input": {
            "path": {"path": name, "scope": "repo"}, "content_hash": pin}}}))
        self.write(self.root / "manifests/sky130-dsp-fft.json", json.dumps({"evidence": {"2": {
            "file": "manifests/item2.json", "content_hash": pin,
            "artifact_manifest": "layout/revisions/r1/artifacts.manifest.json"}}}))
        self.git("add", "layout/revisions", "manifests")
        self.git("commit", "-qm", "select the revision")
        return run, digest

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def session(self, name, **files):
        for file, text in files.items():
            self.write(self.fake / name / file, text)

    def edit(self, name, file, old, new):
        path = self.fake / name / file
        self.assertIn(old, path.read_text())
        path.write_text(path.read_text().replace(old, new))

    def run_committed(self):
        argv = ["postroute.py", str(self.tmp / "stage"), str(self.work)]
        with (patch.object(postroute, "ROOT", self.root),
              patch.object(sys, "argv", argv), redirect_stdout(io.StringIO())):
            postroute.main()

    def run_trial(self, netlist_sha=None):
        argv = ["trial.py", str(self.tmp / "stage"), str(self.work),
                "--netlist-sha256", netlist_sha or sha256(self.mapped), "--evidence", str(self.trial_evidence)]
        with (patch.object(postroute, "ROOT", self.root), patch.object(trial, "ROOT", self.root),
              patch.object(sys, "argv", argv), redirect_stdout(io.StringIO())):
            trial.main()

    def assert_refused(self, command, message, **kwargs):
        with self.assertRaisesRegex(SystemExit, message):
            command(**kwargs)
        for evidence in (self.committed_evidence, self.trial_evidence):
            self.assertEqual(evidence.read_text(), PREVIOUS)

    def assert_both_refuse(self, message):
        for command in (self.run_committed, self.run_trial):
            with self.subTest(command=command.__name__):
                self.assert_refused(command, message)

    def assert_record(self, evidence, record):
        """Byte for byte, so that key order and layout are part of the format."""
        self.assertEqual(evidence.read_text(), json.dumps(record, indent=2) + "\n")

    def shared(self):
        """The fields both records take from the one timing run."""
        spef = self.work / f"{TOP}.nom.spef"
        self.assertEqual(spef.read_text(), SPEF.replace('"run"', f'"{postroute.FIXED_DATE}"'))
        corners = {}
        for i, (corner, slack) in enumerate(SLACK.items()):
            sdf = self.work / f"{TOP}.{corner}.sdf"
            self.assertIn(f'(DATE "{postroute.FIXED_DATE}")', sdf.read_text())
            corners[corner] = {
                "liberty_file": self.libs[corner].name,
                "liberty_sha256": sha256(self.libs[corner]),
                "rc_basis": "OpenRCX extraction of the routed DEF, nom rules",
                "worst_setup_slack_ns": slack["setup"],
                "worst_hold_slack_ns": slack["hold"],
                "total_negative_setup_slack_ns": round(slack["setup_tns"], 2),
                "total_negative_hold_slack_ns": slack["hold_tns"],
                "estimate_worst_setup_slack_ns": -1.0 - i,
                "estimate_worst_hold_slack_ns": 0.5 + i,
                "sdf_file": sdf.name,
                "sdf_bytes": sdf.stat().st_size,
                "sdf_sha256": sha256(sdf),
            }
        return {
            "tools": {"openroad": "fixture-openroad", "klt": "0.3"},
            "pdk": PIN,
            "rc": {"interconnect_corner": "nom, used at all three Liberty corners",
                   "inputs": {p.name: sha256(p) for p in self.extraction_inputs}},
            "spef": {"spef_bytes": spef.stat().st_size, "spef_sha256": sha256(spef)},
            "constraints": {"clock_port": "clk", "clock_period_ns": 20.0, "propagated": True, "io_delays": None},
            "corners": corners,
        }

    def test_committed_route_record(self):
        self.run_committed()
        shared = self.shared()
        stream = sha256(self.run_dir / f"{TOP}.gds")
        self.assert_record(self.committed_evidence, {
            "issue": 342,
            "identity": {
                "committed": {"gds_gz_sha256": sha256(self.gds), "gds_geometry_digest": stream,
                              "asbuilt_netlist_sha256": sha256(self.asbuilt)},
                "rerun": {"gds_geometry_digest": stream, "asbuilt_netlist_sha256": sha256(self.asbuilt),
                          "routed_def_sha256": sha256(self.routed_def), "batch_job_id": REMOTE["job_id"],
                          "openroad_version": "route-openroad"},
            },
            "tools": shared["tools"],
            "pdk": PIN,
            "extraction": {"engine": "OpenROAD extract_parasitics (OpenRCX)", **shared["rc"],
                           "routed_def_sha256": sha256(self.routed_def), **shared["spef"]},
            "constraints": shared["constraints"],
            "netlist": {"file": f"layout/out/{TOP}.asbuilt.v", "sha256": sha256(self.asbuilt)},
            "coverage": COVERAGE,
            "corners": shared["corners"],
        })
        self.assertEqual(self.trial_evidence.read_text(), PREVIOUS)

    def test_stored_revision_is_the_reference_once_it_is_selected(self):
        run, digest = self.select_stored()
        self.run_committed()
        record = json.loads((run / "postroute-evidence.json").read_text())
        self.assertEqual(record["identity"]["committed"],
                         {"gds_sha256": digest, "gds_geometry_digest": digest,
                          "asbuilt_netlist_sha256": sha256(run / f"{TOP}.asbuilt.v")})
        self.assertEqual(record["netlist"]["file"], f"layout/revisions/r1/{TOP}.asbuilt.v")
        self.assertEqual(record["coverage"], COVERAGE)
        self.assertIn(f"read_verilog {{{run / f'{TOP}.asbuilt.v'}}}",
                      (self.work / f"sta_{CORNERS[0]}.tcl").read_text())
        self.assertEqual(sha256(run / f"{TOP}.gds"), digest)
        # The record of the historical route is not this one's to replace.
        self.assertEqual(self.committed_evidence.read_text(), PREVIOUS)

    def test_selection_that_changes_during_the_run_is_not_recorded(self):
        run, _ = self.select_stored()
        time_route = postroute.time_route

        def move_on(*args):
            timed = time_route(*args)
            self.git("checkout", "-q", "HEAD~1", "--", "manifests")
            self.git("commit", "-qm", "back to the historical route")
            return timed

        stderr = io.StringIO()
        with (patch.object(postroute, "time_route", move_on), redirect_stderr(stderr),
              self.assertRaises(SystemExit) as stop):
            self.run_committed()
        self.assertIn("no longer selects", stderr.getvalue() + str(stop.exception))
        self.assertFalse((run / "postroute-evidence.json").exists())
        self.assertEqual(self.committed_evidence.read_text(), PREVIOUS)

    def test_stored_revision_is_refused_without_its_verified_bytes_or_references(self):
        run, _ = self.select_stored()

        def refused(message):
            stderr = io.StringIO()
            with redirect_stderr(stderr), self.assertRaises(SystemExit) as stop:
                self.run_committed()
            self.assertIn(message, stderr.getvalue() + str(stop.exception))
            self.assertFalse((run / "postroute-evidence.json").exists())
            self.assertFalse(self.work.exists() and list(self.work.iterdir()))

        stored = self.fake / "stored"
        good = stored.read_text()
        # A rerun of the historical route matches what layout/out holds.
        rerun = {name: (self.run_dir / f"{TOP}.{name}").read_text() for name in ("gds", "v")}
        self.write(self.run_dir / f"{TOP}.gds", "stream\n")
        refused("rerun gds_geometry_digest")
        self.write(self.run_dir / f"{TOP}.gds", rerun["gds"])
        self.write(self.run_dir / f"{TOP}.v", self.asbuilt.read_text())
        refused("rerun asbuilt_netlist_sha256")
        self.write(self.run_dir / f"{TOP}.v", rerun["v"])
        stored.write_text("corrupt\n")
        refused("did not deliver the bytes")
        stored.unlink()
        refused("klt artifact get exited")
        stored.write_text(good)
        asbuilt = run / f"{TOP}.asbuilt.v"
        held = asbuilt.read_text()
        asbuilt.write_text(held + "// edited\n")
        refused("differs from the committed file")
        asbuilt.write_text(held)
        self.git("rm", "-q", "--cached", "--", f"layout/revisions/r1/{TOP}.asbuilt.v")
        self.git("commit", "-qm", "as-built netlist not in Git")
        refused("is not committed in Git")

    def test_trial_record(self):
        self.run_trial()
        shared = self.shared()
        self.assert_record(self.trial_evidence, {
            "issue": 349,
            "trial": True,
            "identity": {"input_netlist_sha256": sha256(self.mapped),
                         "asbuilt_netlist_sha256": sha256(self.run_dir / f"{TOP}.v"),
                         "routed_def_sha256": sha256(self.routed_def), "batch_job_id": REMOTE["job_id"]},
            "tools": {"route": {"openroad": "route-openroad", "runner_klt": "0.1", "client_klt": "0.2"},
                      "extraction_and_sta": shared["tools"]},
            "pdk": PIN,
            "extraction": {**shared["rc"], **shared["spef"]},
            "constraints": shared["constraints"],
            "coverage": COVERAGE,
            "corners": shared["corners"],
            "paths": dict.fromkeys(CORNERS, PATHS),
        })
        self.assertEqual(self.committed_evidence.read_text(), PREVIOUS)

    def test_the_run_reads_what_the_record_describes(self):
        self.run_committed()
        extract = (self.work / "extract.tcl").read_text()
        for path in (*self.extraction_inputs, self.routed_def):
            self.assertIn(f"{{{path}}}", extract)
        for corner in CORNERS:
            sta = (self.work / f"sta_{corner}.tcl").read_text()
            for line in (f"read_liberty {{{self.libs[corner]}}}", f"read_verilog {{{self.asbuilt}}}",
                         "create_clock -name clk -period 20.0 [get_ports clk]", "set_propagated_clock [all_clocks]",
                         f"read_spef {{{self.work / f'{TOP}.nom.spef'}}}"):
                self.assertIn(line + "\n", sta)
            self.assertNotRegex(sta, "set_(in|out)put_delay")

    def test_identity_mismatch_is_refused(self):
        (self.run_dir / f"{TOP}.v").write_text("module other; endmodule\n")
        self.assert_refused(self.run_committed, "rerun asbuilt_netlist_sha256 .* differs from the committed")
        self.assert_refused(self.run_trial, "does not have the given SHA-256", netlist_sha="0" * 64)
        self.assertEqual(list(self.work.iterdir()), [])  # nothing was extracted or timed

    def test_zero_capacitance_on_an_eligible_net_is_refused(self):
        self.edit("extract", "written", "*D_NET *2 0.25", "*D_NET *2 0")
        self.assert_both_refuse("annotation coverage is incomplete: 1 of 2 eligible")

    def test_unannotated_loaded_driver_is_refused(self):
        for corner in CORNERS:
            self.edit(f"sta_{corner}", "log", "Found 2 unannotated drivers.\n", "Found 3 unannotated drivers.\n u1/X\n")
        self.assert_both_refuse("annotation coverage is incomplete: 2 of 2 eligible")

    def test_coverage_differing_between_corners_is_refused(self):
        self.edit(f"sta_{CORNERS[-1]}", "census.tsv", "n2\tSIGNAL\t1\t0", "n2\tSIGNAL\t0\t0")
        self.assert_both_refuse("annotation coverage differs between corners")

    def test_session_without_its_end_marker_is_refused(self):
        for name in ("extract", f"sta_{CORNERS[-1]}"):
            with self.subTest(session=name):
                log = self.fake / name / "log"
                complete = log.read_text()
                self.edit(name, "log", "===DONE===\n", "")
                self.assert_both_refuse(rf"openroad {name} failed \(exit 0\)")
                log.write_text(complete)


if __name__ == "__main__":
    unittest.main()

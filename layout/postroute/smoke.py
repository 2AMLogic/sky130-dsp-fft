#!/usr/bin/env python3
"""Run the bounded SDF smoke bench on the committed as-built netlist with one
corner's SDF from postroute.py (issue #342).

    layout/postroute/smoke.py WORK_DIR [--corner C] [--cycles N]

`klt functional-verification` fails a run on any SDF diagnostic. This script
also accepts one kind of failure: Icarus's "Could not find intermodpath" for a
net delay whose source is a bit of an input port or of an internal bus, which
Icarus cannot attach. Those arcs simulate with no delay and are counted in the
record. Any other SDF diagnostic, such as an unmatched instance, in the build
log or the simulation transcript fails the script, and so does a refusal whose
diagnostic count those tolerated lines do not make up. So does a `klt` report
whose status is not a pass.

A refusal replaces that report and with it the simulator's exit status, so the
script records the status itself, through a `vvp` wrapper on `klt`'s PATH, and
requires exactly one run that exited 0.

The record is only written by the process that simulated: it writes the request
and stages the bench and netlist, which must match the extraction record's
netlist hash, so a record cannot describe inputs other than the compiled ones.

The netlist and extraction record are those of the route item 2 of the block
manifest selects; its stream is not read. Writes layout/postroute/smoke.json for
the route in layout/out, and postroute-smoke.json beside the stream for a later
revision. Needs `klt` and Icarus 13 on PATH.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from postroute import CORNERS, ROOT, TOP, output, pdk, require_selected, selected_route, sha256, write_json

HERE = Path(__file__).resolve().parent


# vvp writes this block on one stream while the SDF messages go to another, so
# it can land in the middle of a line. Cutting it out rejoins the line.
VPI_BLOCK = re.compile(r"VPI error: Could not insert intermodpath!\n\tport1 = (\w+), port1_has_index = ([01]).*\n\tport2 = .*\n")
# File names may hold spaces, so each is matched up to its line-number delimiter.
REJECTED = re.compile(r"SDF ERROR: [^:]*/(klt_sdf_\w+)\.sdf:(\d+): Could not find intermodpath!")
EXPECTED = re.compile(r"SDF WARNING: [^:]+:\d+: TIMINGCHECK not supported\.|cycles=.*|ocnt0_delay_after_clk_ns=.*"
                      r"|SDF_SMOKE_PASS|[^:]+:\d+: \$finish called at \d+ \(\w+\)")
# The lines `klt` counts in its "N diagnostic(s)" refusal.
VPI_HEAD = "VPI error: Could not insert intermodpath!"
SDF_LINE = re.compile(r"SDF (?:WARNING|ERROR): .+?:\d+: .+")
BENIGN = ("TIMINGCHECK", "COND not supported.", "CONDELSE not supported.")
OMITTED = "Omitting $sdf_annotate"


def classify_errors(log, out, netlist):
    """Account for every line of the vvp transcript. A rejected net delay is
    tolerated if its source is an input port bit or an internal bus bit;
    anything unrecognised is returned in `other`."""
    safe = None
    inputs = set(re.findall(r"^\s*input \[\d+:\d+\] (\w+);", netlist, re.M))
    blocks = VPI_BLOCK.findall(log)
    from_ports = sum(1 for name, indexed in blocks if indexed == "1" and name in inputs)
    from_pins = sum(1 for _, indexed in blocks if indexed == "0")
    errors, internal, nets, other = 0, 0, set(), []
    for line in VPI_BLOCK.sub("", log).splitlines():
        m = REJECTED.fullmatch(line)
        if not m:
            if line and not EXPECTED.fullmatch(line):
                other.append(line)
            continue
        errors += 1
        if m.group(1) != "klt_sdf_safe":
            continue
        # Line numbers are exact for the first annotated file only.
        if safe is None:
            safe = (out / "klt_sdf_safe.sdf").read_text().split("\n")
        src = re.match(r"\s*\(INTERCONNECT (\S+)\.(\w+) ", safe[int(m.group(2)) - 1])
        inst = src and src.group(1).replace("\\", "")
        cell = src and re.search(rf"\\?{re.escape(inst)}\s+\((.*?)\);", netlist, re.S)
        net = cell and re.search(rf"\.{src.group(2)}\(([^()]*\[\d+\])\s*\)", cell.group(1))
        if net:
            internal += 1
            nets.add(net.group(1).strip())
    if not errors == len(blocks) == from_ports + from_pins or internal != from_pins:
        other.append(f"unaccounted: {errors} errors, {len(blocks)} blocks, "
                     f"{from_ports} from ports, {from_pins} from pins, {internal} on bus bits")
    return {"input_port_bit_source": from_ports, "internal_bus_bit_source": internal,
            "internal_bus_bits": sorted(nets), "other": other}


def diagnostics(log):
    """The lines of one log that `klt` treats as a failed annotation."""
    found = []
    for line in map(str.strip, log.splitlines()):
        if (line == VPI_HEAD or OMITTED in line
                or SDF_LINE.fullmatch(line) and not any(b in line for b in BENIGN)):
            found.append(line)
    return found


def check_refusal(message, build_logs, test_log, rejected):
    """Return the reasons the run cannot be accepted. The build log may hold no
    diagnostic at all, and `klt`'s refusal, if any, must count exactly the
    diagnostics of these logs, whose transcript classify_errors() has vetted."""
    problems = [line for log in build_logs for line in diagnostics(log)] + rejected["other"]
    if message is None:
        return problems
    m = re.search(r"did not fully apply: (\d+) diagnostic\(s\)", message)
    if not m:
        return problems + [f"klt functional-verification: {message[-3000:]}"]
    seen = sum(len(diagnostics(log)) for log in (*build_logs, test_log))
    tolerated = rejected["input_port_bit_source"] + rejected["internal_bus_bit_source"]
    if not tolerated or int(m.group(1)) != seen:
        problems.append(f"klt refused {m.group(1)} diagnostic(s); the logs hold {seen} "
                        f"and {tolerated} rejected net delay(s)")
    return problems


def check_stimulus(transcript, cycles):
    """The one stimulus line of the transcript, which must show every requested
    sample accepted."""
    lines = re.findall(r"^(cycles=(\d+) accepted=(\d+).*)$", transcript, re.M)
    if len(lines) != 1 or cycles <= 0 or not int(lines[0][1]) == int(lines[0][2]) == cycles:
        sys.exit(f"error: the transcript does not show {cycles} of {cycles} samples accepted: "
                 f"{[line[0] for line in lines]}")
    return lines[0][0]


def positive(text):
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def require_netlist(path, expected_sha):
    if sha256(path) != expected_sha:
        sys.exit(f"error: {path} does not match the netlist SHA-256 in evidence.json")


# Stands in for vvp on klt's PATH and keeps the exit status of the bench run.
VVP_WRAPPER = """#!/bin/sh
"$SMOKE_VVP" "$@"
status=$?
case " $* " in *"/sim.vvp "*) echo "$status" >> "$SMOKE_VVP_STATUS" ;; esac
exit "$status"
"""


def simulate(run, asbuilt, sdf, cycles, netlist_sha):
    """Run `klt` on freshly staged inputs. Returns the tool versions, the exit
    status of each `vvp` bench run and the wall time in seconds."""
    run.mkdir(exist_ok=True)
    # Nothing of an earlier run may be taken for this one's.
    shutil.rmtree(run / ".klt/functional-verification", ignore_errors=True)
    status_file = run / "vvp.status"
    status_file.unlink(missing_ok=True)
    vvp = shutil.which("vvp")
    if not vvp:
        sys.exit("error: vvp is not on PATH")
    wrapper = run / "bin/vvp"
    wrapper.parent.mkdir(exist_ok=True)
    wrapper.write_text(VVP_WRAPPER)
    wrapper.chmod(0o755)
    env = dict(os.environ, PATH=f"{wrapper.parent}{os.pathsep}{os.environ['PATH']}",
               SMOKE_VVP=vvp, SMOKE_VVP_STATUS=str(status_file))
    tools = {"klt": output(["klt", "--version"]).split()[-1],
             "icarus": output(["iverilog", "-V"]).split("\n")[0]}
    shutil.copy(HERE / "tb_sdf_smoke.v", run / "tb_sdf_smoke.v")
    staged_netlist = run / asbuilt.name
    shutil.copy(asbuilt, staged_netlist)
    require_netlist(staged_netlist, netlist_sha)
    _, base = pdk()
    vdir = base / "libs.ref/sky130_fd_sc_hd/verilog"
    request = {
        "engine": "icarus",
        "sources": ["tb_sdf_smoke.v", asbuilt.name, str(vdir / "primitives.v"),
                    str(vdir / "sky130_fd_sc_hd.v")],
        "hdl_toplevel": TOP,
        "testbench": {"verilog_top": "tb_sdf_smoke", "dut_instance": "tb_sdf_smoke.dut",
                      "pass_marker": "SDF_SMOKE_PASS", "fail_marker": "SDF_SMOKE_FAIL",
                      "plusargs": [f"+cycles={cycles}"]},
        "options": {"build_args": ["-g2012"], "sdf": {"file": str(sdf), "corner": "typ"}},
    }
    (run / "request.json").write_text(json.dumps(request, indent=2) + "\n")
    start = time.monotonic()
    with open(run / "klt.stdout", "w") as out, open(run / "klt.stderr", "w") as err:
        subprocess.run(["klt", "functional-verification", "request.json", "--format", "json"],
                       cwd=run, stdout=out, stderr=err, env=env)
    elapsed = round(time.monotonic() - start)
    statuses = status_file.read_text().split() if status_file.exists() else []
    return tools, statuses, elapsed


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("work", type=Path)
    ap.add_argument("--corner", choices=CORNERS, default="tt_025C_1v80")
    ap.add_argument("--cycles", type=positive, default=16)
    args = ap.parse_args()
    work = args.work.resolve()
    run = work / "smoke"
    corner, cycles = args.corner, args.cycles
    sdf = work / f"{TOP}.{corner}.sdf"
    route = selected_route(ROOT)
    evidence = json.loads(route.evidence.read_text())
    sdf_sha = evidence["corners"][corner]["sdf_sha256"]
    netlist_sha = evidence["netlist"]["sha256"]
    if sha256(sdf) != sdf_sha:
        sys.exit(f"error: {sdf.name} does not match the SDF hash in evidence.json")
    require_netlist(route.asbuilt, netlist_sha)
    bench_sha = sha256(HERE / "tb_sdf_smoke.v")
    tools, statuses, elapsed = simulate(run, route.asbuilt, sdf, cycles, netlist_sha)
    out = run / ".klt/functional-verification"
    # What was compiled and annotated must still be the hashed inputs.
    staged_netlist = run / route.asbuilt.name
    require_netlist(staged_netlist, netlist_sha)
    for ran, want in ((out / "klt_sdf_snapshot.sdf", sdf_sha),
                      (run / "tb_sdf_smoke.v", bench_sha)):
        if sha256(ran) != want:
            sys.exit(f"error: {ran.name} in {run} is not the expected input")
    build_logs = [(out / "build_icarus.log").read_text(errors="replace")]
    logs = "".join(p.read_text(errors="replace") for p in sorted(out.glob("test*.log")))
    whole = VPI_BLOCK.sub("", logs)  # the lines the two streams split, rejoined
    # A pass is reported on stdout, a failure's error document on stderr.
    report = json.loads((run / "klt.stdout").read_text() or (run / "klt.stderr").read_text())
    error = report.get("error")
    # Only a refusal, vetted below, may stand in for a passing report.
    if not error and report["status"] != "pass":
        sys.exit(f"error: smoke failed: klt reports status {report['status']!r}: "
                 f"{json.dumps(report.get('tests'))[-3000:]}")
    if statuses != ["0"]:
        sys.exit(f"error: smoke failed: expected one vvp run that exited 0, got exit statuses {statuses}")
    annotation = error.get("sdf", {}) if error else report["environment"]["sdf"]
    rejected = classify_errors(logs, out, staged_netlist.read_text())
    problems = check_refusal(error.get("message", "") if error else None, build_logs, logs, rejected)
    if problems:
        sys.exit("error: smoke failed:\n" + "\n".join(problems[:5]))
    stimulus = check_stimulus(whole, cycles)
    delay = re.search(r"^ocnt0_delay_after_clk_ns=([0-9.]+)", whole, re.M)
    text = sdf.read_text()
    record = {
        "issue": 342,
        "command": f"layout/postroute/smoke.py WORK_DIR --corner {corner} --cycles {cycles}",
        "corner": corner,
        "sdf_sha256": sdf_sha,
        "netlist_sha256": netlist_sha,
        "bench_sha256": bench_sha,
        "klt_verdict": "failed: SDF back-annotation did not fully apply" if error else report["status"],
        "stimulus": stimulus,
        "pass_marker_seen": bool(re.search(r"^SDF_SMOKE_PASS", whole, re.M)),
        "clk_to_ocnt0_ns": float(delay.group(1)) if delay else None,
        "sdf_cell_entries": text.count("(CELLTYPE "),
        "sdf_interconnect_entries": text.count("(INTERCONNECT "),
        "unmatched_or_other_sdf_errors": len(rejected["other"]),
        "rejected_interconnect_arcs": {k: v for k, v in rejected.items() if k != "other"},
        "sdf_timingcheck_warning_lines": len(re.findall(r"TIMINGCHECK not supported", whole)),
        "klt_dropped": {k: v["count"] for k, v in (annotation.get("dropped") or {}).items()},
        "klt": tools["klt"],
        "icarus": tools["icarus"],
        "wall_seconds": elapsed,
    }
    if not record["pass_marker_seen"] or not record["clk_to_ocnt0_ns"]:
        sys.exit(f"error: smoke failed: {json.dumps(record)}")
    require_selected(ROOT, route)
    write_json(route.smoke, record)
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()

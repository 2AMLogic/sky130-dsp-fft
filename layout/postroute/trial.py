#!/usr/bin/env python3
"""Extract and time a TRIAL route of another netlist on the same basis as
postroute.py, and list its worst paths (issue #349). See layout/trial/README.md.

    layout/postroute/trial.py STAGE_DIR WORK_DIR --netlist-sha256 SHA --evidence FILE

STAGE_DIR is the directory a `FFT256_PNR_NETLIST=... layout/run.sh` trial staged
and `--attach` collected. Its input netlist and completed batch response must
both match SHA. Its request must match layout/pnr_request.json apart from the
netlist name. Nothing under layout/out or layout/revisions is written, nor is
layout/postroute/evidence.json; postroute.py's identity checks against the
committed route are unchanged.
"""

import argparse
import json
import re
from pathlib import Path

import postroute
from postroute import ROOT, TOP, die, sha256

# The five worst max paths with distinct endpoints, then the worst path of each
# endpoint class of timing/probe-paths.sh.
PATHS = r"""
proc klt349 {label pe} {
    puts "KLT349\t$label\t[format %.4f [expr {[$pe slack] * 1e9}]]\t[get_full_name [get_property $pe startpoint]]\t[get_full_name [get_property $pe endpoint]]"
}
set worst [find_timing_paths -path_delay max -group_path_count 5 -endpoint_path_count 1 -sort_by_slack]
foreach pe [lrange $worst 0 4] { klt349 worst $pe }
set data {}
set enable {}
foreach pin [all_registers -data_pins] {
    if {[regexp {/DE$} [get_full_name $pin]]} { lappend enable $pin } else { lappend data $pin }
}
proc under {pins pattern} {
    set out {}
    foreach pin $pins {
        if {[string match $pattern [get_full_name $pin]]} { lappend out $pin }
    }
    return $out
}
foreach {label endpoints} [list \
        enable $enable \
        reorder_data [under $data *u_ro*] \
        datapath [concat [under $data *u_m\[135\]*] [under $data *u_s\[0-7\]*]]] {
    if {![llength $endpoints]} { continue }
    klt349 $label [lindex [find_timing_paths -path_delay max -to $endpoints -group_path_count 1] 0]
    puts "KLT349CLASS $label [llength $endpoints]"
}
report_checks -path_delay max -group_path_count 5 -endpoint_path_count 1 -sort_by_slack -fields {cap fanout slew} -format full_clock_expanded -digits 3
"""


def paths(log):
    found = {}
    for m in re.finditer(r"^KLT349\t(\w+)\t(\S+)\t(\S+)\t(\S+)$", log, re.M):
        label, slack, start, end = m.groups()
        found.setdefault(label, []).append(
            {"slack_ns": float(slack), "startpoint": start, "endpoint": end})
    for m in re.finditer(r"^KLT349CLASS (\w+) (\d+)$", log, re.M):
        found[m.group(1)][0]["endpoints_in_class"] = int(m.group(2))
    return found


def check_stage(stage, netlist_sha):
    """Return the trial's response after showing what was routed and how."""
    if sha256(stage / "netlist.v") != netlist_sha:
        die("the staged netlist does not have the given SHA-256")
    request = json.loads((stage / "pnr_request.json").read_text())
    committed = json.loads((ROOT / "layout/pnr_request.json").read_text())
    if request != dict(committed, netlist="netlist.v"):
        die("the staged request differs from layout/pnr_request.json beyond the netlist name")
    response = json.loads((stage / "response.json").read_text())
    if response.get("status") != "ok" or response.get("stage_reached") != "route":
        die(f"the trial did not finish: status {response.get('status')}, stage {response.get('stage_reached')}")
    try:
        batch_hash = response["provenance"]["input"]["content_hash"]
    except (KeyError, TypeError):
        die("the batch response is missing provenance.input.content_hash")
    if batch_hash != f"sha256:{netlist_sha}":
        die(f"batch provenance.input.content_hash {batch_hash!r} differs from the staged netlist sha256:{netlist_sha}")
    return response


def refuse_kept(*paths):
    """Refuse to write at PATHS when one is a committed run, revision or evidence file."""
    # publish() replaces a directory entry atomically. Protect both its parent
    # and the target of an existing evidence symlink.
    resolved = [p for path in paths for p in (path.parent.resolve() / path.name, path.resolve())]
    kept = [(ROOT / "layout" / name).resolve() for name in ("out", "revisions")]
    if any(path.is_relative_to(out) for out in kept for path in resolved):
        die("trial work and evidence must be outside layout/out and layout/revisions")
    if (ROOT / "layout/postroute/evidence.json").resolve() in resolved:
        die("a trial does not write the committed route's evidence")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("stage", type=Path)
    ap.add_argument("work", type=Path)
    ap.add_argument("--netlist-sha256", required=True)
    ap.add_argument("--evidence", type=Path, required=True)
    args = ap.parse_args()
    work = args.work.resolve()
    # Keep the directory checked here: a symlink such as "latest" can be
    # redirected while the route is timed. The last component stays as given,
    # since publish() replaces a symlink there and does not follow it.
    evidence = args.evidence.parent.resolve() / args.evidence.name
    refuse_kept(work, evidence)
    stage = args.stage.resolve()
    response = check_stage(stage, args.netlist_sha256)
    work.mkdir(parents=True, exist_ok=True)
    run = stage / ".klt/place-and-route"
    routed_def, asbuilt = run / f"{TOP}.def", run / f"{TOP}.v"
    estimates = {c["name"]: c for c in response["corners"]}
    timed = postroute.time_route(work, routed_def, asbuilt, estimates, extra_tcl=(PATHS,))
    remote = response["environment"]["remote"]
    record = {
        "issue": 349,
        "trial": True,
        "identity": {
            "input_netlist_sha256": args.netlist_sha256,
            "asbuilt_netlist_sha256": sha256(asbuilt),
            "routed_def_sha256": sha256(routed_def),
            "batch_job_id": remote["job_id"],
        },
        "tools": {
            "route": {
                "openroad": response["engine_version"],
                "runner_klt": remote["runner_klt_version"],
                "client_klt": remote["client_klt_version"],
            },
            "extraction_and_sta": {
                "openroad": postroute.output(["openroad", "-version"]).split()[0],
                "klt": postroute.output(["klt", "--version"]).split()[-1],
            },
        },
        "pdk": {"variant": timed["pin"]["variant"], "revision": timed["pin"]["revision"]},
        "extraction": {
            "interconnect_corner": "nom, used at all three Liberty corners",
            "inputs": {p.name: sha256(p) for p in [*timed["lefs"], timed["rules"]]},
            "spef_bytes": timed["spef"].stat().st_size,
            "spef_sha256": sha256(timed["spef"]),
        },
        "constraints": {"clock_port": postroute.CLOCK_PORT, "clock_period_ns": postroute.CLOCK_NS,
                        "propagated": True, "io_delays": None},
        "coverage": timed["coverage"],
        "corners": timed["corners"],
        "paths": {c: paths((work / f"sta_{c}.log").read_text()) for c in postroute.CORNERS},
    }
    evidence.parent.mkdir(parents=True, exist_ok=True)
    # The directory itself can have been replaced by a symlink since.
    refuse_kept(evidence)
    postroute.publish(evidence, record)
    print(f"wrote {evidence}")


if __name__ == "__main__":
    main()

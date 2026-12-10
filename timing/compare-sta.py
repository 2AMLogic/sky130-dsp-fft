#!/usr/bin/env python3
"""Before/after comparison of two `klt sta` reports, recomputed from the JSON.

The baseline is `timing/fft256.sta.all-corners.report.json` (issue #158: the
timing-unconstrained netlist); the successor is
`timing/fft256.clk20ns.sta.report.json` (issue #165: the same RTL mapped
under a 20 ns clock target). The before/after tables in `timing/README.md`
are this script's output, not hand-copied numbers.

Before comparing, the script refuses a report whose assumptions differ from
the baseline's (ideal 20 ns clock on `clk`, no I/O delays, no wire-load
override, no parasitics), a netlist that is not the one its synthesis report
hashed, a mapping delay target that is not the one expected, a corner set
that is not the one the pinned PDK ships, or any corner that is not
`constrained`. It exits 1 when such a check fails; the timing verdict itself
(met or missed) is a result and does not change the exit status.

Run from anywhere: python3 timing/compare-sta.py
Needs the sky130A PDK at the revision `verification/toolchain.json` pins,
under $PDK_ROOT (default ~/.ciel), to read the shipped corner list.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIGNOFF = ("ss_100C_1v60", "tt_025C_1v80", "ff_n40C_1v95")

# label, STA report, netlist, synthesis report, mapping delay target in ps
REPORTS = (
    ("baseline", "timing/fft256.sta.all-corners.report.json",
     "netlist/fft256_stream.sky130_fd_sc_hd.v", "synth/fft256.synth.report.json", None),
    ("clk20ns", "timing/fft256.clk20ns.sta.report.json",
     "netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v",
     "synth/fft256.clk20ns.synth.report.json", 20000),
)

ASSUMPTIONS = {
    "status": "ok",
    "engine": "openroad",
    "hdl_toplevel": "fft256_stream",
    "def_path": None,
    "geometry_source": "netlist_estimate",
    "wire_load_model": None,
    "wire_load_mode": None,
    "clock_mode": "ideal",
    "clock_targets": {"clocks": [{"port": "clk", "period_ns": 20.0}],
                      "clock_groups": []},
    "clock_uncertainty": {"applied": False},
    "spef_path": None,
}


def sha256(relpath):
    return hashlib.sha256((ROOT / relpath).read_bytes()).hexdigest()


def shipped_corners():
    toolchain = json.loads((ROOT / "verification/toolchain.json").read_text())
    libdir = (Path(os.environ.get("PDK_ROOT", Path.home() / ".ciel"))
              / "ciel/sky130/versions" / toolchain["pdk"]["revision"]
              / "sky130A/libs.ref/sky130_fd_sc_hd/lib")
    prefix, suffix = "sky130_fd_sc_hd__", ".lib"
    return {p.name[len(prefix):-len(suffix)] for p in libdir.glob(prefix + "*" + suffix)
            if not p.name.endswith("_ccsnoise" + suffix)}


def check(failures, ok, what):
    print(("  [OK]   " if ok else "  [FAIL] ") + what)
    if not ok:
        failures.append(what)


def num(value, digits):
    return f"{value:+.{digits}f}".replace("-", "\u2212")


def load(failures):
    reports = {}
    for label, report_path, netlist, synth_path, target_ps in REPORTS:
        report = json.loads((ROOT / report_path).read_text())
        for key, expected in ASSUMPTIONS.items():
            check(failures, report.get(key) == expected,
                  f"{label}: {key} is {json.dumps(expected)}")
        digest = sha256(netlist)
        check(failures, report["verilog_path"]["path"] == netlist,
              f"{label}: report timed {netlist}")
        check(failures, report["provenance"]["input"]["content_hash"] == "sha256:" + digest,
              f"{label}: report input hash is that netlist's sha256 ({digest[:8]}...)")
        synth = json.loads((ROOT / synth_path).read_text())
        check(failures, synth["netlist_sha256"] == digest,
              f"{label}: {synth_path} netlist_sha256 is that netlist's sha256")
        check(failures, synth["clock_targets"]["delay_target_ps"] == target_ps,
              f"{label}: mapping delay target is "
              + ("none (clock_period_ns null)" if target_ps is None
                 else f"{target_ps} ps via {synth['clock_targets']['delay_target_basis']}"))
        reports[label] = report
    return reports


def corners_by_name(failures, reports):
    shipped = shipped_corners()
    check(failures, len(shipped) == 16, f"the pinned PDK ships 16 corners ({len(shipped)} found)")
    result = {}
    for label, report in reports.items():
        corners = {c["corner"]: c for c in report["corners"]}
        result[label] = corners
        check(failures, set(corners) == shipped, f"{label}: corner set is the shipped set")
        check(failures, set(SIGNOFF) <= set(corners), f"{label}: the three signoff corners are reported")
        check(failures, all(c["timing_status"] == "constrained" for c in corners.values()),
              f"{label}: timing_status is constrained at every corner")
        check(failures, all(c["engine_log"]["returncode"] == 0 for c in corners.values()),
              f"{label}: every corner's engine run exited 0")
    return result


def print_table(corners, names, full):
    cells = ["corner", "worst setup slack before", "after", "delta",
             "worst hold slack before", "after"]
    if full:
        cells += ["setup violations before", "after", "hold violations before", "after"]
    cells += ["fmax before", "after"]
    print("| " + " | ".join(cells) + " |")
    print("|" + "---|" * len(cells))
    for name in names:
        before, after = corners["baseline"][name], corners["clk20ns"][name]
        row = [f"`{name}`", num(before["worst_slack_ns"], 3) + " ns",
               num(after["worst_slack_ns"], 3) + " ns",
               num(after["worst_slack_ns"] - before["worst_slack_ns"], 3) + " ns",
               num(before["worst_hold_slack_ns"], 5) + " ns",
               num(after["worst_hold_slack_ns"], 5) + " ns"]
        if full:
            row += [str(before["setup_violation_count"]), str(after["setup_violation_count"]),
                    str(before["hold_violation_count"]), str(after["hold_violation_count"])]
        row += [f"{before['fmax_mhz']:.4f} MHz", f"{after['fmax_mhz']:.4f} MHz"]
        print("| " + " | ".join(row) + " |")
    print()


def print_verdicts(corners, names, title, role):
    print(title)
    for label in ("baseline", "clk20ns"):
        rows = corners[label]
        setup = min(names, key=lambda n: rows[n]["worst_slack_ns"])
        hold = min(names, key=lambda n: rows[n]["worst_hold_slack_ns"])
        met = all(rows[n]["worst_slack_ns"] >= 0 and rows[n]["worst_hold_slack_ns"] >= 0
                  for n in names)
        path = rows[setup]["worst_setup_path"]
        print(f"- {label}: {role} `{setup}` ({num(rows[setup]['worst_slack_ns'], 3)} ns,"
              f" {path['startpoint']} -> {path['endpoint']}); smallest hold slack at `{hold}`"
              f" ({num(rows[hold]['worst_hold_slack_ns'], 5)} ns); setup and hold >= 0 at every"
              f" listed corner: {'met' if met else 'MISSED'}")
    print()


def main():
    failures = []
    reports = load(failures)
    corners = corners_by_name(failures, reports)
    if failures:
        print(f"\n{len(failures)} check(s) failed.", file=sys.stderr)
        return 1
    after = corners["clk20ns"]
    every = sorted(after, key=lambda n: after[n]["worst_slack_ns"])
    print("\nSignoff corners (decision 0003); before = timing-unconstrained mapping,"
          " after = 20 ns mapping target:\n")
    print_table(corners, SIGNOFF, full=True)
    print("All 16 shipped corners, reported not binding, in the signoff corners' order and"
          " then the rest:\n")
    print_table(corners, [n for n in every if n in SIGNOFF] + [n for n in every if n not in SIGNOFF],
                full=False)
    print_verdicts(corners, SIGNOFF, "Signoff verdict:", "binding setup corner")
    print_verdicts(corners, every, "Worst corner overall:", "worst setup corner")
    return 0


if __name__ == "__main__":
    sys.exit(main())

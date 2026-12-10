#!/usr/bin/env python3
"""Before/after comparison of two `klt sta` reports, recomputed from the JSON.

The baseline is `timing/fft256.sta.all-corners.report.json` (issue #158: the
timing-unconstrained netlist); the successor is
`timing/fft256.clk20ns.sta.report.json` (issue #165: the same RTL mapped
under a 20 ns clock target). The before/after tables in `timing/README.md`
are this script's output, not hand-copied numbers.

Before comparing, the script checks both requests (20 ns clock on `clk`, no
I/O delays), the reports' assumptions (ideal clock, no wire-load override or
parasitics), and that STA and synthesis identify the expected netlist and
mapping target. Each report must cover exactly the pinned PDK's corners,
with matching Liberty names and hashes, and report 36 unconstrained
endpoints and no unclocked registers at every constrained corner. It exits
1 when a check fails; the timing verdict does not change the exit status.

Run from anywhere: python3 timing/compare-sta.py
Needs the sky130A PDK at the revision `verification/toolchain.json` pins,
under $PDK_ROOT (default ~/.ciel), to read the shipped Liberty files.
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

# Only these constraints are intended; an added I/O delay changes the analysis.
REQUEST_CONSTRAINTS = {"clock_port": "clk", "clock_period_ns": 20.0}
COVERAGE_COUNTS = {"unconstrained_endpoints": 36, "unclocked_registers": 0}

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


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pinned_liberties(failures, pdk):
    libdir = (Path(os.environ.get("PDK_ROOT") or Path.home() / ".ciel")
              / "ciel" / pdk["name"] / "versions" / pdk["revision"]
              / pdk["variant"] / "libs.ref" / pdk["library"] / "lib")
    prefix = pdk["library"] + "__"
    by_corner = {}
    for path in sorted(libdir.glob(prefix + "*.lib")):
        if path.stem.endswith("_ccsnoise"):
            continue
        try:
            digest = "sha256:" + sha256(path)
        except OSError as exc:
            check(failures, False, f"cannot read {path}: {exc}")
            continue
        by_corner[path.stem.removeprefix(prefix)] = (path.stem, digest)
    return by_corner


def check(failures, ok, what):
    print(("  [OK]   " if ok else "  [FAIL] ") + what)
    if not ok:
        failures.append(what)


def num(value, digits):
    return f"{value:+.{digits}f}".replace("-", "\u2212")


def load(failures):
    reports = {}
    for label, report_path, netlist, synth_path, target_ps in REPORTS:
        request_path = report_path.removesuffix(".report.json") + ".request.json"
        request = json.loads((ROOT / request_path).read_text())
        check(failures, request.get("constraints") == REQUEST_CONSTRAINTS,
              f"{label}: request constraints specify only a 20 ns clock on clk (no I/O delays)")
        report = json.loads((ROOT / report_path).read_text())
        for key, expected in ASSUMPTIONS.items():
            check(failures, report.get(key) == expected,
                  f"{label}: {key} is {json.dumps(expected)}")
        digest = sha256(ROOT / netlist)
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
    pdk = json.loads((ROOT / "verification/toolchain.json").read_text())["pdk"]
    shipped = pinned_liberties(failures, pdk)
    check(failures, len(shipped) == 16, f"the pinned PDK ships 16 corners ({len(shipped)} found)")
    result = {}
    for label, report in reports.items():
        recorded_pdk = report["provenance"].get("pdk") or {}
        check(failures, recorded_pdk.get("name") == pdk["variant"]
              and recorded_pdk.get("version") == "open_pdks " + pdk["revision"],
              f"{label}: report identifies the pinned {pdk['variant']} PDK revision")
        corners = {c["corner"]: c for c in report["corners"]}
        result[label] = corners
        check(failures, corners.keys() == shipped.keys() and len(corners) == len(report["corners"]),
              f"{label}: each shipped corner is reported exactly once")
        check(failures, set(SIGNOFF) <= set(corners), f"{label}: the three signoff corners are reported")
        check(failures, all(c["timing_status"] == "constrained" for c in corners.values()),
              f"{label}: timing_status is constrained at every corner")
        check(failures, all(c["engine_log"]["returncode"] == 0 for c in corners.values()),
              f"{label}: every corner's engine run exited 0")
        for name, corner in corners.items():
            context = f"{label}: {name}"
            coverage = corner.get("constraint_completeness") or {}
            check(failures, coverage.get("status") == "incomplete",
                  f"{context} constraint completeness is incomplete (no I/O delays)")
            for field, expected in COVERAGE_COUNTS.items():
                metric = coverage.get(field) or {}
                count = metric.get("count")
                check(failures, metric.get("status") == "ok"
                      and type(count) is int and count == expected,
                      f"{context} {field} count is available and equals {expected}")
            if name in shipped:
                expected_name, expected_hash = shipped[name]
                deck = corner.get("deck") or {}
                check(failures, deck.get("name") == expected_name,
                      f"{context} Liberty name is {expected_name}")
                check(failures, deck.get("content_hash") == expected_hash,
                      f"{context} Liberty SHA-256 matches the pinned library file")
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

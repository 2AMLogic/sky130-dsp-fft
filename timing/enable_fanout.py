#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Direct sink pins per enable driver of a mapped netlist (issue #374).

    python3 timing/enable_fanout.py [NETLIST] [--bound N] [--top K]

The netlist is flattened by Yosys with the pinned Liberty as the cell
library (`read_liberty -lib`, `read_verilog`, `hierarchy`, `flatten`,
`write_json`; no optimization pass runs), so a driver's sinks are counted
across the whole mapped hierarchy and a hierarchy port is never a sink.

Definitions, all structural:

  enable pin     an input pin named DE on a sequential cell
  sequential     a cell with a CLK, CLK_N, GATE or GATE_N pin
  enable driver  a cell output pin or top-level input port that (a) the
                 stall inputs (--from, default in_valid and out_ready) reach
                 through combinational cells and (b) reaches an enable pin
                 through combinational cells. The stall inputs themselves,
                 the gate that forms `en`, every buffer or inverter a design
                 puts behind it and every write-decode gate that `en` feeds
                 are enable drivers.
  fanout         the number of cell input pins on the driver's net (every
                 pin, enable or not); top-level output ports are not pins

It prints the enable pin total, the enable pins the stall inputs reach, the
largest fanout and its driver, and the K largest drivers. `--bound N` exits
1 when an enable driver has more than N sinks. The second figure it prints,
"every driver into an enable pin", is the largest fanout over the complete
combinational fan-in of the enable pins, which adds the registers a write
decode reads its address from; it is reported, not bounded.

Needs `yosys` on PATH and the sky130A PDK at the revision pinned in
verification/toolchain.json under $PDK_ROOT (default ~/.ciel), like
timing/probe-paths.sh. `analyze()` is a pure function of the Yosys JSON.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import defaultdict

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_NETLIST = "netlist/fft256_stream.clk20ns.sky130_fd_sc_hd.v"
CLOCK_PINS = frozenset(("CLK", "CLK_N", "GATE", "GATE_N"))
ENABLE_PIN = "DE"


def pinned_liberty():
    with open(os.path.join(ROOT, "verification", "toolchain.json")) as f:
        pdk = json.load(f)["pdk"]
    root = os.environ.get("PDK_ROOT", os.path.expanduser("~/.ciel"))
    return os.path.join(root, "ciel", pdk["name"], "versions", pdk["revision"],
                        pdk["variant"], "libs.ref", pdk["library"], "lib",
                        pdk["liberty_file"])


def flatten(netlist, liberty, top):
    """The flattened module of `netlist` as Yosys JSON."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "flat.json")
        script = ("read_liberty -lib {lib}; read_verilog {v}; "
                  "hierarchy -check -top {top}; flatten; write_json {out}").format(
                      lib=liberty, v=netlist, top=top, out=out)
        r = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
        if r.returncode:
            sys.exit("yosys failed:\n" + r.stdout + r.stderr)
        with open(out) as f:
            return json.load(f)["modules"][top]


def analyze(module, sources=("in_valid", "out_ready")):
    """Enable-driver fanout of one flattened Yosys JSON module."""
    drivers = {}                      # net bit -> driver name
    through = defaultdict(list)       # input bit -> output bits of a combinational cell
    fanin = defaultdict(list)         # output bit -> input bits of a combinational cell
    fanout = defaultdict(int)         # net bit -> cell input pins
    enable_pins = {}                  # "cell/DE" -> net bit
    for name, port in module["ports"].items():
        if port["direction"] == "input":
            for i, bit in enumerate(port["bits"]):
                if isinstance(bit, int):
                    drivers[bit] = name if len(port["bits"]) == 1 else "%s[%d]" % (name, i)
    for name, cell in module["cells"].items():
        directions = cell.get("port_directions")
        if directions is None:
            raise ValueError("cell %s (%s) has no pin directions: not a library "
                             "cell of the Liberty the netlist was flattened with"
                             % (name, cell["type"]))
        sequential = bool(CLOCK_PINS & set(directions))
        ins, outs = [], []
        for pin, bits in cell["connections"].items():
            for bit in bits:
                if not isinstance(bit, int):
                    continue          # constant
                if directions[pin] == "input":
                    ins.append(bit)
                    fanout[bit] += 1
                    if sequential and pin == ENABLE_PIN:
                        enable_pins["%s/%s" % (name, pin)] = bit
                else:
                    outs.append(bit)
                    drivers[bit] = "%s/%s" % (name, pin)
        if not sequential:
            for i in ins:
                through[i].extend(outs)
            for o in outs:
                fanin[o].extend(ins)

    def closure(start, edges):
        seen, stack = set(start), list(start)
        while stack:
            for nxt in edges.get(stack.pop(), ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen

    source_bits = []
    for name in sources:
        port = module["ports"].get(name)
        if port is None or port["direction"] != "input":
            raise ValueError("no top-level input port %r" % name)
        source_bits += [b for b in port["bits"] if isinstance(b, int)]
    reached = closure(source_bits, through)
    feeding = closure(set(enable_pins.values()), fanin)
    stalled = sorted(pin for pin, bit in enable_pins.items() if bit in reached)

    def ranked(bits):
        return sorted(((fanout[b], drivers.get(b, "<undriven net %d>" % b)) for b in bits),
                      key=lambda t: (-t[0], t[1]))

    return {
        "enable_pins": len(enable_pins),
        "enable_pins_reached": len(stalled),
        "enable_drivers": ranked(reached & feeding),
        "all_drivers_into_enable_pins": ranked(feeding),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("netlist", nargs="?", default=os.path.join(ROOT, DEFAULT_NETLIST))
    ap.add_argument("--top-module", default="fft256_stream")
    ap.add_argument("--liberty", default=None, help="default: the pinned PDK's")
    ap.add_argument("--from", dest="sources", default="in_valid,out_ready",
                    help="top-level stall inputs, comma-separated")
    ap.add_argument("--bound", type=int, default=None,
                    help="exit 1 when an enable driver has more sinks than this")
    ap.add_argument("--top", type=int, default=5, help="drivers to list")
    args = ap.parse_args(argv)
    module = flatten(args.netlist, args.liberty or pinned_liberty(), args.top_module)
    r = analyze(module, tuple(s for s in args.sources.split(",") if s))
    drivers = r["enable_drivers"]
    print("enable pins (DE)\t%d" % r["enable_pins"])
    print("enable pins the stall inputs reach\t%d" % r["enable_pins_reached"])
    print("enable drivers\t%d" % len(drivers))
    worst = drivers[0] if drivers else (0, "-")
    print("largest enable-driver fanout\t%d\t%s" % worst)
    for count, name in drivers[:args.top]:
        print("  %d\t%s" % (count, name))
    every = r["all_drivers_into_enable_pins"]
    print("every driver into an enable pin\t%d drivers, largest %d\t%s" % (
        len(every), every[0][0] if every else 0, every[0][1] if every else "-"))
    if args.bound is not None:
        ok = worst[0] <= args.bound and r["enable_pins_reached"] == r["enable_pins"]
        print("bound %d\t%s" % (args.bound, "met" if ok else "EXCEEDED"))
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

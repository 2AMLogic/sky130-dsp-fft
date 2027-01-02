#!/usr/bin/env python3
"""Prove the pinned synth-to-route register transitions. See layout/README.md."""

import argparse
import json
import platform
import shutil
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from postroute import ROOT, TOP, output, pdk, sha256, write_json

SYNTH = ROOT / "netlist/fft256_stream.sky130_fd_sc_hd.v"
# The proof is of this route, pinned by hash below, whichever one the record selects.
ASBUILT = ROOT / f"layout/out/{TOP}.asbuilt.v"
PINNED = {
    SYNTH: "5a441dc7fa126fbde406230b6f2e489f38d1a288bf9db2a2c649d577dac32185",
    ASBUILT: "7428a7b04394185afd914097231deda68cd7ef221621d258deaf3d3117b32718",
}
LIB_HASH = "8e78e14442062dba34d414fca6490b2f6b96038d4510d1438ca44fee31487135"
FF_PINS = {
    "sky130_fd_sc_hd__dfxtp_1": ("D",),
    "sky130_fd_sc_hd__edfxtp_1": ("D", "DE"),
}
GROUP_SIZE = 1024
TIMEOUT = 120
CONTROL_GROUP = "output-out_valid"
PROOF = ["klt", "equiv", "request.json", "--timeout-s", str(TIMEOUT), "--format", "json"]


def named_bits(name, wire):
    bits = wire["bits"]  # Yosys lists these least-significant bit first.
    for i, bit in enumerate(bits):
        index = wire.get("offset", 0) + (len(bits) - i - 1 if wire.get("upto") else i)
        yield (name if len(bits) == 1 and not index else f"{name}[{index}]"), bit


@dataclass
class Cell:
    name: str
    kind: str
    pins: dict
    inputs: tuple
    outputs: tuple


class Design:
    def __init__(self, module):
        self.inputs = {}
        self.outputs = {}
        for port, spec in module["ports"].items():
            target = {"input": self.inputs, "output": self.outputs}[spec["direction"]]
            target.update(named_bits(port, spec))

        self.input_names = {bit: "input " + name for name, bit in self.inputs.items()}
        self.leaves = {}  # Filled by match() once both designs are available.
        if len(self.input_names) != len(self.inputs):
            raise ValueError("aliased primary inputs")
        self.drivers = {}
        self.regs = {}
        for name, raw in module["cells"].items():
            pins = {}
            for pin, bits in raw["connections"].items():
                pins[pin], = bits  # All connected library pins are scalar.
            dirs = raw["port_directions"]
            cell = Cell(name, raw["type"], pins, tuple(p for p in pins if dirs[p] == "input"),
                        tuple(p for p in pins if dirs[p] == "output"))
            if set(cell.inputs + cell.outputs) != set(pins):
                raise ValueError(f"unexpected pin direction on {name}")
            for pin in cell.outputs:
                bit = pins[pin]
                if not isinstance(bit, int) or bit in self.drivers or bit in self.input_names:
                    raise ValueError(f"invalid or multiply driven bit at {name}/{pin}")
                self.drivers[bit] = cell
            if cell.kind in FF_PINS:
                if set(pins) != {"CLK", "Q", *FF_PINS[cell.kind]}:
                    raise ValueError(f"unexpected register pins on {name}")
                self.regs[pins["Q"]] = cell

        self.aliases = defaultdict(set)
        for name, wire in module["netnames"].items():
            if not wire["hide_name"]:
                for alias, bit in named_bits(name, wire):
                    if bit in self.regs:
                        self.aliases[bit].add(alias)

    def clock_depth(self, bit):
        """Accept clk itself or X <- A through the pinned Liberty's buf_4."""
        seen = set()
        while bit != self.inputs["clk"]:
            cell = self.drivers.get(bit)
            if (bit in seen or cell is None or cell.kind != "sky130_fd_sc_hd__buf_4"
                    or bit != cell.pins["X"]):
                return None
            seen.add(bit)
            bit = cell.pins["A"]
        return len(seen)

    def cone(self, roots):
        cells, leaves = {}, set()
        pending = list(roots)
        while pending:
            bit = pending.pop()
            if bit in self.leaves:
                leaves.add(self.leaves[bit])
            elif bit not in ("0", "1"):
                cell = self.drivers.get(bit)
                if cell is None or cell.kind in FF_PINS:
                    raise ValueError(f"unaccounted source at bit {bit!r}")
                if cell.name not in cells:
                    cells[cell.name] = cell
                    pending.extend(cell.pins[p] for p in cell.inputs)
        return cells, leaves

    def emit(self, path, roots, cells, inputs, ports):
        def signal(bit):
            if bit in self.leaves:
                return f"i[{inputs[self.leaves[bit]]}]"
            if bit in ("0", "1"):
                return f"1'b{bit}"
            return f"n{bit}"

        lines = [f"module {path.stem}({ports});"]
        for cell in cells.values():
            lines.extend(f"wire {signal(cell.pins[p])};" for p in cell.outputs)
        for i, cell in enumerate(cells.values()):
            pins = ", ".join(f".{p}({signal(b)})" for p, b in cell.pins.items())
            lines.append(f"{cell.kind} g{i} ({pins});")
        lines.extend(f"assign o[{i}] = {signal(b)};" for i, b in enumerate(roots))
        path.write_text("\n".join([*lines, "endmodule", ""]))


def stage(work, sources):
    """Copy the pinned files into the run and verify the bytes the proof will read.

    `sources` maps a staged name to (checkout path, SHA-256). Nothing reads the
    checkout path after this, so a later change there cannot detach the evidence
    hashes from the logic that was proven.
    """
    directory = work / "inputs"
    directory.mkdir()
    staged = {}
    for name, (source, digest) in sources.items():
        staged[name] = directory / name
        shutil.copyfile(source, staged[name])
        if sha256(staged[name]) != digest:
            raise ValueError(f"SHA-256 differs from the pinned input: {source}")
    return staged


def flatten(work, side, source, liberty):
    script = work / f"{side}.ys"
    script.write_text(f'read_liberty -lib "{liberty}"\nread_verilog "{source}"\n'
                      f'hierarchy -check -top {TOP}\nflatten -noscopeinfo -separator /\n'
                      f'check -assert {TOP}\nselect {TOP}\nwrite_json -selected {side}.json\n')
    subprocess.run(["yosys", "-q", "-l", f"{side}.log", script.name], cwd=work, check=True)
    module = json.loads((work / f"{side}.json").read_text())["modules"][TOP]
    return Design(module)


def match(gold, gate):
    if gold.inputs.keys() != gate.inputs.keys() or gold.outputs.keys() != gate.outputs.keys():
        raise ValueError("top-level port bits differ")
    # Rebuild the cut on every pairing, including when reusing gold for the control.
    for design in (gold, gate):
        design.leaves = design.input_names.copy()
    by_alias = defaultdict(set)
    for q, aliases in gate.aliases.items():
        for alias in aliases:
            by_alias[alias].add(q)
    candidates = {q: {other for name in gold.aliases[q] for other in by_alias[name]}
                  for q in gold.regs}
    owners = defaultdict(set)
    for q, others in candidates.items():
        for other in others:
            owners[other].add(q)

    pairs = {}
    for q, others in candidates.items():
        if len(others) != 1:
            continue
        other, = others
        if len(owners[other]) != 1 or gold.regs[q].kind != gate.regs[other].kind:
            continue
        name = min(gold.aliases[q] & gate.aliases[other])
        pairs[name] = (gold.regs[q], gate.regs[other])
        gold.leaves[q] = gate.leaves[other] = "Q " + name

    unmatched = {}
    for side, design in (("gold", gold), ("gate", gate)):
        unmatched[side] = []
        for q, cell in design.regs.items():
            if q not in design.leaves:
                unmatched[side].append({"instance": cell.name, "aliases": sorted(design.aliases[q]),
                                        "uncovered_pins": ["CLK", *FF_PINS[cell.kind]]})
                design.leaves[q] = side + " unmatched Q " + cell.name
    return pairs, unmatched


def prove(work, group, gold, gate, points, liberty):
    directory = work / group
    directory.mkdir()
    names, gold_bits, gate_bits = zip(*points)
    gold_cells, gold_inputs = gold.cone(gold_bits)
    gate_cells, gate_inputs = gate.cone(gate_bits)
    inputs = {name: i for i, name in enumerate(sorted(gold_inputs | gate_inputs))}
    port_map = {"i": list(inputs), "o": list(names)}
    write_json(directory / "ports.json", port_map)
    out_range = f"[{len(points) - 1}:0]"
    in_port = f"input [{len(inputs) - 1}:0] i, " if inputs else ""
    ports = f"{in_port}output {out_range} o"
    gold.emit(directory / "synth.v", gold_bits, gold_cells, inputs, ports)
    gate.emit(directory / "route.v", gate_bits, gate_cells, inputs, ports)

    # Put both cones in one miter so Yosys can merge identical Liberty logic
    # *across* sides before SAT (important in the multipliers). Every output
    # bit is the XOR of a single pair of named endpoints.
    drive = ".i(i), " if inputs else ""
    (directory / "compare.v").write_text(
        f"module compare({ports});\n  wire {out_range} g, r;\n"
        f"  synth a({drive}.o(g));\n  route b({drive}.o(r));\n"
        "  assign o = g ^ r;\nendmodule\n"
    )
    (directory / "zero.v").write_text(f"module zero({ports});\n  assign o = 0;\nendmodule\n")
    request = {"engine": "yosys-sequential", "induction_depth": 1,
               "gold": {"sources": ["zero.v"], "top": "zero"},
               "gate": {"sources": ["synth.v", "route.v", "compare.v"], "top": "compare",
                        "liberty": str(liberty)}}
    write_json(directory / "request.json", request)
    with (directory / "report.json").open("w") as out:
        rc = subprocess.run(PROOF, cwd=directory, stdout=out, check=False).returncode
    report = json.loads((directory / "report.json").read_text())
    status = report.get("status")
    if {"equivalent": 0, "counterexample": 3, "inconclusive": 4}.get(status) != rc:
        raise RuntimeError(f"{group}: unexpected klt result, see {directory}/report.json")
    result = {"group": group, "points": len(points), "status": status,
              "klt_input_hash": report["provenance"]["input"]["content_hash"],
              "port_map_sha256": sha256(directory / "ports.json")}
    if status != "equivalent":
        result["diagnostics"] = report["diagnostics"]
    if report["counterexample"]:
        result["counterexample"] = report["counterexample"]
        result["ports"] = port_map
    print(f"{group}: {status} ({len(points)} compared)", flush=True)
    return result


def output_groups(gold, gate):
    groups = defaultdict(list)
    for name, bit in sorted(gold.outputs.items()):
        group = "output-" + name.split("[")[0]
        groups[group].append((name, bit, gate.outputs[name]))
    return groups


def prove_groups(work, gold, gate, pairs, liberty):
    by_module = defaultdict(list)
    clock_counts = Counter()
    clock_unproven = []
    depths = {}
    for name, (g, r) in sorted(pairs.items()):
        by_module[g.name.rpartition("/")[0] or TOP].append(name)
        depths[name] = gold.clock_depth(g.pins["CLK"]), gate.clock_depth(r.pins["CLK"])
        if None in depths[name]:
            clock_unproven.append(name)
        else:
            clock_counts[depths[name]] += 1
    clock = {
        "paths_to_clk": [{"gold_buf4": a, "gate_buf4": b, "registers": n}
                         for (a, b), n in sorted(clock_counts.items())],
        "unproven_matched": clock_unproven,
    }

    results = []
    proven_regs = 0
    proven_pins = Counter()
    inventory = work / "registers.tsv"
    with inventory.open("w") as out:
        print("group\tcommon_Q_name\tgold_instance\tgate_instance\tinput_pins\tgold_clk_buf4\tgate_clk_buf4"
              "\tother_gold_Q_names\tother_gate_Q_names", file=out)
        for module, names in sorted(by_module.items()):
            for start in range(0, len(names), GROUP_SIZE):
                members = names[start:start + GROUP_SIZE]
                group = f"{module.replace('/', '-')}-{start // GROUP_SIZE:02d}"
                points = []
                for name in members:
                    g, r = pairs[name]
                    pins = FF_PINS[g.kind]
                    print(group, name, g.name, r.name, ",".join(pins), *depths[name],
                          ",".join(sorted(gold.aliases[g.pins["Q"]] - {name})),
                          ",".join(sorted(gate.aliases[r.pins["Q"]] - {name})), sep="\t", file=out)
                    points.extend((name + "/" + p, g.pins[p], r.pins[p]) for p in pins)
                result = prove(work, group, gold, gate, points, liberty)
                result["registers"] = len(members)
                results.append(result)
                if result["status"] == "equivalent":
                    proven_regs += sum(None not in depths[name] for name in members)
                    for name in members:
                        proven_pins.update(FF_PINS[pairs[name][0].kind])

    proven_outputs = 0
    groups = output_groups(gold, gate)
    for group, points in groups.items():
        result = prove(work, group, gold, gate, points, liberty)
        results.append(result)
        if result["status"] == "equivalent":
            proven_outputs += len(points)
    total_pins = Counter(p for cell in gold.regs.values() for p in FF_PINS[cell.kind])
    coverage = {
        "pin_bits_proven": {p: proven_pins[p] for p in total_pins}, "pin_bits_total": dict(total_pins),
        "registers_proven": proven_regs, "registers_total": len(gold.regs),
        "output_bits_proven": proven_outputs, "output_bits_total": len(gold.outputs),
    }
    return {"groups": results, "coverage": coverage, "clock": clock,
            "register_inventory_sha256": sha256(inventory)}


def negative_control(work, routed, gold, pairs, unmatched, liberty):
    # Re-elaborate a one-gate edit in the complete as-built file before cutting.
    original = routed.read_text()
    before = "sky130_fd_sc_hd__and2_1 _28_ ("
    after = "sky130_fd_sc_hd__or2_1 _28_ ("
    if original.count(before) != 1:
        raise ValueError("negative-control gate is not unique")
    mutant = work / "mutant.v"
    mutant.write_text(original.replace(before, after))
    changed = flatten(work, "mutant", mutant, liberty)
    mutant_pairs, mutant_unmatched = match(gold, changed)
    if mutant_pairs.keys() != pairs.keys() or mutant_unmatched != unmatched:
        raise ValueError("negative control changed the state correspondence")
    control = prove(work, CONTROL_GROUP + "-mutant", gold, changed,
                    output_groups(gold, changed)[CONTROL_GROUP], liberty)
    return {**control, "original_group": CONTROL_GROUP, "replace": [before, after],
            "mutant_sha256": sha256(mutant)}


def run(work):
    pin, base = pdk()
    liberty = (base / "libs.ref" / pin["library"] / "lib" / pin["liberty_file"]).resolve()
    staged = stage(work, {"synth.v": (SYNTH, PINNED[SYNTH]), "asbuilt.v": (ASBUILT, PINNED[ASBUILT]),
                          "cells.lib": (liberty, LIB_HASH)})
    liberty = staged["cells.lib"]

    gold = flatten(work, "gold", staged["synth.v"], liberty)
    gate = flatten(work, "gate", staged["asbuilt.v"], liberty)
    pairs, unmatched = match(gold, gate)
    record = {
        "netlists": {str(p.relative_to(ROOT)): h for p, h in PINNED.items()},
        "pdk": {**pin, "liberty_sha256": LIB_HASH},
        "tools": {"klt": output(["klt", "--version"]), "yosys": output(["yosys", "-V"]),
                  "iverilog": output(["iverilog", "-V"]).splitlines()[0],
                  "python": platform.python_version()},
        "proof_engine": "yosys-sequential",
        "proof_command": " ".join(PROOF),
        "registers": {"gold": len(gold.regs), "gate": len(gate.regs), "matched": len(pairs),
                      "unmatched_counts": {s: len(v) for s, v in unmatched.items()}, "unmatched": unmatched},
    }
    record.update(prove_groups(work, gold, gate, pairs, liberty))
    control = negative_control(work, staged["asbuilt.v"], gold, pairs, unmatched, liberty)
    record["negative_control"] = control
    write_json(work / "evidence.json", record)
    baseline = next(r for r in record["groups"] if r["group"] == CONTROL_GROUP)
    if (control["port_map_sha256"] != baseline["port_map_sha256"]
            or control["klt_input_hash"] == baseline["klt_input_hash"]):
        raise RuntimeError("negative control must change the cone logic and preserve the port map")
    if (baseline["status"] != "equivalent" or control["status"] != "counterexample"
            or not control.get("counterexample", {}).get("confirmed_by_simulation")):
        raise RuntimeError("negative control requires an equivalent baseline and a counterexample")
    cov = record["coverage"]
    print(f"Proven registers {cov['registers_proven']}/{cov['registers_total']}, "
          f"output bits {cov['output_bits_proven']}/{cov['output_bits_total']}. See {work}/evidence.json")
    if any(r["status"] == "counterexample" for r in record["groups"]):
        raise RuntimeError(f"baseline counterexample; see {work}/evidence.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work_dir", type=Path, help="new directory for requests, reports and evidence")
    work = parser.parse_args().work_dir.resolve()
    work.mkdir(parents=True)
    run(work)

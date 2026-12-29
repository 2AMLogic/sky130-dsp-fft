#!/usr/bin/env python3
"""Match the gates `klt erc` flags to the router's antenna verdicts.

    compare.py ERC_SUMMARY ROUTED.def ROUTER_REPORT > erc-vs-router.tsv

`klt erc` names a gate by its cell pin labels and position, not by design net,
so each gate is located in the DEF (the row and instance under its bounding
box) and its labelled input pins are mapped to nets. For every violating layer the row
shows the router's side-area ratio and limit at the same instance pin, or `-`
where the router report has no entry there. Where the labels leave more than
one input pin, the router columns read `ambiguous` and `net` and `pin` list
every candidate. Standard library only.
"""
import bisect
import collections
import json
import re
import sys

# Output pin names of sky130_fd_sc_hd cells. A gate's labels include its
# driver's output, but only an input pin of the located instance has the gate.
OUTPUT_PINS = {"X", "Y", "Z", "Q", "Q_N", "SUM", "COUT", "COUT_N", "GCLK", "HI", "LO"}


def read_def(path):
    """Return ({row y: [(x, instance)]}, {instance: {(net, pin)}})."""
    rows, pins, section, net = collections.defaultdict(list), collections.defaultdict(set), None, None
    with open(path) as design:
        for line in design:
            text = line.strip()
            if line.startswith(("COMPONENTS ", "NETS ")):
                section = line.split()[0]
            elif line.startswith("END "):
                section = None
            elif section == "COMPONENTS" and text.startswith("- "):
                m = re.match(r"- (\S+) (\S+) .*?(?:PLACED|FIXED) \( (-?\d+) (-?\d+) \)", text)
                if m and not re.search(r"fill|tapvpwr", m[2]):
                    rows[int(m[4])].append((int(m[3]), m[1].replace("\\", "")))
            elif section == "NETS":
                if text.startswith("- "):
                    net = text.split()[1].replace("\\", "")
                for instance, pin in re.findall(r"\( (\S+) (\S+) \)", text.split("+ ")[0]):
                    if not pin.lstrip("-").isdigit():
                        pins[instance.replace("\\", "")].add((net, pin))
    for row in rows.values():
        row.sort()
    return rows, pins


def router_side_ratios(path, nets):
    """Return {(net, instance, pin, layer): (ratio, limit)} for the partial side area."""
    found, net, instance, pin, layer, ratio = {}, None, None, None, None, None
    with open(path) as report:
        for line in report:
            text = line.strip()
            if text.startswith("Net: "):
                net, instance = text[5:].replace("\\", ""), None
            elif net not in nets:
                continue
            elif text.startswith("Pin:"):
                instance, pin = text.split()[1].replace("\\", "").rsplit("/", 1)
            elif text.startswith("Layer:"):
                layer = text.split()[1]
            elif "area ratio:" in text:
                ratio = float(text.split(":")[1])
            elif text.startswith("Required ratio:") and "(Side area)" in text:
                found[(net, instance, pin, layer)] = (ratio, float(text.split()[2]))
    return found


def main():
    summary, design, report = sys.argv[1:4]
    with open(summary) as handle:
        gates = [g for g in json.load(handle)["gates_not_passing"] if g["antenna_verdict"] == "violate"]
    rows, pins = read_def(design)
    ys = sorted(rows)
    located = []
    for gate in gates:
        box = gate["bbox"]
        row = rows[ys[bisect.bisect_right(ys, box["bottom"]) - 1]]
        instance = row[bisect.bisect_right(row, (box["left"], "\x7f")) - 1][1]
        names = set(gate["net"].split(",")) - OUTPUT_PINS
        located.append((gate, instance, sorted((n, p) for n, p in pins[instance] if p in names)))
    ratios = router_side_ratios(report, {n for _, _, found in located for n, _ in found})
    print("\t".join(["gate", "instance", "net", "pin", "layer",
                     "erc_ratio", "erc_limit", "router_ratio", "router_limit"]))
    for gate, instance, found in located:
        net = ",".join(n for n, _ in found) or "-"
        pin = ",".join(p for _, p in found) or "-"
        for level in gate["levels"]:
            if level["verdict"] != "violate":
                continue
            if len(found) > 1:
                ratio = limit = "ambiguous"
            else:
                keys = [(n, instance, p, level["layer"]) for n, p in found]
                ratio, limit = ratios.get(keys[0], ("-", "-")) if keys else ("-", "-")
            row = [gate["gate_id"], instance, net, pin, level["layer"], round(level["antenna_ratio"], 2),
                   level["antenna_ratio_max"], ratio, limit]
            print("\t".join(map(str, row)))


if __name__ == "__main__":
    main()

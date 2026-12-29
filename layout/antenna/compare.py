#!/usr/bin/env python3
"""Match the gates `klt erc` flags to the router's antenna verdicts.

    compare.py ERC_SUMMARY ROUTED.def ROUTER_REPORT > erc-vs-router.tsv

`klt erc` names a gate by its cell pin labels and position, not by design net,
so each gate is located in the DEF (the row and instance under its bounding
box) and its pins are mapped to nets. For every violating layer the row shows
the router's side-area ratio and limit at the same instance, or `-` where the
router report has no entry there. Standard library only.
"""
import bisect
import collections
import json
import re
import sys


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
    """Return {(net, instance, layer): (ratio, limit)} for the partial side area."""
    found, net, instance, layer, ratio = {}, None, None, None, None
    with open(path) as report:
        for line in report:
            text = line.strip()
            if text.startswith("Net: "):
                net, instance = text[5:].replace("\\", ""), None
            elif net not in nets:
                continue
            elif text.startswith("Pin:"):
                instance = text.split()[1].replace("\\", "").rsplit("/", 1)[0]
            elif text.startswith("Layer:"):
                layer = text.split()[1]
            elif "area ratio:" in text:
                ratio = float(text.split(":")[1])
            elif text.startswith("Required ratio:") and "(Side area)" in text:
                found[(net, instance, layer)] = (ratio, float(text.split()[2]))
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
        names = set(gate["net"].split(","))
        located.append((gate, instance, sorted({n for n, p in pins[instance] if p in names})))
    ratios = router_side_ratios(report, {n for _, _, nets in located for n in nets})
    print("\t".join(["gate", "instance", "net", "layer", "erc_ratio", "erc_limit", "router_ratio", "router_limit"]))
    for gate, instance, nets in located:
        for level in gate["levels"]:
            if level["verdict"] != "violate":
                continue
            hits = [(n, ratios[(n, instance, level["layer"])]) for n in nets if (n, instance, level["layer"]) in ratios]
            net, (ratio, limit) = hits[0] if hits else (",".join(nets), ("-", "-"))
            row = [gate["gate_id"], instance, net, level["layer"], round(level["antenna_ratio"], 2),
                   level["antenna_ratio_max"], ratio, limit]
            print("\t".join(map(str, row)))


if __name__ == "__main__":
    main()

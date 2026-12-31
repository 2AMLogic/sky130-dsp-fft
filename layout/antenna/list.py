#!/usr/bin/env python3
"""Turn an OpenROAD `check_antennas -verbose` report into a per-net violation list.

    list.py REPORT [--def ROUTED.def] [--expect-nets N]

Prints one tab-separated row per violating (net, pin, layer, check). With
--def, each row also carries the number of diodes the
router's repair put on its net (instances named ANTENNA_*). With
--expect-nets, exits 1 unless the report names exactly N violating nets.
Standard library only.
"""
import argparse
import re
import sys

CHECKS = {
    "Gate area": "partial_area",
    "Side area": "partial_side_area",
    "Cumulative area": "cumulative_area",
    "Cumulative side area": "cumulative_side_area",
}


def parse(path):
    with open(path) as report:
        yield from parse_lines(report)


def parse_lines(report, *, side_area_nets=None):
    """Yield violated limits, or all partial side-area limits on the given nets.

    Select nets by their unescaped names. Rows retain the report's spelling.
    """
    violations_only = side_area_nets is None
    # The violation list checks decimal limits. The comparison accepts any float.
    limit_field = r"[\d.]+" if violations_only else r"\S+"
    required = re.compile(rf"Required ratio:\s+({limit_field})\s+\(([^)]+)\)")
    net = instance = master = pin = layer = None
    ratio = None
    skip_net = not violations_only
    for line in report:
        text = line.strip()
        if text.startswith("Net: "):
            net = text[5:]
            skip_net = not violations_only and net.replace("\\", "") not in side_area_nets
            instance = master = pin = layer = None
        elif skip_net:
            continue
        elif text.startswith("Pin:"):
            fields = text[4:].split()
            if not violations_only and len(fields) == 1:
                # A pin name alone is sufficient for the comparison key.
                name, master = fields[0], ""
            else:
                name, master = fields[:2]
            instance, pin = name.rsplit("/", 1)
            master = master.strip("()")
            layer = None
        elif text.startswith("Layer:"):
            layer = text.split()[1]
        elif "area ratio:" in text:
            ratio = float(text.split(":")[1])
        elif text.startswith("Required ratio:"):
            if violations_only:
                if not text.endswith("(VIOLATED)"):
                    continue
            elif "(Side area)" not in text:
                continue
            match = required.match(text)
            if violations_only and (not match or None in (net, instance, layer, ratio)):
                sys.exit(f"error: cannot parse violation: {text!r}")
            if not match:
                raise ValueError(f"cannot parse side-area limit: {text!r}")
            yield {
                "net": net,
                "instance": instance,
                "master": master,
                "pin": pin,
                "layer": layer,
                "check": CHECKS[match.group(2)],
                "ratio": ratio,
                "limit": float(match.group(1)),
            }


def diodes_per_net(path, nets):
    """Count ANTENNA_* terminals on each of `nets` in the DEF's NETS section."""
    counts = {}
    inside = False
    current = None
    with open(path) as design:
        for line in design:
            if line.startswith("NETS "):
                inside = True
            elif line.startswith("END NETS"):
                break
            elif inside:
                text = line.strip()
                if text.startswith("- "):
                    name = text.split()[1].replace("\\", "")
                    current = name if name in nets else None
                if current:
                    # Terminals precede the routing; routing points carry numbers.
                    head = re.split(r"\+ ", text)[0]
                    counts[current] = counts.get(current, 0) + len(
                        re.findall(r"\( ANTENNA_\d+ DIODE \)", head)
                    )
    missing = nets - counts.keys()
    if missing:
        sys.exit(f"error: nets absent from the DEF: {sorted(missing)[:5]}")
    return counts


def main():
    args = argparse.ArgumentParser()
    args.add_argument("report")
    args.add_argument("--def", dest="design")
    args.add_argument("--expect-nets", type=int)
    opts = args.parse_args()

    violations = list(parse(opts.report))
    nets = {v["net"].replace("\\", "") for v in violations}
    if opts.expect_nets is not None and len(nets) != opts.expect_nets:
        sys.exit(f"error: {len(nets)} violating nets, expected {opts.expect_nets}")
    if opts.design:
        counts = diodes_per_net(opts.design, nets)
        for violation in violations:
            violation["diodes_on_net"] = counts[violation["net"].replace("\\", "")]
    columns = ["net", "instance", "master", "pin", "layer", "check", "ratio", "limit"]
    if opts.design:
        columns.append("diodes_on_net")
    pins = {(v["instance"], v["pin"]) for v in violations}
    print(f"# nets={len(nets)} pins={len(pins)} rows={len(violations)}")
    print("\t".join(columns))
    for violation in violations:
        print("\t".join(str(violation[c]) for c in columns))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Per-pass antenna history of a repaired route, from its engine stdout log.

    passes.py ROUTE_STDOUT_LOG

`klt place-and-route` (0.10.9) runs `check_antennas -verbose` before every
antenna-repair pass and once after the last one only in summary. This prints,
for every net that violated before any pass, a tab-separated row saying at
which pre-pass checks it violated, plus the engine's own repair messages as
comments. Standard library only.
"""
import re
import sys

import list as report_list

BEGIN = "===KLT_ANTENNA_CANDIDATES_BEGIN==="
END = "===KLT_ANTENNA_CANDIDATES_END==="


def read(lines):
    """Return (candidate net sets, one per pass; engine message lines)."""
    passes, block, messages = [], None, []
    for line in lines:
        text = line.strip()
        if text == BEGIN:
            block = []
        elif text == END:
            nets = {v["net"].replace("\\", "") for v in report_list.parse_lines(block)}
            found = [m for m in (re.search(r"ANT-0002\] Found (\d+) net", t) for t in block) if m]
            if not found or int(found[-1][1]) != len(nets):
                sys.exit(f"error: pass {len(passes) + 1}: parsed {len(nets)} nets, engine disagrees")
            passes.append(nets)
            messages.append(f"before pass {len(passes)}: {len(nets)} violating nets")
            block = None
        elif block is not None:
            block.append(line)
        elif re.search(r"GRT-00(12|15|09)|GRT-0243|ANT-000[12]|KLT_ROUTING_COMPLETENESS signal", text):
            messages.append(text)
    if block is not None or not passes:
        sys.exit("error: no complete antenna candidates block in the log")
    return passes, messages


def main():
    with open(sys.argv[1]) as log:
        passes, messages = read(log)
    for message in messages:
        print(f"# {message}")
    print("\t".join(["net"] + [f"violating_before_pass_{i + 1}" for i in range(len(passes))]))
    for net in sorted(set().union(*passes)):
        print("\t".join([net] + [str(int(net in p)) for p in passes]))


if __name__ == "__main__":
    main()

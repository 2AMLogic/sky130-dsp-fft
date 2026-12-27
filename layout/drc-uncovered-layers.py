#!/usr/bin/env python3
"""List the drawn layer/datatype pairs of a stream that a KLayout DRC deck never reads.

usage: drc-uncovered-layers.py DECK STREAM TOP     (needs the `klayout` module)

A pair counts as read when an `input(...)` or `polygons(...)` selector anywhere
in the deck names it, whichever section switch guards the line. Only geometry
in TOP's hierarchy is counted; text labels are not.
"""
import re
import sys

import klayout.db as db


def in_spec(value, spec):
    """True when `value` is in a KLayout datatype list such as "0-4,6-43,45-*"."""
    for part in spec.split(","):
        low, _, high = part.partition("-")
        if int(low) <= value and (high == "*" or value <= int(high or low)):
            return True
    return False


deck_path, stream, top_name = sys.argv[1:]
with open(deck_path) as handle:
    deck = "\n".join(line.split("#", 1)[0] for line in handle)

named = dict(re.findall(r'^(\w+)\s*=\s*"(\d+/[\d,*-]+)"', deck, re.M))
selectors = []
for args in re.findall(r"\b(?:input|polygons)\(([^()]*)\)", deck):
    args = args.strip()
    numeric = re.fullmatch(r"(\d+)\s*,\s*(\d+)", args)
    if numeric:
        selectors.append(numeric.groups())
    elif args in named:
        selectors.append(named[args].split("/"))
    elif args != "$input":
        sys.exit(f"unrecognized layer selector: {args!r}")

layout = db.Layout()
layout.read(stream)
top = layout.cell(top_name)
cells = [top] + [layout.cell(index) for index in top.called_cells()]
for index in layout.layer_indexes():
    info = layout.get_info(index)
    if any(int(l) == info.layer and in_spec(info.datatype, d) for l, d in selectors):
        continue
    drawn = [c.name for c in cells if any(not s.is_text() for s in c.shapes(index).each())]
    if drawn:
        where = ", ".join(drawn[:3]) + (", ..." if len(drawn) > 3 else "")
        print(f"{info.layer}/{info.datatype}\t{len(drawn)} cell(s): {where}")

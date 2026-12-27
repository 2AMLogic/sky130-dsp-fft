#!/usr/bin/env python3
from __future__ import annotations

import os
import sys

import klayout.db as db

MET1 = (68, 20)
DEFAULT_OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "drc-negctl.gds")


def build() -> db.Layout:
    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("drc_negctl")
    shapes = top.shapes(layout.layer(*MET1))
    shapes.insert(db.Box(0, 0, 2000, 100))
    shapes.insert(db.Box(0, 1000, 2000, 1200))
    shapes.insert(db.Box(0, 1300, 2000, 1500))
    return layout


def main(argv: list[str]) -> int:
    output = argv[1] if len(argv) > 1 else DEFAULT_OUTPUT
    options = db.SaveLayoutOptions()
    options.format = "GDS2"
    options.gds2_libname = "drc_negctl"
    options.gds2_write_timestamps = False
    build().write(output, options)
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

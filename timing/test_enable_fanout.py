# SPDX-License-Identifier: Apache-2.0
"""Tests of the enable-driver count (issue #374). The flattening tests use
Yosys if available. All tests run without a PDK:
python3 -m unittest discover -s timing"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import enable_fanout  # noqa: E402


def cell(kind, **pins):
    """A library cell; a pin named X, Y or Q is its output."""
    return {"type": kind,
            "port_directions": {p: "output" if p in ("X", "Y", "Q") else "input" for p in pins},
            "connections": {p: [b] for p, b in pins.items()}}


def module(cells, outputs=()):
    ports = {"clk": {"direction": "input", "bits": [1]},
             "in_valid": {"direction": "input", "bits": [2]},
             "out_ready": {"direction": "input", "bits": [3]}}
    for name, bit in outputs:
        ports[name] = {"direction": "output", "bits": [bit]}
    return {"ports": ports, "cells": cells}


def flops(n, enable, first=100, prefix="f"):
    return {"%s%d" % (prefix, i): cell("edfxtp_1", CLK=1, D="0", DE=enable, Q=first + i)
            for i in range(n)}


@unittest.skipUnless(shutil.which("yosys"), "yosys not on PATH")
class Flatten(unittest.TestCase):
    def measure(self, verilog):
        with tempfile.TemporaryDirectory() as d:
            lib, netlist = Path(d, "cells.lib"), Path(d, "netlist.v")
            lib.write_text("""
library(cells) {
  cell(edff) {
    pin(CLK) { direction : input; }
    pin(D) { direction : input; }
    pin(DE) { direction : input; }
    pin(Q) { direction : output; }
  }
}
""")
            netlist.write_text(verilog)
            return enable_fanout.analyze(enable_fanout.flatten(netlist, lib, "top"))

    def test_kept_module_and_instance_count_loads_across_the_boundary(self):
        # A wire through a whitebox must not split one driver into two.
        r = self.measure("""
(* whitebox *) module feedthrough(input a, output y);
  assign y = a;
endmodule
(* keep_hierarchy *) module bank(input clk, en, output [31:0] q);
  genvar i;
  for (i = 0; i < 32; i = i + 1) begin : bits
    edff f(.CLK(clk), .D(1'b0), .DE(en), .Q(q[i]));
  end
endmodule
module top(input clk, in_valid, out_ready, output [32:0] q);
  wire en;
  feedthrough w(.a(in_valid), .y(en));
  (* keep_hierarchy *) bank u(.clk(clk), .en(en), .q(q[31:0]));
  edff f(.CLK(clk), .D(1'b0), .DE(in_valid), .Q(q[32]));
endmodule
""")
        self.assertEqual((r["enable_pins"], r["enable_pins_reached"]), (33, 33))
        self.assertEqual(r["enable_drivers"], [(33, "in_valid")])

    def test_open_and_omitted_enable_pins_still_exist(self):
        r = self.measure("""
module top(input clk, in_valid, out_ready, output [2:0] q);
  edff a(.CLK(clk), .D(1'b0), .DE(in_valid), .Q(q[0]));
  edff b(.CLK(clk), .D(1'b0), .DE(), .Q(q[1]));
  edff c(.CLK(clk), .D(1'b0), .Q(q[2]));
endmodule
""")
        self.assertEqual((r["enable_pins"], r["enable_pins_reached"]), (3, 1))
        self.assertEqual(r["enable_drivers"], [(1, "in_valid")])


class Analyze(unittest.TestCase):
    def test_one_gate_driving_every_enable_pin(self):
        cells = {"g": cell("and2_1", A=2, B=3, X=10), **flops(40, 10)}
        r = enable_fanout.analyze(module(cells, outputs=[("en_out", 10)]))
        self.assertEqual((r["enable_pins"], r["enable_pins_reached"]), (40, 40))
        # the output port on net 10 is not a sink pin
        self.assertEqual(r["enable_drivers"], [(40, "g/X"), (1, "in_valid"), (1, "out_ready")])

    def test_a_tree_behind_the_gate_counts_every_level(self):
        cells = {"g": cell("and2_1", A=2, B=3, X=10),
                 "b": cell("inv_1", A=10, Y=11),
                 "l0": cell("inv_1", A=11, Y=12), "l1": cell("inv_1", A=11, Y=13),
                 **flops(3, 12, 100, "a"), **flops(5, 13, 200, "b")}
        r = enable_fanout.analyze(module(cells))
        self.assertEqual(r["enable_pins_reached"], 8)
        self.assertEqual(r["enable_drivers"][:3], [(5, "l1/Y"), (3, "l0/Y"), (2, "b/Y")])
        self.assertEqual(len(r["enable_drivers"]), 6)

    def test_a_pin_that_is_not_an_enable_still_loads_the_driver(self):
        cells = {"g": cell("and2_1", A=2, B=3, X=10), **flops(2, 10),
                 "other": cell("nand2_1", A=10, B=3, Y=20)}
        r = enable_fanout.analyze(module(cells, outputs=[("o", 20)]))
        self.assertEqual(r["enable_drivers"][0], (3, "g/X"))
        # the nand reaches no enable pin, so it is not an enable driver
        self.assertNotIn("other/Y", [name for _, name in r["enable_drivers"]])

    def test_a_flop_ends_the_path(self):
        # the stall inputs reach the first flop's enable only; the second is
        # enabled by the first flop's output, which is not a stall path
        cells = {"g": cell("and2_1", A=2, B=3, X=10),
                 "f0": cell("edfxtp_1", CLK=1, D="0", DE=10, Q=30),
                 "f1": cell("edfxtp_1", CLK=1, D="0", DE=30, Q=31)}
        r = enable_fanout.analyze(module(cells))
        self.assertEqual((r["enable_pins"], r["enable_pins_reached"]), (2, 1))
        self.assertEqual([name for _, name in r["enable_drivers"]], ["g/X", "in_valid", "out_ready"])
        self.assertIn((1, "f0/Q"), r["all_drivers_into_enable_pins"])

    def test_a_cell_without_directions_is_refused(self):
        cells = {"g": {"type": "mystery", "connections": {"A": [2], "X": [10]}}}
        with self.assertRaisesRegex(ValueError, "no pin directions"):
            enable_fanout.analyze(module(cells))

    def test_an_unknown_stall_input_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no top-level input port 'stall'"):
            enable_fanout.analyze(module({}), sources=("stall",))


class Bound(unittest.TestCase):
    def run_main(self, cells, *args):
        out = io.StringIO()
        with mock.patch.object(enable_fanout, "flatten", return_value=module(cells)), \
                contextlib.redirect_stdout(out):
            rc = enable_fanout.main(["netlist.v", "--liberty", "cells.lib", *args])
        return rc, out.getvalue()

    def test_exit_status_follows_the_bound(self):
        cells = {"g": cell("and2_1", A=2, B=3, X=10), **flops(33, 10)}
        rc, text = self.run_main(cells, "--bound", "33")
        self.assertEqual(rc, 0, text)
        self.assertIn("largest enable-driver fanout\t33\tg/X", text)
        self.assertIn("bound 33\tmet", text)
        rc, text = self.run_main(cells, "--bound", "32")
        self.assertEqual(rc, 1, text)
        self.assertIn("bound 32\tEXCEEDED", text)

    def test_an_enable_pin_the_stall_inputs_miss_fails_the_bound(self):
        # a bound on the drivers found says nothing about a flop they miss
        cells = {"g": cell("and2_1", A=2, B=3, X=10), **flops(2, 10),
                 "free": cell("edfxtp_1", CLK=1, D="0", DE=1, Q=40)}
        rc, text = self.run_main(cells, "--bound", "32")
        self.assertEqual(rc, 1, text)
        self.assertIn("enable pins the stall inputs reach\t2", text)

    def test_tied_and_open_enable_pins_fail_the_bound(self):
        for bits in (["0"], ["1"], ["x"], ["z"], []):
            with self.subTest(bits=bits):
                cells = flops(2, 2)
                cells["f1"]["connections"]["DE"] = bits
                rc, text = self.run_main(cells, "--bound", "32")
                self.assertEqual(rc, 1, text)
                self.assertIn("enable pins (DE)\t2", text)
                self.assertIn("enable pins the stall inputs reach\t1", text)
                self.assertIn("largest enable-driver fanout\t1\tin_valid", text)

    def test_feedback_muxes_without_enable_pins_cannot_meet_a_bound(self):
        cells = {}
        for i in range(33):
            cells["m%d" % i] = cell("mux2_1", S=2, A0=100 + i, A1=3, X=200 + i)
            cells["f%d" % i] = cell("dfxtp_1", CLK=1, D=200 + i, Q=100 + i)
        rc, text = self.run_main(cells, "--bound", "32")
        self.assertEqual(rc, 1, text)
        self.assertIn("no DE pins", text)
        self.assertEqual(self.run_main(cells)[0], 0)


if __name__ == "__main__":
    unittest.main()

# SPDX-License-Identifier: Apache-2.0
"""Generator tests (unittest; also collected by pytest).

Run from the repo root: python3 -m unittest rtl.gen.tests.test_gen
Icarus/Yosys/Verilator steps are skipped, with a reason, when the tool is
not on PATH.
"""
import contextlib
import glob
import importlib.util
import io
import os
import shutil
import subprocess
import tempfile
import unittest

from rtl.gen import params as P
from rtl.gen.check import regen_difference
from rtl.gen.emit import generate, write_rtl

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

BASE = dict(
    size=256, architecture="r22sdf", direction="forward", input_width=16,
    output_width=16, stage_widths="17,18,19,20,21,22,23,24", twiddle_width=16,
    complex_mult="3mult", rounding="convergent", output_order="natural",
    pipeline=1, stall=1)
WIDTHS = {4: "17,18", 16: "17,18,19,20", 64: "17,18,19,20,21,22",
          256: BASE["stage_widths"]}


def text(**over):
    d = dict(BASE)
    d.update(over)
    if "size" in over and "stage_widths" not in over and d["size"] in WIDTHS:
        d["stage_widths"] = WIDTHS[d["size"]]
    return "".join("%s=%s\n" % kv for kv in d.items())


def gen(**over):
    return generate(dict(P.parse_params(text(**over)), _sha256="0" * 64))


def put(path, body):
    with open(path, "w", newline="") as f:
        f.write(body)


def have(tool):
    return shutil.which(tool) is not None


class Determinism(unittest.TestCase):
    def test_regen_twice_byte_identical(self):
        with tempfile.TemporaryDirectory() as d:
            pf = os.path.join(d, "p.params")
            put(pf, text())
            outs = []
            for n in ("a", "b"):
                p = P.load_params(pf)
                write_rtl(p, os.path.join(d, n))
                outs.append(os.path.join(d, n))
            fa, fb = (sorted(os.listdir(o)) for o in outs)
            self.assertEqual(fa, fb)
            for f in fa:
                with open(os.path.join(outs[0], f), "rb") as fa_, \
                        open(os.path.join(outs[1], f), "rb") as fb_:
                    self.assertEqual(fa_.read(), fb_.read())

    def test_committed_rtl_matches_fresh_regen(self):
        p = P.load_params(os.path.join(ROOT, "rtl/params/fft256.params"))
        gdir = os.path.join(ROOT, "rtl/generated")
        self.assertIsNone(regen_difference(p, gdir))


class Header(unittest.TestCase):
    def test_spdx_first_line_every_file(self):
        for size in (4, 16, 64, 256):
            for order in ("natural", "bitrev"):
                for name, body in gen(size=size, output_order=order).items():
                    self.assertEqual(body.splitlines()[0],
                                     "// SPDX-License-Identifier: Apache-2.0", name)
                    self.assertNotIn("\r", body)


class Variations(unittest.TestCase):
    def test_rounding_differs(self):
        a, b = gen(rounding="convergent"), gen(rounding="truncate")
        self.assertNotEqual(a["fft256.v"], b["fft256.v"])

    def test_output_order_differs(self):
        a, b = gen(output_order="natural"), gen(output_order="bitrev")
        self.assertIn("fft_reorder.v", a)
        self.assertNotIn("fft_reorder.v", b)
        self.assertNotEqual(a["fft256.v"], b["fft256.v"])

    def test_mult_and_stall(self):
        self.assertNotEqual(gen(complex_mult="3mult")["fft256.v"],
                            gen(complex_mult="4mult")["fft256.v"])
        self.assertIn("input en", gen(stall=1)["fft256.v"])
        self.assertNotIn("input en", gen(stall=0)["fft256.v"])


class Pipeline2(unittest.TestCase):
    """pipeline=2 (issue #286): every multiplier registers its operands (the
    twiddle ROM's output and the sample it multiplies) and its products."""

    def test_only_the_multiplier_text_changes(self):
        one, two = gen(pipeline=1), gen(pipeline=2)
        for name in ("fft_rnd.v", "fft_sdf_stage.v", "fft_twrom.v", "fft_reorder.v"):
            self.assertEqual(one[name], two[name], name)
        self.assertNotEqual(one["fft_cmul.v"], two["fft_cmul.v"])
        self.assertNotEqual(one["fft256.v"], two["fft256.v"])
        self.assertIn("k1 = w_re * sa;", one["fft_cmul.v"])
        self.assertIn("k1 <= wr * sa;", two["fft_cmul.v"])
        self.assertEqual(two["fft256.v"].count(".PIPE(1)"), 11)

    def test_three_register_stages_in_every_multiplier_text(self):
        # The text carries both schedules: the operand register stage, a
        # product register stage per schedule and the output register are
        # four enabled register blocks, against the output register alone
        # (one) at pipeline 0 and 1, in both module texts (a stage B feeding
        # a multiplier passes OW).
        stage = "always @(posedge clk) if (en) begin"
        for mult, product in (("3mult", "k1 <= wr * sa;"), ("4mult", "m1 <= ar * wr;")):
            for widths, reduction in ((BASE["stage_widths"], "localparam S = TW - 2;"),
                                      ("17,17,18,18,19,19,20,20", "localparam S = TW - 2 + W - OW;")):
                with self.subTest(complex_mult=mult, stage_widths=widths):
                    two = gen(pipeline=2, complex_mult=mult, stage_widths=widths)["fft_cmul.v"]
                    one = gen(complex_mult=mult, stage_widths=widths)["fft_cmul.v"]
                    self.assertIn(product, two)
                    self.assertIn(reduction, two)
                    self.assertEqual((two.count(stage), one.count(stage)), (4, 1))

    def test_size_without_a_multiplier_is_unchanged(self):
        for pipeline in (2, 3):
            self.assertEqual(gen(size=4, pipeline=1)["fft4.v"], gen(size=4, pipeline=pipeline)["fft4.v"])

    def test_stage_timing_follows_the_register_latency(self):
        """Every stage constant of the top is the arrival time, in enabled
        clocks, of the sample it clocks: the delay lines, the stage
        registers and the multipliers a sample has passed."""
        delays = (128, 64, 32, 16, 8, 4, 2, 1)
        first_output = {(1, "natural"): 523, (2, "natural"): 529, (3, "natural"): 532,
                        (1, "bitrev"): 267, (2, "bitrev"): 273, (3, "bitrev"): 276}
        for order in ("natural", "bitrev"):
            for pipeline, mreg in enumerate((0, 1, 3, 4)):
                sreg = 1 if pipeline else 0
                t, arrival = 0, {}
                for i, d in enumerate(delays):
                    arrival["idx%d" % i] = t
                    t += d + sreg
                    if i % 2 == 1 and i < len(delays) - 1:
                        arrival["midx%d" % i] = t
                        t += mreg
                with self.subTest(order=order, pipeline=pipeline):
                    top = gen(pipeline=pipeline, output_order=order)["fft256.v"]
                    for name, value in arrival.items():
                        self.assertRegex(top, r"\b%s = cnt\[7:0\] - \d+'d%d;" % (name, value % 256))
                    if order == "natural":
                        self.assertRegex(top, r"\bcw = cnt\[8:0\] - \d+'d%d;" % (t % 512))
                    # out_valid is set on the clock after the last sample of
                    # the first output frame has been written (natural order)
                    # or rounded (bit-reversed order)
                    valid_at = t + (256 if order == "natural" else 0)
                    self.assertIn("if (cnt == 10'd%d) out_valid <= 1'b1;" % valid_at, top)
                    if (pipeline, order) in first_output:
                        self.assertEqual(valid_at + 1, first_output[pipeline, order])


class Invalid(unittest.TestCase):
    def rejects(self, key, **over):
        with self.assertRaises(P.ParamError) as c:
            P.parse_params(text(**over))
        self.assertIn(key, str(c.exception))

    def test_bad_size(self):
        self.rejects("size", size=8, stage_widths="17,18,19")
        self.rejects("size", size=32, stage_widths="17,18,19,20,21")
        self.rejects("size", size=100)

    def test_bad_list_length(self):
        self.rejects("stage_widths", stage_widths="17,18,19")

    def test_bad_values(self):
        self.rejects("rounding", rounding="floor")
        self.rejects("direction", direction="inverse")
        self.rejects("output_width", output_width=30)
        self.rejects("stage_widths", stage_widths="17,16,19,20,21,22,23,24")
        self.rejects("stage_widths", stage_widths="17,18,19,20,21,22,23,33")
        self.rejects("pipeline", pipeline=4)
        self.rejects("stall", stall=2)

    def test_unknown_missing_duplicate(self):
        with self.assertRaises(P.ParamError) as c:
            P.parse_params(text() + "bogus=1\n")
        self.assertIn("bogus", str(c.exception))
        with self.assertRaises(P.ParamError) as c:
            P.parse_params("size=256\n")
        self.assertIn("architecture", str(c.exception))
        with self.assertRaises(P.ParamError) as c:
            P.parse_params(text() + "size=64\n")
        self.assertIn("size", str(c.exception))


def flow_tools():
    # Loaded by path, not `import verification.flow_tools`: gen-unit-negctl
    # runs one Determinism test with PYTHONPATH pointing at a copied rtl/
    # tree with no repo root beside it, so a module-level package import
    # would fail there.
    path = os.path.join(ROOT, "verification", "flow_tools.py")
    spec = importlib.util.spec_from_file_location("flow_tools", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ToolchainPins(unittest.TestCase):
    # A generator test module is an imperfect home for this toolchain
    # invariant, kept here because gen-unit already runs in CI and a new
    # verification/ test file would force an item-9 supersession (#185).

    def test_every_pinned_tool_has_a_probe(self):
        ft = flow_tools()
        self.assertEqual({k for k in ft.PINS if k != "pdk"},
                         set(ft._PROBES))

    def test_check_names_and_rejects_an_unprobed_pin(self):
        ft = flow_tools()
        ft.PINS = dict(ft.PINS, dummy_tool="1.0")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                ft.check()
        self.assertEqual(caught.exception.code, 1)
        self.assertIn("no version probe for pinned tool(s): dummy_tool",
                      err.getvalue())


def tool_run(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


@unittest.skipUnless(have("iverilog") and have("yosys"), "iverilog/yosys not on PATH")
class ToolAcceptance(unittest.TestCase):
    def check(self, **over):
        top = "fft%d" % over.get("size", 256)
        with tempfile.TemporaryDirectory() as d:
            for name, body in gen(**over).items():
                put(os.path.join(d, name), body)
            rc, out = tool_run(["iverilog", "-g2005", "-s", top, "-o",
                                os.path.join(d, "x.vvp")] + sorted(glob.glob(d + "/*.v")), d)
            self.assertEqual(rc, 0, out)
            rc, out = tool_run(["yosys", "-q", "-p", "read_verilog %s/*.v; "
                                "hierarchy -check -top %s" % (d, top)], d)
            self.assertEqual(rc, 0, out)

    def test_sizes(self):
        for size in (4, 16, 64, 256):
            for order in ("natural", "bitrev"):
                with self.subTest(size=size, order=order):
                    self.check(size=size, output_order=order)

    def test_variants(self):
        self.check(complex_mult="4mult", rounding="truncate", pipeline=0, stall=0)

    def test_registered_multipliers(self):
        for size in (4, 16, 64, 256):
            for order in ("natural", "bitrev"):
                for pipeline in (2, 3):
                    with self.subTest(size=size, order=order, pipeline=pipeline):
                        self.check(size=size, output_order=order, pipeline=pipeline)
        for pipeline in (2, 3):
            self.check(pipeline=pipeline, complex_mult="4mult")
            self.check(pipeline=pipeline, stage_widths="17,17,18,18,19,19,20,20",
                       rounding="truncate", stall=0)


@unittest.skipUnless(have("verilator"), "verilator not on PATH")
class Lint(unittest.TestCase):
    def test_registered_multipliers_under_the_committed_waivers(self):
        # verification/lint_waivers.vlt is scoped to *rtl/generated/*, so the
        # fresh tree is written at that path; -Wall stays on for everything else
        with tempfile.TemporaryDirectory() as d:
            rtl = os.path.join(d, "rtl", "generated")
            os.makedirs(rtl)
            for pipeline, mult in ((2, "4mult"), (3, "3mult"), (3, "4mult")):
                with self.subTest(pipeline=pipeline, complex_mult=mult):
                    for name, body in gen(pipeline=pipeline, complex_mult=mult).items():
                        put(os.path.join(rtl, name), body)
                    rc, out = tool_run(
                        ["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME",
                         "--top-module", "fft256",
                         os.path.join(ROOT, "verification", "lint_waivers.vlt")]
                        + sorted(glob.glob(rtl + "/*.v")), d)
                    self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main()

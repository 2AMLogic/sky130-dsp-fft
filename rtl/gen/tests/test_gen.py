# SPDX-License-Identifier: Apache-2.0
"""Generator tests (unittest; also collected by pytest).

Run from the repo root: python3 -m unittest rtl.gen.tests.test_gen
Icarus/Yosys/Verilator steps are skipped, with a reason, when the tool is
not on PATH.
"""
import contextlib
import glob
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from rtl.gen import params as P
from rtl.gen.check import regen_difference
from rtl.gen.emit import GROUP, generate, write_rtl
from rtl.gen.tests.record_baseline import bodies, file_hashes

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


class Baseline(unittest.TestCase):
    """The emission against recorded per-file hashes (record_baseline.py):
    every parameter file of rtl/params with `pipeline` overridden to 0..4
    and `stall` as committed (1) and overridden to 0.

    baseline_505aad8.json was recorded with the generator at 505aad8, the
    commit before the enable distribution of issue #374; on the settings
    c892f98 had (pipeline 0 to 3) that emission is the c892f98 one the
    earlier form of this test pinned. Issue #374 changes three files of a
    core with a stall port and nothing else:

      stall=0  every file is byte-identical to 505aad8;
      stall=1  fft_sdf_stage.v changes, fft_cmul.v changes where it has a
               register in use (pipeline 1 to 4) and fft_enreg.v is new;
               the top, fft_rnd.v, fft_twrom.v and fft_reorder.v are
               byte-identical to 505aad8.

    baseline_issue374.json holds the hashes of the changed files, so a later
    edit to them is caught as well. A deliberate change to the emission or
    to one of the parameter files has to replace the recorded hashes."""

    CHANGED = {"fft_cmul.v", "fft_enreg.v", "fft_sdf_stage.v"}

    def load(self, name):
        with open(os.path.join(os.path.dirname(__file__), name)) as f:
            return json.load(f)

    def test_emission_matches_the_recorded_hashes(self):
        before = self.load("baseline_505aad8.json")
        after = self.load("baseline_issue374.json")
        texts = bodies(os.path.join(ROOT, "rtl", "params"))
        self.assertEqual(len(before), 90)
        self.assertEqual(set(after), {k for k in before if k.endswith(" stall=1")})
        for key, want in before.items():
            got = file_hashes(texts[key])
            changed = {n for n in set(got) | set(want) if got.get(n) != want.get(n)}
            with self.subTest(key):
                if key.endswith(" stall=0"):
                    self.assertEqual(changed, set())
                    continue
                self.assertEqual({n: got[n] for n in changed}, after[key])
                expect = set(self.CHANGED)
                if " pipeline=0 " in key:
                    expect.discard("fft_cmul.v")
                if not any(n.startswith("fft_cmul") for n in got):
                    expect.discard("fft_cmul.v")
                self.assertEqual(changed, expect)


# Delay-line length of each radix-2 stage of the 256-point core.
DELAYS = (128, 64, 32, 16, 8, 4, 2, 1)


def arrival_times(pipeline):
    """Arrival time, in enabled clocks, at every stage (idx<i>) and twiddle
    multiplier (midx<i>) of the 256-point core, and at its output."""
    mreg = (0, 1, 3, 4, 4)[pipeline]
    sreg = 1 if pipeline else 0
    t, arrival = 0, {}
    for i, d in enumerate(DELAYS):
        arrival["idx%d" % i] = t
        t += d + sreg
        if i % 2 == 1 and i < len(DELAYS) - 1:
            arrival["midx%d" % i] = t
            t += mreg
    return arrival, t


# Every clock edge from the first reset edge on, each registered control is
# compared with the decode of the testbench's own sample count. en is random,
# held low right after each reset, and a second reset lands mid-run with en
# low.
CONTROL_TB = """
module tb;
  reg clk = 0, rst = 1, en = 0;
  wire signed [15:0] orr, oi; wire v;
  fft256 dut(.clk(clk), .rst(rst), .en(en), .in_re(16'sd0), .in_im(16'sd0),
             .out_re(orr), .out_im(oi), .out_valid(v));
  integer n, count, checked, bad, seed;
  reg [7:0] d;
  always #5 clk = ~clk;
  task step(input r, input e);
    begin
      @(negedge clk); rst = r; en = e;
      @(posedge clk); #1;
      if (r) count = 0; else if (e) count = count + 1;
%(checks)s
      checked = checked + 1;
    end
  endtask
  initial begin
    count = 0; checked = 0; bad = 0; seed = 1;
    for (n = 0; n < 3; n = n + 1) step(1, 0);
    for (n = 0; n < 5; n = n + 1) step(0, 0);
    for (n = 0; n < 1500; n = n + 1) step(0, ($random(seed) & 3) != 0);
    step(1, 0);
    for (n = 0; n < 5; n = n + 1) step(0, 0);
    for (n = 0; n < 600; n = n + 1) step(0, 1);
    $display("checked %%0d mismatches %%0d", checked, bad);
    $finish;
  end
endmodule
"""


def control_checks():
    """(register, stage instance, port, arrival time, counter bit) of every
    registered stage control."""
    arrival, _ = arrival_times(4)
    out = []
    for i in range(len(DELAYS)):
        lgd = len(DELAYS) - 1 - i
        out.append(("ph%d" % i, "u_s%d" % i, "phase", arrival["idx%d" % i], lgd))
        if i % 2:
            out.append(("hf%d" % i, "u_s%d" % i, "half", arrival["idx%d" % i], lgd + 1))
    return out


@unittest.skipUnless(have("iverilog"), "iverilog not on PATH")
class RegisteredControls(unittest.TestCase):
    """pipeline=4 (issue #321). A wrong reset value can be invisible at the
    outputs (it may only steer pre-fill data), so it is checked here."""

    def mismatches(self, files):
        checks = "".join(
            "      d = count - %d;\n"
            "      if (dut.u_s%s.%s !== d[%d]) bad = bad + 1;\n"
            % (t, stage[3:], port, bit)
            for _, stage, port, t, bit in control_checks())
        with tempfile.TemporaryDirectory() as d:
            for name, body in files.items():
                put(os.path.join(d, name), body)
            put(os.path.join(d, "tb.v"), CONTROL_TB % {"checks": checks})
            rc, out = tool_run(["iverilog", "-g2005", "-s", "tb", "-o", "t.vvp"]
                               + sorted(glob.glob(d + "/*.v")), d)
            self.assertEqual(rc, 0, out)
            rc, out = tool_run(["vvp", "t.vvp"], d)
            self.assertEqual(rc, 0, out)
        m = re.search(r"checked (\d+) mismatches (\d+)", out)
        self.assertIsNotNone(m, out)
        self.assertEqual(int(m.group(1)), 2114)
        return int(m.group(2))

    def test_every_control_matches_the_counter_decode_on_every_clock(self):
        self.assertEqual(len(control_checks()), 12)
        self.assertEqual(self.mismatches(gen(pipeline=4)), 0)

    def test_a_wrong_reset_value_fails(self):
        for name in ("ph0", "ph5", "hf7"):
            with self.subTest(name):
                files = gen(pipeline=4)
                files["fft256.v"], n = re.subn(
                    r"(if \(rst\) %s <= 1'b)([01])" % name,
                    lambda m: m.group(1) + str(1 - int(m.group(2))),
                    files["fft256.v"])
                self.assertEqual(n, 1)
                self.assertGreater(self.mismatches(files), 0)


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
        # stall=1 places the registers behind the enable distribution (issue
        # #374), where a registered product is the input wire of its fft_enreg
        for stall, product in ((0, "k1 <= wr * sa;"), (1, "k1_d = wr * sa;")):
            with self.subTest(stall=stall):
                one, two = gen(pipeline=1, stall=stall), gen(pipeline=2, stall=stall)
                same = ["fft_rnd.v", "fft_sdf_stage.v", "fft_twrom.v", "fft_reorder.v"]
                if stall:
                    same.append("fft_enreg.v")
                self.assertEqual(set(one), set(two))
                for name in same:
                    self.assertEqual(one[name], two[name], name)
                self.assertNotEqual(one["fft_cmul.v"], two["fft_cmul.v"])
                self.assertNotEqual(one["fft256.v"], two["fft256.v"])
                self.assertIn("k1 = w_re * sa;", one["fft_cmul.v"])
                self.assertIn(product, two["fft_cmul.v"])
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
                    two = gen(pipeline=2, complex_mult=mult, stage_widths=widths, stall=0)["fft_cmul.v"]
                    one = gen(complex_mult=mult, stage_widths=widths, stall=0)["fft_cmul.v"]
                    self.assertIn(product, two)
                    self.assertIn(reduction, two)
                    self.assertEqual((two.count(stage), one.count(stage)), (4, 1))

    def test_three_register_stages_behind_the_enable_distribution(self):
        # The same three stages with a stall port (issue #374): each register
        # is an fft_enreg on the multiplier's branch net, and no register is
        # written in the module itself.
        operands = ["u_ar", "u_ai", "u_wr", "u_wi"]
        products = ["u_k1", "u_k2", "u_k3", "u_m1", "u_m2", "u_m3", "u_m4"]
        output = ["u_o_re", "u_o_im"]
        for mult, product in (("3mult", "k1_d = wr * sa;"), ("4mult", "m1_d = ar * wr;")):
            for widths, reduction in ((BASE["stage_widths"], "localparam S = TW - 2;"),
                                      ("17,17,18,18,19,19,20,20", "localparam S = TW - 2 + W - OW;")):
                with self.subTest(complex_mult=mult, stage_widths=widths):
                    two = gen(pipeline=2, complex_mult=mult, stage_widths=widths)["fft_cmul.v"]
                    one = gen(complex_mult=mult, stage_widths=widths)["fft_cmul.v"]
                    self.assertIn(product, two)
                    self.assertIn(reduction, two)
                    self.assertEqual(enreg_instances(two), operands + products + output)
                    self.assertEqual(enreg_instances(one), output)
                    for text in (one, two):
                        self.assertNotIn("always", text)

    def test_size_without_a_multiplier_is_unchanged(self):
        for pipeline in (2, 3):
            self.assertEqual(gen(size=4, pipeline=1)["fft4.v"], gen(size=4, pipeline=pipeline)["fft4.v"])

    def test_stage_timing_follows_the_register_latency(self):
        """Every stage constant of the top is the arrival time, in enabled
        clocks, of the sample it clocks: the delay lines, the stage
        registers and the multipliers a sample has passed."""
        first_output = {(1, "natural"): 523, (2, "natural"): 529, (3, "natural"): 532,
                        (1, "bitrev"): 267, (2, "bitrev"): 273, (3, "bitrev"): 276,
                        (4, "natural"): 532, (4, "bitrev"): 276}
        for order in ("natural", "bitrev"):
            for pipeline in range(5):
                arrival, t = arrival_times(pipeline)
                with self.subTest(order=order, pipeline=pipeline):
                    top = gen(pipeline=pipeline, output_order=order)["fft256.v"]
                    for name, value in arrival.items():
                        # pipeline 4 decodes a stage's controls one count early
                        if pipeline == 4 and name.startswith("idx"):
                            name, value = name + "_next", value - 1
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


def enreg_instances(text):
    """Instance names of the fft_enreg registers of one module text, in order."""
    return re.findall(r"fft_enreg #\([^;]*?\) (\w+) \(", text)


def uncommented(text):
    return re.sub(r"//[^\n]*", "", text)


class EnableDistribution(unittest.TestCase):
    """Issue #374: with a stall port, `en` reaches a flop of a butterfly
    stage or a multiplier only through a branch inverter and a group
    inverter (fft_enreg.v), and no net of that tree drives more than GROUP
    pins. The mapped netlist is counted by timing/enable_fanout.py."""

    def test_group_size(self):
        self.assertEqual(GROUP, 32)

    def test_emitted_with_a_stall_port_only(self):
        for pipeline in range(5):
            with self.subTest(pipeline=pipeline):
                on, off = gen(pipeline=pipeline), gen(pipeline=pipeline, stall=0)
                self.assertEqual(set(on) - set(off), {"fft_enreg.v"})
                for name, body in off.items():
                    self.assertNotIn("fft_en", body, name)
                self.assertIn("(* keep_hierarchy *)\nmodule fft_eninv", on["fft_enreg.v"])

    def test_en_feeds_only_branch_inverters(self):
        # Outside comments, `en` is the port and the input of kept branch
        # inverters; every register is an fft_enreg.
        for pipeline in (1, 2, 3, 4):
            for name in ("fft_sdf_stage.v", "fft_cmul.v"):
                with self.subTest(pipeline=pipeline, name=name):
                    text = uncommented(gen(pipeline=pipeline)[name])
                    uses = re.findall(r"[^\n]*\ben\b[^\n]*", text)
                    self.assertEqual(len(uses), 2, uses)
                    self.assertIn("input clk, input en", uses[0])
                    self.assertRegex(uses[1], r"^\s*\(\* keep \*\) fft_eninv \w+ \(\.a\(en\), ")
                    self.assertNotIn("always", text)
                    self.assertNotRegex(text, r"\breg\b")
        # pipeline 0: the multiplier has no register in use and keeps its text
        self.assertEqual(gen(pipeline=0)["fft_cmul.v"], gen(pipeline=0, stall=0)["fft_cmul.v"])

    def test_multiplier_groups_fit_one_branch(self):
        # A multiplier hangs every register group on one branch net. Count
        # the groups of each schedule at the widest legal operands (a stage B
        # one growth bit over a 32-bit stage, 24-bit twiddles).
        values = dict(W=33, OW=32, TW=24)
        values["PW"] = values["W"] + values["TW"] + 2
        values["LO"] = values["PW"] // 2
        most = 0
        for pipeline in (1, 2, 3, 4):
            text = gen(pipeline=pipeline, stage_widths="17,17,18,18,19,19,20,20")["fft_cmul.v"]
            m3 = text[text.index("begin : g_m3"):text.index("end else begin : g_m4")]
            m4 = text[text.index("end else begin : g_m4"):text.index("wire signed [PW-S-1:0] r_re;")]
            shared = text.replace(m3, "").replace(m4, "")
            for schedule, body in (("3mult", m3), ("4mult", m4)):
                widths = re.findall(r"fft_enreg #\(\.N\(([^()]*)\)\)", shared + body)
                groups = sum((eval(w, {}, values) + GROUP - 1) // GROUP for w in widths)
                most = max(most, groups)
                with self.subTest(pipeline=pipeline, schedule=schedule):
                    self.assertGreaterEqual(len(widths), 2)
                    self.assertLessEqual(groups, GROUP)
        self.assertEqual(most, 22)   # 3mult at pipeline 3 and 4

    @unittest.skipUnless(have("yosys"), "yosys not on PATH")
    def test_no_tree_net_drives_more_than_a_group(self):
        # Elaborated, before mapping: fft_eninv keeps its hierarchy under
        # flatten, so each inverter is a cell. A net's load is the inverters
        # it feeds plus the flop bits it enables.
        # Branch inverters on `en`: 5 + 3 + 2 + 1 + 1 + 1 + 1 + 1 for the
        # eight stages of the 256-point core and one for each of its three
        # multipliers; 2 + 1 + 1 + 1 + 1 + 1 for the six 64-point stages at
        # pipeline 0, whose multipliers have no register in use.
        for over, branches in ((dict(), 15 + 3), (dict(pipeline=4, complex_mult="4mult"), 15 + 3),
                               (dict(size=64, pipeline=0), 7)):
            with self.subTest(**over):
                en, cells = elaborate(gen(**over), "fft%d" % over.get("size", 256))
                load, flops = {}, 0
                inverters = [c for c in cells if c["type"] == "fft_eninv"]
                for c in cells:
                    if c["type"] == "fft_eninv":
                        bit, n = c["connections"]["a"][0], 1
                    elif c["type"] in ("$dffe", "$sdffe", "$sdffce"):
                        bit, n = c["connections"]["EN"][0], len(c["connections"]["Q"])
                    else:
                        continue
                    load[bit] = load.get(bit, 0) + n
                    flops += n if c["type"] != "fft_eninv" else 0
                worst = max(load.get(c["connections"]["y"][0], 0) for c in inverters)
                self.assertEqual(worst, GROUP)
                roots = [c for c in inverters if c["connections"]["a"] == en]
                self.assertEqual(len(roots), branches)
                leaves = [c for c in inverters if c not in roots]
                gated = sum(load.get(c["connections"]["y"][0], 0) for c in leaves)
                if not over:
                    # the default: 9164 delay-line flops, 328 stage and 120
                    # multiplier output flops, all behind a group inverter
                    self.assertEqual(gated, 9612)
                    self.assertEqual(len(leaves), 312)


def elaborate(files, top):
    """The `en` port's bits and the cells of the flattened, unmapped design
    (Yosys JSON)."""
    with tempfile.TemporaryDirectory() as d:
        for name, body in files.items():
            put(os.path.join(d, name), body)
        rc, out = tool_run(["yosys", "-q", "-p",
                            "read_verilog %s/*.v; hierarchy -check -top %s; proc; flatten; "
                            "opt_clean; opt_dff; opt_clean; write_json %s/flat.json" % (d, top, d)], d)
        if rc:
            raise AssertionError(out)
        with open(os.path.join(d, "flat.json")) as f:
            module = json.load(f)["modules"][top]
        return module["ports"]["en"]["bits"], list(module["cells"].values())


@unittest.skipUnless(have("iverilog"), "iverilog not on PATH")
class StallPortEmissions(unittest.TestCase):
    """The two register texts compute the same thing: a core without a stall
    port (stall=0, registers written in the modules) and one with it held
    high (stall=1, registers behind the enable distribution) give the same
    out_valid and samples on every clock. The bit-exact benches run stall=1;
    this keeps the stall=0 text, which they no longer share, simulated."""

    TB = """
module tb;
  reg clk = 0, rst = 1;
  reg signed [15:0] ir, ii; wire signed [15:0] orr, oi; wire v;
  fft256 dut(.clk(clk), .rst(rst), %(en)s.in_re(ir), .in_im(ii),
             .out_re(orr), .out_im(oi), .out_valid(v));
  integer n, seed;
  always #5 clk = ~clk;
  initial begin
    seed = 3; ir = 0; ii = 0;
    repeat (3) @(posedge clk);
    #1 rst = 0;
    for (n = 0; n < 1100; n = n + 1) begin
      ir = $random(seed) %% 8000; ii = $random(seed) %% 8000;
      @(posedge clk); #1;
      if (v) $display("%%0d %%0d %%0d", n, orr, oi);
    end
    $finish;
  end
endmodule
"""

    def stream(self, **over):
        with tempfile.TemporaryDirectory() as d:
            for name, body in gen(**over).items():
                put(os.path.join(d, name), body)
            put(os.path.join(d, "tb.v"), self.TB % {"en": ".en(1'b1), " if over["stall"] else ""})
            rc, out = tool_run(["iverilog", "-g2005", "-s", "tb", "-o", "t.vvp"]
                               + sorted(glob.glob(d + "/*.v")), d)
            self.assertEqual(rc, 0, out)
            rc, out = tool_run(["vvp", "t.vvp"], d)
            self.assertEqual(rc, 0, out)
        # one line per clock with out_valid high: clock, out_re, out_im
        # (a value with unknown bits is kept, and fails the test below)
        return [line for line in out.splitlines() if re.match(r"^\d+ \S+ \S+$", line)]

    def test_same_stream_with_and_without_the_stall_port(self):
        first = {1: 523, 2: 529, 3: 532, 4: 532}
        for over in (dict(pipeline=1), dict(pipeline=2, complex_mult="4mult"),
                     dict(pipeline=3, stage_widths="17,17,18,18,19,19,20,20"), dict(pipeline=4)):
            with self.subTest(**over):
                tree, plain = self.stream(stall=1, **over), self.stream(stall=0, **over)
                self.assertEqual(tree, plain)
                # out_valid from the documented clock on, every sample known
                self.assertEqual(len(tree), 1100 - (first[over["pipeline"]] - 1))
                self.assertEqual(tree[0].split()[0], str(first[over["pipeline"]] - 1))
                for line in tree:
                    self.assertRegex(line, r"^\d+ -?\d+ -?\d+$")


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
        self.rejects("pipeline", pipeline=5)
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
                for pipeline in (2, 3, 4):
                    with self.subTest(size=size, order=order, pipeline=pipeline):
                        self.check(size=size, output_order=order, pipeline=pipeline)
        for pipeline in (2, 3, 4):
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
            for pipeline, mult in ((2, "4mult"), (3, "3mult"), (3, "4mult"),
                                   (4, "3mult")):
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

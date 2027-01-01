"""Bit-exact check of the generated FFT against the fixed-point model (issue #90).

For each configuration below: generate the RTL into a temp dir
(rtl/gen/emit.py), drive it in Icarus with a streaming stimulus and compare
every captured output component against sim/fixedpoint_model.py for the same
parameter file -- exact equality, no tolerance, no permutation, no rescale
(the model's run() returns RTL stream order for both output_order settings).

Grades the six configurations the generator's loose-tolerance smoke test
covered before #90 removed it: sizes 4/16/64/256, natural/bitrev,
pipeline 0/1, with the stimulus shape (4 frames fed, first 2 graded,
random.Random(7)) inherited from it -- plus, since issue #162, the two
equal-width growth schedules it was first reported on ("0002 reference
point" and "half bit/stage" from measurements/schedule-sweep.json), whose
stage-width transitions drop a growth bit mid-pipeline. Six configurations
each cover pipelines 2, 3 and 4 (issues #286, #288 and #321), including the ruled
schedule in both output orders, the smallest size with a multiplier,
half bit/stage (its multipliers absorb a
stage drop, so their single combined rounding must survive the product
registers) and 4mult. A directed stimulus (run_directed) stresses the
reduction with near-limit and tie values at pipelines 1 to 4,
and a standalone multiplier check (run_cmul_unit) pins the single combined
rounding of twiddle fraction plus stage drop against two successive
rounds. Run through `make gen-exact`. Exits non-zero on any mismatch,
naming the configuration, frame and bin.
Environment: GEN_EXACT_PERTURB=<i> flips the LSB of one captured output
component per configuration (negative control, used by gen-exact-negctl).
Environment: GEN_EXACT_MUTANT=early_decode (pipeline=4 only) decodes stage
5's registered controls one count earlier still (negative control, used by
gen-exact-negctl).
Environment: GEN_EXACT_ROWS=<file> (e.g. measurements/schedule-sweep.json)
replaces the built-in list with every schedule row recorded in the file's
first record (256-point, natural, pipeline 1) -- the issue #162 acceptance
sweep; nothing in CI sets it.
Environment: GEN_EXACT_PARAMS=<file> (issue #160) restricts the run to the
single (256, natural) configuration and takes every parameter -- size,
widths, output order, pipeline -- from that parameter file instead of
BASE/STAGE_WIDTHS: the decision-0006 candidate check, whose clean and
perturbed runs are recorded in measurements/fft256-candidate.json, and the
pipeline=2 check on rtl/params/fft256.pipeline2.params.
GEN_EXACT_ROWS and GEN_EXACT_PARAMS are mutually exclusive.
With GEN_EXACT_PARAMS only (issue #322):
GEN_EXACT_MODEL_OUTPUT_WIDTH=<w> computes the expected output at output
width w instead of the file's (negative control: the run must mismatch);
GEN_EXACT_RECORD=<json> streams every sim/vectors.py set (100 frames each)
instead of the random frames and appends a pass-or-fail record.
"""

import hashlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from rtl.gen import params as gen_params
from rtl.gen.emit import generate
from sim import fixedpoint_model, records, vectors
from sim.fixedpoint_model import round_shift

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

MISMATCH_TEXT = "generated RTL output differs from bit-accurate model"
# Stands for an output component with unknown bits, kept only in a mutant run.
# No model value can equal it.
UNKNOWN = -(1 << 62)

# Same configurations the removed generator smoke test exercised, plus the
# two equal-width schedules issue #162 reported (each drops growth bits:
# the 0002 reference point on its stage A's, half bit/stage on its stage
# B's including the final stage), plus pipelines 2 and 3. Entries are
# (size, output_order, pipeline, stage_widths, twiddle_width, parameter
# overrides); None takes STAGE_WIDTHS[size] and BASE, so the module globals
# stay a live override for callers.
CONFIGS = ((16, "natural", 1, None, None, {}), (16, "bitrev", 0, None, None, {}),
           (64, "natural", 1, None, None, {}), (256, "natural", 1, None, None, {}),
           (256, "bitrev", 1, None, None, {}), (4, "natural", 1, None, None, {}),
           (256, "natural", 1, "17,18,18,19,19,20,20,21", 16, {}),
           (256, "natural", 1, "17,17,18,18,19,19,20,20", 16, {}))
for pipeline in (2, 3, 4):
    CONFIGS += ((256, "natural", pipeline, None, None, {}),
                (256, "bitrev", pipeline, None, None, {}),
                (16, "natural", pipeline, None, None, {}),
                (64, "bitrev", pipeline, None, None, {}),
                (256, "natural", pipeline, "17,17,18,18,19,19,20,20", 16, {}),
                (256, "natural", pipeline, None, None, {"complex_mult": "4mult"}))
STAGE_WIDTHS = {4: "17,18", 16: "17,18,19,20", 64: "17,18,19,20,21,22",
                256: "17,18,19,20,21,22,23,24"}
BASE = dict(size=256, architecture="r22sdf", direction="forward",
            input_width=16, output_width=16,
            stage_widths="17,18,19,20,21,22,23,24", twiddle_width=16,
            complex_mult="3mult", rounding="convergent",
            output_order="natural", pipeline=1, stall=1)
# With GEN_EXACT_PARAMS set, only this configuration runs, from that file.
PARAMS_FILE = os.environ.get("GEN_EXACT_PARAMS")
MODEL_OUTPUT_WIDTH = os.environ.get("GEN_EXACT_MODEL_OUTPUT_WIDTH")
RECORD = os.environ.get("GEN_EXACT_RECORD")
MUTANT = os.environ.get("GEN_EXACT_MUTANT")
RANDOM_AMPLITUDE_16 = 8000  # random-stimulus peak at 16-bit input
NFRAMES_FED = 4     # frames streamed into the DUT
NFRAMES_GRADED = 2  # frames captured and compared

# Directed-stress configurations (issue #162): zero growth drops a bit at
# every stage boundary (first, intermediate and final drops included),
# half bit/stage drops on its twiddled stage B's and the final stage.
DIRECTED = (("16,16,16,16,16,16,16,16", 16),
            ("17,17,18,18,19,19,20,20", 16))

# Streaming testbench moved out of the generator smoke test: feeds
# NFRAMES_FED frames back to back, captures the first NFRAMES_GRADED output
# frames, then drains the pipeline. +perturb=<i> flips the LSB of out_re on
# captured sample i (negative control only).
TB = """
module tb;
  reg clk = 0, rst = 1; reg en = 1;
  reg signed [%(iw)d-1:0] ir, ii; wire signed [%(ow)d-1:0] orr, oi; wire v;
  fft%(size)d dut(.clk(clk), .rst(rst), .en(en), .in_re(ir), .in_im(ii),
             .out_re(orr), .out_im(oi), .out_valid(v));
  integer f, i, a, cnt, perturb, tre, tim;
  initial begin
    if (!$value$plusargs("perturb=%%d", perturb)) perturb = -1;
    f = $fopen("in.txt", "r"); cnt = 0;
    ir = 0; ii = 0;
    repeat (3) @(posedge clk);
    #1 rst = 0;
    for (i = 0; i < %(nfeed)d; i = i + 1) begin
      a = $fscanf(f, "%%d %%d", ir, ii);
      @(posedge clk); #1;
      if (v && cnt < %(ncap)d) begin
        tre = orr; tim = oi;
        if (cnt == perturb) tre = tre ^ 1;
        $display("%%0d %%0d", tre, tim); cnt = cnt + 1;
      end
    end
    for (i = 0; i < %(ndrain)d; i = i + 1) begin
      @(posedge clk); #1;
      if (v && cnt < %(ncap)d) begin
        tre = orr; tim = oi;
        if (cnt == perturb) tre = tre ^ 1;
        $display("%%0d %%0d", tre, tim); cnt = cnt + 1;
      end
    end
    $finish;
  end
  always #5 clk = ~clk;
endmodule
"""

# Standalone multiplier bench (issue #162): drives the generated fft_cmul
# combinationally (PIPE=0) vector by vector; the expected values and the
# vector set itself are computed in Python (see run_cmul_unit).
CMUL_TB = """
module tb;
  reg signed [%(w)d-1:0] a_re, a_im;
  reg signed [%(tw)d-1:0] w_re, w_im;
  wire signed [%(ow)d-1:0] p_re, p_im;
  fft_cmul #(.W(%(w)d), .OW(%(ow)d), .TW(%(tw)d), .MULT3(%(m3)d), .PIPE(0)) dut (
      .clk(1'b0), .en(1'b1), .a_re(a_re), .a_im(a_im),
      .w_re(w_re), .w_im(w_im), .p_re(p_re), .p_im(p_im));
  initial begin
%(vecs)s
    $finish;
  end
endmodule
"""


def params_text(size, order, pipeline, widths=None, tw=None, over=None):
    d = dict(BASE)
    d.update(size=size, output_order=order, pipeline=pipeline,
             stage_widths=widths if widths is not None else STAGE_WIDTHS[size])
    if tw is not None:
        d["twiddle_width"] = tw
    d.update(over or {})
    return "".join("%s=%s\n" % kv for kv in d.items())


def run(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def run_bench(d, label, ncap, perturb=None, keep_unknown=False):
    """Compile and run a prepared Icarus bench, return its captured samples.

    `d` holds the Verilog sources and tb.v; the run must print `ncap` integer
    pairs, returned as [(re, im), ...] in output order. Exits non-zero on a
    compile or simulation failure or on a short capture, so a broken run
    never counts as a passing or "caught" one: these diagnostics never carry
    MISMATCH_TEXT, which only an arithmetic mismatch may emit. A sample with
    unknown bits is not captured, so it ends in a short capture, unless
    `keep_unknown` records it as UNKNOWN: a mutant that shifts a stage's
    phase can carry unreset delay-line contents to the output.
    """
    rc, out = run(["iverilog", "-g2005", "-s", "tb", "-o", "t.vvp"]
                  + sorted(str(p) for p in Path(d).glob("*.v")), d)
    # A port-width warning means the bench is not the DUT's width.
    if rc or "warning: Port" in out:
        sys.exit(f"iverilog failed for {label}: {out}")
    args = ["vvp", "t.vvp"] + ([f"+perturb={perturb}"]
                               if perturb is not None else [])
    rc, out = run(args, d)
    if rc:
        sys.exit(f"vvp failed for {label}: {out}")
    if keep_unknown:
        vals = [tuple(int(v) if v.lstrip("-").isdigit() else UNKNOWN
                      for v in l.split())
                for l in out.splitlines()
                if re.fullmatch(r"(-?\d+|[xXzZ]) (-?\d+|[xXzZ])", l)]
    else:
        vals = [tuple(map(int, l.split())) for l in out.splitlines()
                if l and l[0] in "-0123456789"]
    if len(vals) != ncap:
        sys.exit(f"Icarus run captured {len(vals)} of {ncap} output samples "
                 f"for {label}: {out}")
    return vals


def config_text(size, order, pipeline, widths, tw, over):
    """The parameter text of one configuration: the GEN_EXACT_PARAMS file's
    when it is set, else built from the arguments."""
    if PARAMS_FILE is not None:
        return Path(PARAMS_FILE).read_text()
    return params_text(size, order, pipeline, widths, tw, over)


def label_of(text, widths, tw, data):
    """A configuration's name in the output, read from its parameter text."""
    p = gen_params.parse_params(text)
    label = f"size={p['size']} order={p['output_order']} pipeline={p['pipeline']}"
    if p["complex_mult"] != "3mult":
        label += f" {p['complex_mult']}"
    if widths is not None:
        label += f" widths={widths} tw={tw}"
    if data is not None:
        label += " directed"
    return label


def early_decode_mutant(top):
    """The top with stage 5's next-count decode off by one (one count further
    ahead). Exits, without MISMATCH_TEXT, if there is no such decode."""
    top, n = re.subn(r"(idx5_next = cnt\[\d+:0\] - \d+'d)(\d+)",
                     lambda m: m.group(1) + str(int(m.group(2)) - 1), top)
    if n != 1:
        sys.exit("early_decode mutant needs a pipeline=4 top with stage 5")
    return top


def simulate(text, label, size, data, perturb):
    """Generate the RTL for one parameter text, simulate it in Icarus.

    Returns (model, captured) where captured is the DUT output stream as
    [(out_re, out_im), ...] in stream order. Exits non-zero on a compile or
    simulation failure or on a short capture, so a broken run never counts
    as a passing or "caught" one.
    """
    n = size
    # A stream longer than the default stimulus (a record run) is graded whole.
    ncap = len(data) if len(data) > NFRAMES_FED * n else NFRAMES_GRADED * n
    widths = gen_params.parse_params(text)
    with tempfile.TemporaryDirectory() as d:
        pf = Path(d) / "p.params"
        pf.write_text(text)
        model = fixedpoint_model.FixedPointFFT.from_file(pf)
        for name, body in generate(dict(gen_params.parse_params(text),
                                        _sha256=model.p.sha256)).items():
            if MUTANT and name == f"fft{n}.v":
                body = early_decode_mutant(body)
            (Path(d) / name).write_text(body)
        (Path(d) / "in.txt").write_text(
            "".join("%d %d\n" % (int(z.real), int(z.imag)) for z in data))
        (Path(d) / "tb.v").write_text(
            TB % dict(size=size, nfeed=len(data), ncap=ncap,
                      iw=widths["input_width"], ow=widths["output_width"],
                      ndrain=NFRAMES_FED * n))
        vals = run_bench(d, label, ncap, perturb,
                         keep_unknown=MUTANT is not None)
        if MODEL_OUTPUT_WIDTH is not None:
            wrong = Path(d) / "wrong.params"
            wrong.write_text("".join(
                f"output_width={MODEL_OUTPUT_WIDTH}\n"
                if line.startswith("output_width=") else line + "\n"
                for line in text.splitlines()))
            model = fixedpoint_model.FixedPointFFT.from_file(wrong)
    return model, vals


def run_config(size, order, pipeline, perturb, widths=None, tw=None,
               data=None, over=None):
    """One configuration: simulate and compare bit-exactly. True on mismatch.

    `data` overrides the random stimulus (the directed frames); `widths` /
    `tw` override BASE for equal-width schedules and `over` any other
    parameter (complex_mult). The captured stream is
    compared component for component against the model, so the delayed
    difference branch of every butterfly, the twiddled samples and the
    final stage pair are all graded directly.
    """
    n = size
    ncap = NFRAMES_GRADED * n
    text = config_text(size, order, pipeline, widths, tw, over)
    directed = data is not None
    if not directed:
        rng = random.Random(7)
        # Scaled with the input width: +-8000 at 16 bits.
        iw = gen_params.parse_params(text)["input_width"]
        amp = RANDOM_AMPLITUDE_16 * 2**iw // 2**16
        data = [complex(rng.randint(-amp, amp), rng.randint(-amp, amp))
                for _ in range(NFRAMES_FED * n)]
    label = label_of(text, widths, tw, data if directed else None)
    model, vals = simulate(text, label, n, data, perturb)
    frames_re = np.array([int(z.real) for z in data[:ncap]],
                         dtype=np.int64).reshape(NFRAMES_GRADED, n)
    frames_im = np.array([int(z.imag) for z in data[:ncap]],
                         dtype=np.int64).reshape(NFRAMES_GRADED, n)
    res = model.run(frames_re, frames_im)
    dut_re = np.array([v[0] for v in vals], dtype=np.int64).reshape(NFRAMES_GRADED, n)
    dut_im = np.array([v[1] for v in vals], dtype=np.int64).reshape(NFRAMES_GRADED, n)
    # No permutation, no rescale: run() returns RTL stream order for both
    # output_order settings, so the captured stream is compared directly.
    bad = np.nonzero((dut_re.reshape(-1) != res.re.reshape(-1))
                     | (dut_im.reshape(-1) != res.im.reshape(-1)))[0]
    if len(bad):
        i = int(bad[0])
        fr, k = divmod(i, n)
        if MUTANT:
            unknown = (dut_re == UNKNOWN) | (dut_im == UNKNOWN)
            numeric = ~unknown.reshape(-1)[bad]
            # the control must rest on wrong numbers, not on unknowns alone
            if not numeric.any():
                sys.exit(f"mutant produced only unknown samples for {label}")
            print(f"mutant: {int(numeric.sum())} samples differ numerically, "
                  f"{int(unknown.sum())} carry unknown bits", file=sys.stderr)
        print(f"{MISMATCH_TEXT}: {label}: {len(bad)} of {ncap} samples differ; "
              f"first at index {i} (frame {fr}, bin {k}): "
              f"dut=({dut_re[fr, k]},{dut_im[fr, k]}) "
              f"model=({res.re[fr, k]},{res.im[fr, k]})", file=sys.stderr)
        return True
    print(f"{label}: {ncap} samples bit-exact vs the model "
          f"(total_shift={res.total_shift})")
    return False


# Directed stress frames for the mid-pipeline reduction (issue #162). The
# residue lists below make the first-stage butterfly outputs cover, on both
# components: sums at the extreme of the input range (65534 and -65536 --
# results that would wrap if the growth bit were narrowed away before
# rounding), and odd sums of every convergent-tie parity and sign at a
# drop-of-one boundary (5 -> 2 even/positive keeps, 7 -> 4 odd/positive
# rounds up, -3 -> -2 even/negative keeps, -1 -> 0 odd/negative rounds up).
# run_directed asserts those properties hold of the frames it feeds.
_DA = [32767, -32768, 32767, -32768, 1, -1, 3, -5,
       32767, -32768, 32767, -32768, 5, -7, -7, 9]
_DB = [32767, -32768, -32768, 32767, 1, -1, 2, 6,
       32767, -32768, 32767, -32768, 2, 4, 3, -5]


def directed_data(n):
    """NFRAMES_FED frames of the directed pattern; frames rotate the
    residues so repeated runs are not four copies of one frame."""
    frames = []
    for f in range(NFRAMES_FED):
        frame = []
        for j in range(n):
            k = (j + 4 * f) % 16
            re = _DA[k] if j < n // 2 else _DB[k]
            im = _DA[(k + 8) % 16] if j < n // 2 else _DB[(k + 8) % 16]
            frame.append(complex(re, im))
        frames.extend(frame)
    return frames


def _assert_directed_properties(data, n):
    """Pin the stress properties the directed frames exist for: butterfly
    outputs past the 16-bit range on both components, and odd values of
    every convergent-tie parity and sign at a drop-of-one boundary."""
    for getter, name in ((lambda z: int(z.real), "re"),
                         (lambda z: int(z.imag), "im")):
        wide = [getter(data[j]) + getter(data[j + n // 2]) for j in range(n // 2)]
        assert max(wide) >= 65534 and min(wide) <= -65536, \
            f"directed {name} frames lost their beyond-16-bit results"
        for want_q_odd, want_pos in ((False, True), (True, True),
                                     (False, False), (True, False)):
            hit = any(v % 2 == 1
                      and (v >> 1) % 2 == (1 if want_q_odd else 0)
                      and (v > 0) == want_pos for v in wide)
            assert hit, (f"directed {name} frames lost the "
                         f"{'odd' if want_q_odd else 'even'}-quotient "
                         f"{'positive' if want_pos else 'negative'} tie")


def run_directed(perturb):
    """Directed stress of the mid-pipeline reduction: the crafted frames
    through the same generate / Icarus / compare path as the random ones, at
    each registered pipeline depth. True on mismatch."""
    n = 256
    data = directed_data(n)
    _assert_directed_properties(data, n)
    failed = False
    for pipeline in (1, 2, 3, 4):
        for widths, tw in DIRECTED:
            failed |= run_config(n, "natural", pipeline,
                                 None if perturb is None
                                 else perturb % (NFRAMES_GRADED * n),
                                 widths, tw, data=data)
    return failed


def _wrap(v, width):
    """Two's-complement wrap to `width` bits, like the model's _check and
    the RTL's bit-slice."""
    return ((v + (1 << (width - 1))) % (1 << width)) - (1 << (width - 1))


def _cmul_expect(a_re, a_im, w_re, w_im, ow, s):
    """Model arithmetic for one multiplier vector: the exact complex
    product, one convergent rounding by s, wrapped to ow bits."""
    out = []
    for acc in (a_re * w_re - a_im * w_im, a_re * w_im + a_im * w_re):
        v = int(round_shift(np.array([acc], dtype=np.int64), s, "convergent")[0])
        out.append(_wrap(v, ow))
    return out


def run_cmul_unit():
    """Standalone check of the reduction-capable fft_cmul the equal-width
    schedules emit (issue #162): the butterfly result stays wide and the
    multiplier performs ONE combined convergent rounding of the twiddle
    fraction plus the stage drop. Fails (exits) on any mismatch with the
    model arithmetic, and first proves the vector set distinguishes that
    single rounding from two successive rounds (drop first, then twiddle
    fraction), so a double-rounding emitter cannot pass silently.
    """
    w, ow, tw = 18, 17, 16
    s = tw - 2 + w - ow  # 15: one drop bit folded into the twiddle fraction
    vectors = []
    # Distinguishing products: P = t*2^15 + 2^14 + 1 with t even rounds up
    # to t+1 in one step, but the +1 dropped first makes the intermediate
    # tie round back down to t. Solved per twiddle so the product lands
    # exactly there (the congruence is on P, so both twiddle signs take the
    # same target); w = 11585 is the TW=16 rounded cos(pi/4) table entry.
    for twiddle in (11585, -11585):
        target = (1 << 14) + 1
        a = (target * pow(twiddle, -1, 1 << 16)) % (1 << 16)
        vectors.append((a, 0, twiddle, 0))
        vectors.append((0, a, 0, twiddle))
    # Convergent ties on the combined boundary (exact half, both parities
    # of the kept bit) and near-limit operands rounded at full width.
    for t, wv in ((2, 5), (1, 3)):
        vectors.append((((2 * t + 1) << 14) // wv, 0, wv, 0))
    vectors.append(((1 << 17) - 1, -(1 << 17), 11585, -11585))
    vectors.append((-(1 << 17), (1 << 17) - 1, -11585, 11585))
    cos, sin = fixedpoint_model.twiddle_table(64, tw)
    for k in (1, 5, 9, 13):
        vectors.append((131071 - 300 * k, -131072 + 271 * k,
                        int(cos[k]), -int(sin[k])))
    for i, (ar, ai, wr, wi) in enumerate(vectors):
        single = _cmul_expect(ar, ai, wr, wi, ow, s)
        double_re = int(round_shift(np.array([round_shift(np.array(
            [ar * wr - ai * wi], dtype=np.int64), w - ow, "convergent")[0]],
            dtype=np.int64), tw - 2, "convergent")[0])
        if single[0] != _wrap(double_re, ow):
            break
    else:
        sys.exit("cmul unit check is vacuous: no vector distinguishes one "
                 "combined rounding from two successive rounds")
    with tempfile.TemporaryDirectory() as d:
        # half bit/stage emits the reduction-capable fft_cmul (a stage B
        # with a drop feeds every multiplier instance's shared module text)
        text = params_text(256, "natural", 1, "17,17,18,18,19,19,20,20", 16)
        files = generate(dict(gen_params.parse_params(text), _sha256="0" * 64))
        # fft_enreg.v: the multiplier's enable distribution (issue #374),
        # emitted because the parameter text has a stall port
        for name in ("fft_cmul.v", "fft_rnd.v", "fft_enreg.v"):
            (Path(d) / name).write_text(files[name])
        vec_lines = []
        for ar, ai, wr, wi in vectors:
            vec_lines.append(f"    a_re = {ar}; a_im = {ai}; "
                             f"w_re = {wr}; w_im = {wi}; #1;")
            vec_lines.append('    $display("%0d %0d", p_re, p_im);')
        (Path(d) / "tb.v").write_text(CMUL_TB % dict(
            w=w, ow=ow, tw=tw, m3=1, vecs="\n".join(vec_lines)))
        vals = run_bench(d, "the cmul unit check", len(vectors))
    for i, ((ar, ai, wr, wi), got) in enumerate(zip(vectors, vals)):
        want = _cmul_expect(ar, ai, wr, wi, ow, s)
        if tuple(got) != tuple(want):
            sys.exit(f"{MISMATCH_TEXT}: cmul unit check vector {i} "
                     f"(a=({ar},{ai}) w=({wr},{wi})): dut={got} model={want}")
    print(f"cmul unit check: {len(vectors)} vectors bit-exact vs the "
          f"model's single combined rounding (set includes vectors where "
          f"two successive rounds diverge)")


def run_rows(path, perturb):
    """Every schedule row of the file's first record through the standard
    comparison path (issue #162 acceptance sweep). True on mismatch."""
    rows = json.loads(Path(path).read_text())["records"][0]["candidates"]
    failed = False
    for row in rows:
        print(row["name"], flush=True)
        failed |= run_config(256, "natural", 1,
                             None if perturb is None
                             else perturb % (NFRAMES_GRADED * 256),
                             ",".join(map(str, row["stage_widths"])),
                             row["twiddle_width"])
    if not failed:
        print(f"generated RTL matches the bit-accurate model exactly on all "
              f"{len(rows)} recorded sweep rows of {path}")
    return failed


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout.strip()


def run_record(path):
    """Stream every spec vector set through the GEN_EXACT_PARAMS configuration,
    compare each output sample, and append the result, pass or fail, to `path`.
    True on mismatch."""
    pfile = Path(PARAMS_FILE).resolve()
    p = fixedpoint_model.load_params(pfile)
    frames = vectors.FRAMES_PER_SET
    stim = np.concatenate([
        vectors.generate_frames(name, n=p.size, width=p.input_width,
                                frames=frames)
        for name in vectors.VECTOR_SETS])
    data = stim.reshape(-1).tolist()
    model, vals = simulate(pfile.read_text(), f"record {pfile.name}", p.size,
                           data, None)
    res = model.run(np.rint(stim.real).astype(np.int64),
                    np.rint(stim.imag).astype(np.int64))
    want_re, want_im = res.re.reshape(-1), res.im.reshape(-1)
    dut = np.array(vals, dtype=np.int64)
    bad = np.nonzero((dut[:, 0] != want_re) | (dut[:, 1] != want_im))[0]
    first = None
    if len(bad):
        i = int(bad[0])
        fr, k = divmod(i, p.size)
        first = (f"index {i} (frame {fr}, bin {k}): dut=({dut[i, 0]},"
                 f"{dut[i, 1]}) model=({want_re[i]},{want_im[i]})")
    stim_bytes = "".join("%d %d\n" % (int(z.real), int(z.imag))
                         for z in data).encode()
    records.append_record(path, {
        "date_utc": records.utc_stamp(),
        "note": "SIMULATED RTL (Icarus) vs fixedpoint_model, exact integer "
                "equality; not silicon, no timing claim. Spec not ratified: "
                "provisional evidence, no design selected.",
        "model": fixedpoint_model.MODEL_ID,
        "parameter_file": str(pfile.relative_to(ROOT)),
        "parameter_file_sha256": p.sha256,
        "size": p.size,
        "input_width": p.input_width,
        "output_width": p.output_width,
        "stage_widths": list(p.stage_widths),
        "twiddle_width": p.twiddle_width,
        "stimulus": {
            "sets": {name: dict(
                {k: list(v) if k == "seeds" else v for k, v in spec.items()},
                frames=frames)
                for name, spec in vectors.VECTOR_SETS.items()},
            "sha256": hashlib.sha256(stim_bytes).hexdigest()},
        "samples": len(data),
        "mismatches": len(bad),
        "bit_exact": not len(bad),
        "first_mismatch": first,
        "model_overflow_components": int(sum(model.stats.overflow)),
        "generator": {
            "repo_head": _git("rev-parse", "HEAD"),
            "generator_last_commit": _git("log", "-1", "--format=%H", "--",
                                          "rtl/gen")},
    })
    if len(bad):
        print(f"{MISMATCH_TEXT}: {PARAMS_FILE}: {len(bad)} of {len(data)} "
              f"samples differ; first at {first}", file=sys.stderr)
    else:
        print(f"{PARAMS_FILE}: {len(data)} samples bit-exact vs the model; "
              f"record appended to {path}")
    return bool(len(bad))


def main():
    if MUTANT not in (None, "early_decode"):
        sys.exit(f"unknown GEN_EXACT_MUTANT {MUTANT!r}")
    if MUTANT and RECORD:
        sys.exit("a negative control writes no record")
    perturb = (int(os.environ["GEN_EXACT_PERTURB"])
               if "GEN_EXACT_PERTURB" in os.environ else None)
    rows_path = os.environ.get("GEN_EXACT_ROWS")
    if rows_path:
        if PARAMS_FILE is not None:
            sys.exit("Set only one of GEN_EXACT_ROWS and GEN_EXACT_PARAMS")
        if run_rows(rows_path, perturb):
            sys.exit(1)
        if perturb is not None:
            sys.exit("perturbed run unexpectedly matched the model "
                     "at every configuration")
        return
    if PARAMS_FILE is None:
        if RECORD or MODEL_OUTPUT_WIDTH:
            sys.exit("GEN_EXACT_RECORD and GEN_EXACT_MODEL_OUTPUT_WIDTH "
                     "need GEN_EXACT_PARAMS")
        configs = CONFIGS
    else:
        if RECORD:
            if perturb is not None or MODEL_OUTPUT_WIDTH is not None:
                sys.exit("a negative control writes no record")
            if run_record(RECORD):
                sys.exit(1)
            return
        d = gen_params.parse_params(Path(PARAMS_FILE).read_text())
        configs = ((d["size"], d["output_order"], d["pipeline"],
                    None, None, {}),)
    if PARAMS_FILE is not None:
        print(f"candidate parameter file: {PARAMS_FILE}")
    failed = False
    for size, order, pipeline, widths, tw, over in configs:
        failed |= run_config(size, order, pipeline,
                             None if perturb is None
                             else perturb % (NFRAMES_GRADED * size),
                             widths, tw, over=over)
    if PARAMS_FILE is None:
        failed |= run_directed(perturb)
        if perturb is None:
            run_cmul_unit()
    if failed:
        sys.exit(1)
    if perturb is not None:
        sys.exit("perturbed run unexpectedly matched the model "
                 "at every configuration")
    print(f"generated RTL matches the bit-accurate model exactly at all "
          f"{len(configs)} configurations: "
          + ", ".join(label_of(config_text(*c), c[3], c[4], None)
                      for c in configs))


if __name__ == "__main__":
    main()

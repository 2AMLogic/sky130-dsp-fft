# SPDX-License-Identifier: Apache-2.0
"""Verilog emitter for the radix-2^2 SDF FFT. Pure function of the params."""
import math
import os

SPDX = "// SPDX-License-Identifier: Apache-2.0\n"

_RND = """\
module fft_rnd #(parameter W = 8, parameter S = 0, parameter CONV = 1) (
    input  signed [W-1:0]   x,
    output signed [W-S-1:0] y
);
  generate
    if (S == 0) begin : g_pass
      assign y = x;
    end else if (CONV == 0) begin : g_trunc
      wire signed [W-1:0] sh = x >>> S;
      assign y = sh[W-S-1:0];
    end else begin : g_conv
      wire [S-1:0] frac = x[S-1:0];
      wire [W-S-1:0] tr = x[W-1:S];
      wire up;
      if (S == 1) begin : g_s1
        assign up = frac[0] & tr[0];
      end else begin : g_sn
        assign up = frac[S-1] & ((|frac[S-2:0]) | tr[0]);
      end
      assign y = tr + up;
    end
  endgenerate
endmodule
"""

# The interface and timing text shared by both stage templates (issue #254):
# header and ports, the delay line, and the shift-register and
# output-register tail. The templates differ only in the butterfly between
# the delay line and the shift register, and in the result the output
# register feeds (br/bi plain, qr/qi reduced), so a port, delay-line or
# register fix lands here once for every schedule.
_STAGE_HEAD = """\
module fft_sdf_stage #(
    parameter WI = 16, parameter W = 17, parameter D = 128,
    parameter ROT = 0, parameter PIPE = 0
) (
    input clk, input en, input phase, input half,
    input  signed [WI-1:0] in_re, input signed [WI-1:0] in_im,
    output signed [W-1:0]  out_re, output signed [W-1:0] out_im
);
"""

_STAGE_DELAY = """\
  reg [D*W-1:0] sr_re;
  reg [D*W-1:0] sr_im;
  wire signed [W-1:0] yr = sr_re[D*W-1 -: W];
  wire signed [W-1:0] yi = sr_im[D*W-1 -: W];
"""

_STAGE_TAIL = """\
  generate
    if (D == 1) begin : g_d1
      always @(posedge clk) if (en) begin
        sr_re <= fr;
        sr_im <= fi;
      end
    end else begin : g_dn
      always @(posedge clk) if (en) begin
        sr_re <= {sr_re[(D-1)*W-1:0], fr};
        sr_im <= {sr_im[(D-1)*W-1:0], fi};
      end
    end
  endgenerate

  reg signed [W-1:0] o_re;
  reg signed [W-1:0] o_im;
  always @(posedge clk) if (en) begin
    o_re <= %(r)s;
    o_im <= %(i)s;
  end
  assign out_re = (PIPE != 0) ? o_re : %(r)s;
  assign out_im = (PIPE != 0) ? o_im : %(i)s;
endmodule
"""

_STAGE = _STAGE_HEAD + """\
  wire signed [W-1:0] xr = in_re;
  wire signed [W-1:0] xi = in_im;
  wire do_rot = (ROT != 0) & phase & half;
  wire signed [W-1:0] ur = do_rot ? xi : xr;
  wire signed [W-1:0] ui = do_rot ? -xr : xi;

""" + _STAGE_DELAY + """\

  wire signed [W-1:0] fr = phase ? (yr - ur) : ur;
  wire signed [W-1:0] fi = phase ? (yi - ui) : ui;
  wire signed [W-1:0] br = phase ? (yr + ur) : yr;
  wire signed [W-1:0] bi = phase ? (yi + ui) : yi;

""" + (_STAGE_TAIL % {"r": "br", "i": "bi"})

_STAGE_RED = _STAGE_HEAD + """\
  // Mid-pipeline width reduction (model _reduce, issue #162): the butterfly
  // runs one growth bit wider than the input and each emitted sum or
  // difference is rounded convergent by DRP = max(0, WI+1-W) down to W, so
  // a result wider than W is rounded, never wrapped. A caller passing
  // W >= WI+1 gets DRP = 0 and the plain width-W butterfly; a stage B
  // feeding a twiddle multiplier passes W = WI+1 and stays wide, because
  // its single rounding is the combined one inside fft_cmul.
  localparam WW = (WI + 1 > W) ? WI + 1 : W;
  localparam DRP = (WI + 1 > W) ? WI + 1 - W : 0;
  wire signed [WW-1:0] xr = in_re;
  wire signed [WW-1:0] xi = in_im;
  wire do_rot = (ROT != 0) & phase & half;
  wire signed [WW-1:0] ur = do_rot ? xi : xr;
  wire signed [WW-1:0] ui = do_rot ? -xr : xi;

""" + _STAGE_DELAY + """\
  wire signed [WW-1:0] vr = yr;
  wire signed [WW-1:0] vi = yi;

  wire signed [WW-1:0] ar = vr - ur;
  wire signed [WW-1:0] ai = vi - ui;
  wire signed [WW-1:0] br = vr + ur;
  wire signed [WW-1:0] bi = vi + ui;

  wire signed [W-1:0] fr;
  wire signed [W-1:0] fi;
  wire signed [W-1:0] qr;
  wire signed [W-1:0] qi;
  generate
    if (DRP == 0) begin : g_keep
      assign fr = phase ? ar : ur;
      assign fi = phase ? ai : ui;
      assign qr = phase ? br : yr;
      assign qi = phase ? bi : yi;
    end else begin : g_red
      wire signed [W-1:0] ndr;
      wire signed [W-1:0] ndi;
      wire signed [W-1:0] nsr;
      wire signed [W-1:0] nsi;
      fft_rnd #(.W(WW), .S(DRP), .CONV(1)) u_dr (.x(ar), .y(ndr));
      fft_rnd #(.W(WW), .S(DRP), .CONV(1)) u_di (.x(ai), .y(ndi));
      fft_rnd #(.W(WW), .S(DRP), .CONV(1)) u_sr (.x(br), .y(nsr));
      fft_rnd #(.W(WW), .S(DRP), .CONV(1)) u_si (.x(bi), .y(nsi));
      assign fr = phase ? ndr : ur[W-1:0];
      assign fi = phase ? ndi : ui[W-1:0];
      assign qr = phase ? nsr : yr;
      assign qi = phase ? nsi : yi;
    end
  endgenerate

""" + (_STAGE_TAIL % {"r": "qr", "i": "qi"})

# The complex product's two schedules (issue #197): the operand pre-adders,
# the products as (name, expression) pairs written over the operands a_re,
# a_im, w_re and w_im, and the two accumulators. Every complex-multiplier
# text is assembled from these -- products combinational or registered -- so
# an arithmetic fix lands here once for every schedule and pipeline depth.
_M3 = (
    (("[W:0] ", "sa", "{a_re} + {a_im}"), ("[TW:0]", "dw", "{w_im} - {w_re}"),
     ("[TW:0]", "sw", "{w_re} + {w_im}")),
    (("k1", "{w_re} * sa"), ("k2", "{a_re} * dw"), ("k3", "{a_im} * sw")),
    (("k1", "-", "k3"), ("k1", "+", "k2")))
_M4 = (
    (),
    (("m1", "{a_re} * {w_re}"), ("m2", "{a_im} * {w_im}"),
     ("m3", "{a_re} * {w_im}"), ("m4", "{a_im} * {w_re}")),
    (("m1", "-", "m2"), ("m3", "+", "m4")))
_OPERANDS = dict(a_re="a_re", a_im="a_im", w_re="w_re", w_im="w_im")
_REGISTERED = dict(a_re="ar", a_im="ai", w_re="wr", w_im="wi")

# pipeline 2, register stage 1 of the multiplier (issue #286): the twiddle
# and the sample it multiplies, taken together under the same enable, so the
# twiddle address logic and ROM never share a clock with the arithmetic.
_CMUL_OPERANDS = """\
  reg signed [W-1:0] ar;
  reg signed [W-1:0] ai;
  reg signed [TW-1:0] wr;
  reg signed [TW-1:0] wi;
  always @(posedge clk) if (en) begin
    ar <= a_re;
    ai <= a_im;
    wr <= w_re;
    wi <= w_im;
  end
"""


def _accumulator(component, lhs, op, rhs, split):
    if not split:
        return f"      assign acc_{component} = {lhs} {op} {rhs};\n"
    # The extra low bit is a carry for addition and a borrow for subtraction.
    # Recombining the halves modulo 2**PW keeps signed products bit-exact.
    return f"""\
      reg [LO:0] low_{component};
      reg [PW-LO-1:0] high_{component};
      always @(posedge clk) if (en) begin
        low_{component} <= {{1'b0, {lhs}[LO-1:0]}} {op} {{1'b0, {rhs}[LO-1:0]}};
        high_{component} <= {lhs}[PW-1:LO] {op} {rhs}[PW-1:LO];
      end
      wire [PW-LO-1:0] upper_{component} = high_{component} {op} low_{component}[LO];
      assign acc_{component} = {{upper_{component}, low_{component}[LO-1:0]}};
"""


def _cmul_signals(signals, operands, registered):
    """Emit one group of combinational signals or one enabled register stage."""
    if not signals:
        return ""
    if not registered:
        return "".join(f"      wire signed {width} {name} = {expr.format(**operands)};\n"
                       for width, name, expr in signals)
    return ("".join(f"      reg signed {width} {name};\n" for width, name, _ in signals)
            + "      always @(posedge clk) if (en) begin\n"
            + "".join(f"        {name} <= {expr.format(**operands)};\n"
                      for _, name, expr in signals)
            + "      end\n")


def _cmul_core(pipeline):
    """The arithmetic core shared by every complex-multiplier text (issue
    #197): both schedules feeding the accumulators into the rounders, so an
    arithmetic fix lands here once for every schedule. The products are
    wires at pipeline 0/1 and enabled registers at pipeline 2/3. Pipeline 3
    also registers the accumulator halves before carry propagation and rounding.
    Pipeline 4 uses the pipeline 3 multiplier unchanged."""
    registered = pipeline >= 2
    operands = _REGISTERED if registered else _OPERANDS

    def schedule(pre, products, acc):
        # At 3, sample the pre-adds alongside the unmodified operands so
        # the multiplier has a full clock for its product.
        split = pipeline >= 3
        text = _cmul_signals(pre, _OPERANDS if split else operands, split)
        text += _cmul_signals([("[PW-1:0]", name, expr) for name, expr in products],
                              operands, registered)
        return text + "".join(_accumulator(component, *expr, split=split)
                              for component, expr in zip(("re", "im"), acc))

    split_width = "  localparam LO = PW / 2;\n" if pipeline >= 3 else ""
    return (_CMUL_OPERANDS if registered else "") + split_width + """\
  wire signed [PW-1:0] acc_re;
  wire signed [PW-1:0] acc_im;
  generate
    if (MULT3 != 0) begin : g_m3
""" + schedule(*_M3) + """\
    end else begin : g_m4
""" + schedule(*_M4) + """\
    end
  endgenerate
  wire signed [PW-S-1:0] r_re;
  wire signed [PW-S-1:0] r_im;
  fft_rnd #(.W(PW), .S(S), .CONV(1)) u_rr (.x(acc_re), .y(r_re));
  fft_rnd #(.W(PW), .S(S), .CONV(1)) u_ri (.x(acc_im), .y(r_im));
"""


_CMUL_COMMENT = "// Twiddles are signed TW-bit fixed point with TW-2 fractional bits.\n"
_CMUL_PIPE2_COMMENT = """\
// pipeline 2 (issue #286): a three-stage enabled pipeline -- the operands,
// the products, the rounded result. Its three enabled clocks of latency are
// part of the stage timing constants in fft<size>; the arithmetic is the
// pipeline 1 core's.
"""
_CMUL_RED_COMMENT = """\
// Mid-pipeline width reduction (model _reduce, issue #162): the butterfly
// result arrives W = WI+1 bits wide (the fft_sdf_stage wide pass-through)
// and this multiplier performs the single combined rounding -- convergent
// by S = TW-2 + W-OW, the twiddle fraction plus the stage drop -- straight
// down to the reduced width OW. Rounding the operand down to OW before the
// multiply and the product by TW-2 after would round twice and diverge
// from the model on ties.
"""

# The module around the core; the templates differ only in `comment` and
# the substitutions (parameter list, output width, shift S), so a port or
# output-register fix lands here once for every multiplier text. `gap` is
# the plain template's legacy column alignment.
_CMUL_MODULE = """\
module fft_cmul #(
    parameter %(params)s
) (
    input clk, input en,
    input  signed [W-1:0]  a_re, input signed [W-1:0] a_im,
    input  signed [TW-1:0] w_re, input signed [TW-1:0] w_im,
    output signed [%(out)s-1:0]%(gap)s p_re, output signed [%(out)s-1:0] p_im
);
  localparam PW = W + TW + 2;
  localparam S = %(s)s;
%(core)s\
  reg signed [%(out)s-1:0] o_re;
  reg signed [%(out)s-1:0] o_im;
  always @(posedge clk) if (en) begin
    o_re <= r_re[%(out)s-1:0];
    o_im <= r_im[%(out)s-1:0];
  end
  assign p_re = (PIPE != 0) ? o_re : r_re[%(out)s-1:0];
  assign p_im = (PIPE != 0) ? o_im : r_im[%(out)s-1:0];
endmodule
"""


def _cmul_module(red, pipeline):
    """fft_cmul: the reduction-capable multiplier (`red`: parameter OW, the
    combined rounding) or the plain one, with the selected register stages."""
    comment = _CMUL_COMMENT
    if pipeline == 2:
        comment += _CMUL_PIPE2_COMMENT
    elif pipeline >= 3:
        comment += "// Four enabled stages: operands, products, accumulator halves, rounded output.\n"
    if red:
        comment += _CMUL_RED_COMMENT
    return comment + _CMUL_MODULE % {
        "params": "W = 19, parameter OW = 18, parameter TW = 16, parameter "
                  "MULT3 = 0, parameter PIPE = 0" if red else
                  "W = 18, parameter TW = 16, parameter MULT3 = 0, parameter "
                  "PIPE = 0",
        "out": "OW" if red else "W",
        "gap": " " if not red else "",
        "s": "TW - 2 + W - OW" if red else "TW - 2",
        "core": _cmul_core(pipeline)}


_REORDER = """\
// Ping-pong reorder buffer: bit-reversed write order, natural read order.
// cw[NB] selects the write bank; the other bank is read.
module fft_reorder #(parameter NB = 8, parameter W = 16) (
    input clk, input en,
    input  [NB:0] cw,
    input  signed [W-1:0] din_re, input signed [W-1:0] din_im,
    output signed [W-1:0] dout_re, output signed [W-1:0] dout_im
);
  reg [2*W-1:0] mem [0:(2<<NB)-1];
  wire [NB-1:0] br;
  genvar g;
  generate
    for (g = 0; g < NB; g = g + 1) begin : g_br
      assign br[g] = cw[NB-1-g];
    end
  endgenerate
  always @(posedge clk) if (en) mem[cw] <= {din_im, din_re};
  wire [2*W-1:0] rd = mem[{~cw[NB], br}];
  assign dout_re = rd[W-1:0];
  assign dout_im = rd[2*W-1:W];
endmodule
"""


def _header(p):
    return (SPDX + "// Generated by rtl/gen from a parameter file with sha256 "
            + p["_sha256"] + "; do not edit.\n")


def _twrom(p, nb):
    n, tw = p["size"], p["twiddle_width"]
    scale = 1 << (tw - 2)
    lines = [
        "// Combinational twiddle table with eighth-circle symmetry; W^addr =",
        "// cos(2*pi*addr/%d) - j*sin(2*pi*addr/%d), values in Q2.%d." % (n, n, tw - 2),
        "module fft_twrom (",
        "    input  [%d:0] addr," % (nb - 1),
        "    output signed [%d:0] w_re," % (tw - 1),
        "    output signed [%d:0] w_im" % (tw - 1),
        ");",
        "  wire [1:0] quad = addr[%d:%d];" % (nb - 1, nb - 2),
        "  wire [%d:0] r = addr[%d:0];" % (nb - 3, nb - 3),
        "  wire swap = r > %d;" % (n // 8),
        "  wire [%d:0] rp = swap ? (%d - {1'b0, r}) : {1'b0, r};" % (nb - 2, n // 4),
        "  reg signed [%d:0] oc;" % (tw - 1),
        "  reg signed [%d:0] os;" % (tw - 1),
        "  always @* begin",
        "    case (rp)",
    ]
    for r in range(n // 8 + 1):
        a = 2 * math.pi * r / n
        lines.append("      %d'd%d: begin oc = %d'sd%d; os = %d'sd%d; end" % (
            nb - 1, r, tw, round(math.cos(a) * scale), tw, round(math.sin(a) * scale)))
    lines += [
        "      default: begin oc = %d'sd0; os = %d'sd0; end" % (tw, tw),
        "    endcase",
        "  end",
        "  wire signed [%d:0] cr = swap ? os : oc;" % (tw - 1),
        "  wire signed [%d:0] sr = swap ? oc : os;" % (tw - 1),
        "  reg signed [%d:0] c;" % (tw - 1),
        "  reg signed [%d:0] s;" % (tw - 1),
        "  always @* begin",
        "    case (quad)",
        "      2'd0: begin c = cr;  s = sr;  end",
        "      2'd1: begin c = -sr; s = cr;  end",
        "      2'd2: begin c = -cr; s = -sr; end",
        "      default: begin c = sr; s = -cr; end",
        "    endcase",
        "  end",
        "  assign w_re = c;",
        "  assign w_im = -s;",
        "endmodule",
    ]
    return "\n".join(lines) + "\n"


def _stage_drops(p):
    """Per radix-2 stage: (out_width, drop, has_multiplier), following the
    model's _reduce -- drop = max(0, prev+1-w), starting from input_width;
    a multiplier follows every stage B except the last (which has none)."""
    sw = p["stage_widths"]
    out = []
    prev = p["input_width"]
    for i, w in enumerate(sw):
        mul = i % 2 == 1 and i < len(sw) - 1
        out.append((w, prev + 1 - w, mul))
        prev = w
    return out


def _reduction_kinds(p):
    """(stage_reduces, cmul_widens) for the parameter set: whether any stage
    rounds a drop inside fft_sdf_stage, and whether any twiddle multiplier
    absorbs a drop (so the shared fft_cmul text is the wide template and
    every multiplier instance must pass .OW)."""
    stage_red = wide = False
    for w, drop, mul in _stage_drops(p):
        stage_red |= drop > 0 and not mul
        wide |= mul and drop > 0
    return stage_red, wide


def _stage_controls(i, lgd, odd, t, nb):
    """pipeline 4 (issue #321): stage i's phase (and half, on a stage B) as
    enabled registers, decoded one count early so each register holds what
    idx<i> = cnt - t decodes to in the same clock. Returns (lines, phase,
    half): the declarations and the names to put on the stage's ports."""
    mask = (1 << nb) - 1
    ctrls = [("ph%d" % i, lgd)]
    if odd:
        ctrls.append(("hf%d" % i, lgd + 1))
    lines = ["  // controls of the next count, registered; reset to the count 0 decode",
             "  wire [%d:0] idx%d_next = cnt[%d:0] - %d'd%d;" % (
                 nb - 1, i, nb - 1, nb, (t - 1) & mask)]
    for name, bit in ctrls:
        lines += [
            "  reg %s;" % name,
            "  always @(posedge clk)",
            "    if (rst) %s <= 1'b%d; else if (en) %s <= idx%d_next[%d];" % (
                name, ((-t & mask) >> bit) & 1, name, i, bit)]
    return lines, "ph%d" % i, "hf%d" % i if odd else "1'b0"


def _top(p, nb):
    n = p["size"]
    iw, ow, tw = p["input_width"], p["output_width"], p["twiddle_width"]
    sw = p["stage_widths"]
    pipe = p["pipeline"]
    nat = p["output_order"] == "natural"
    mask = n - 1
    L = []
    a = L.append
    ports = ["input clk", "input rst"]
    if p["stall"]:
        ports.append("input en")
    ports += ["input signed [%d:0] in_re" % (iw - 1),
              "input signed [%d:0] in_im" % (iw - 1),
              "output reg signed [%d:0] out_re" % (ow - 1),
              "output reg signed [%d:0] out_im" % (ow - 1),
              "output reg out_valid"]
    a("module fft%d (" % n)
    a(",\n".join("    " + s for s in ports))
    a(");")
    if not p["stall"]:
        a("  wire en = 1'b1;")
    a("  // Free-running sample counter; frame 0 starts at the first enabled")
    a("  // clock after reset. Stage constants below are arrival times (clocks).")
    a("  reg [%d:0] cnt;" % (nb + 1))
    a("  always @(posedge clk) if (rst) cnt <= 0; else if (en) cnt <= cnt + 1'b1;")
    cur, wcur = "in", iw
    t = 0
    _, cmul_wide = _reduction_kinds(p)
    # Enabled clocks a sample spends in a stage's output register, and in a
    # twiddle multiplier (operands and products at 2, split accumulator at 3).
    sreg = 1 if pipe else 0
    mreg = (0, 1, 3, 4, 4)[pipe]
    for i, (w, drop, mul) in enumerate(_stage_drops(p)):
        d = n >> (i + 1)
        lgd = nb - 1 - i
        odd = i % 2 == 1
        # A stage B feeding a twiddle multiplier keeps its butterfly output
        # one growth bit wide (ws) so fft_cmul performs the single combined
        # rounding of twiddle fraction + drop; every other stage rounds its
        # drop inside fft_sdf_stage. drop <= 0 everywhere keeps the legacy
        # emission byte for byte.
        ws = wcur + 1 if (mul and drop > 0) else w
        a("  // stage %d: radix-2 butterfly, delay %d" % (i, d))
        if drop > 0:
            a("  //   drops %d LSB%s, %s" % (
                drop, "" if drop == 1 else "s",
                "rounded in the twiddle multiplier that follows" if mul
                else "rounded convergent inside the stage"))
        if pipe == 4:
            lines, phase, half = _stage_controls(i, lgd, odd, t, nb)
            L.extend(lines)
        else:
            a("  wire [%d:0] idx%d = cnt[%d:0] - %d'd%d;" % (nb - 1, i, nb - 1, nb, t & mask))
            phase = "idx%d[%d]" % (i, lgd)
            half = "idx%d[%d]" % (i, lgd + 1) if odd else "1'b0"
        a("  wire signed [%d:0] s%d_re, s%d_im;" % (ws - 1, i, i))
        a("  fft_sdf_stage #(.WI(%d), .W(%d), .D(%d), .ROT(%d), .PIPE(%d)) u_s%d (" % (
            wcur, ws, d, 1 if odd else 0, sreg, i))
        a("      .clk(clk), .en(en), .phase(%s), .half(%s)," % (phase, half))
        a("      .in_re(%s_re), .in_im(%s_im), .out_re(s%d_re), .out_im(s%d_im));" % (cur, cur, i, i))
        t += d + sreg
        cur, wcur = "s%d" % i, ws
        if mul:
            pr = i // 2
            m = n >> (2 * pr)
            lgm = nb - 2 * pr
            a("  // twiddle multiplier after stage %d (block size %d)" % (i, m))
            a("  wire [%d:0] midx%d = cnt[%d:0] - %d'd%d;" % (nb - 1, i, nb - 1, nb, t & mask))
            a("  wire [1:0] q%d = midx%d[%d:%d];" % (i, i, lgm - 1, lgm - 2))
            a("  wire [%d:0] mm%d = midx%d[%d:0];" % (lgm - 3, i, i, lgm - 3))
            a("  wire [%d:0] me%d = (q%d == 2'd1) ? {mm%d, 1'b0} : (q%d == 2'd2) ? mm%d"
              " : (q%d == 2'd3) ? (mm%d + {mm%d, 1'b0}) : %d'd0;" % (
                  nb - 1, i, i, i, i, i, i, i, i, nb))
            a("  wire [%d:0] ma%d = me%d << %d;" % (nb - 1, i, i, 2 * pr))
            a("  wire signed [%d:0] tr%d, ti%d;" % (tw - 1, i, i))
            a("  fft_twrom u_tw%d (.addr(ma%d), .w_re(tr%d), .w_im(ti%d));" % (i, i, i, i))
            a("  wire signed [%d:0] m%d_re, m%d_im;" % (w - 1, i, i))
            if cmul_wide:
                # The shared fft_cmul text carries OW whenever any
                # multiplier absorbs a drop, so every instance passes it;
                # a multiplier without a drop passes W == OW (S == TW-2,
                # the legacy rounding).
                a("  fft_cmul #(.W(%d), .OW(%d), .TW(%d), .MULT3(%d), "
                  ".PIPE(%d)) u_m%d (" % (
                      ws, w, tw, 1 if p["complex_mult"] == "3mult" else 0,
                      sreg, i))
            else:
                a("  fft_cmul #(.W(%d), .TW(%d), .MULT3(%d), .PIPE(%d)) u_m%d (" % (
                    w, tw, 1 if p["complex_mult"] == "3mult" else 0, sreg, i))
            a("      .clk(clk), .en(en), .a_re(s%d_re), .a_im(s%d_im)," % (i, i))
            a("      .w_re(tr%d), .w_im(ti%d), .p_re(m%d_re), .p_im(m%d_im));" % (i, i, i, i))
            t += mreg
            cur = "m%d" % i
            wcur = w
    wl = sw[-1]
    sh = wl - ow
    a("  // final reduction: drop %d LSBs (%s)" % (sh, p["rounding"]))
    a("  wire signed [%d:0] f_re, f_im;" % (ow - 1))
    for c in ("re", "im"):
        a("  fft_rnd #(.W(%d), .S(%d), .CONV(%d)) u_f%s (.x(%s_%s), .y(f_%s));" % (
            wl, sh, 1 if p["rounding"] == "convergent" else 0, c, cur, c, c))
    tout = t
    if nat:
        a("  wire [%d:0] cw = cnt[%d:0] - %d'd%d;" % (nb, nb, nb + 1, tout & (2 * n - 1)))
        a("  wire signed [%d:0] r_re, r_im;" % (ow - 1))
        a("  fft_reorder #(.NB(%d), .W(%d)) u_ro (.clk(clk), .en(en), .cw(cw)," % (nb, ow))
        a("      .din_re(f_re), .din_im(f_im), .dout_re(r_re), .dout_im(r_im));")
        src, tval = "r", tout + n
    else:
        src, tval = "f", tout
    a("  always @(posedge clk) begin")
    a("    if (rst) out_valid <= 1'b0;")
    a("    else if (en) begin")
    a("      if (cnt == %d'd%d) out_valid <= 1'b1;" % (nb + 2, tval))
    a("      out_re <= %s_re;" % src)
    a("      out_im <= %s_im;" % src)
    a("    end")
    a("  end")
    a("endmodule")
    return "\n".join(L) + "\n"


def generate(p):
    """Return {filename: text}, deterministic for equal params."""
    n = p["size"]
    nb = n.bit_length() - 1
    # The reduction-capable module texts are emitted only when a stage
    # actually reduces, and the registered operands only for pipeline >= 2,
    # so regenerating an unreduced pipeline 0 or 1 configuration (the
    # production parameter file) stays byte-identical to the legacy
    # emission, shared module text included.
    stage_red, cmul_wide = _reduction_kinds(p)
    files = {
        "fft%d.v" % n: _top(p, nb),
        "fft_cmul.v": _cmul_module(cmul_wide, p["pipeline"]),
        "fft_rnd.v": _RND,
        "fft_sdf_stage.v": _STAGE_RED if stage_red else _STAGE,
    }
    if n >= 16:
        files["fft_twrom.v"] = _twrom(p, nb)
    if p["output_order"] == "natural":
        files["fft_reorder.v"] = _REORDER
    return {name: _header(p) + body for name, body in files.items()}


def write_rtl(p, outdir):
    os.makedirs(outdir, exist_ok=True)
    names = []
    for name, text in sorted(generate(p).items()):
        with open(os.path.join(outdir, name), "w", newline="\n") as f:
            f.write(text)
        names.append(name)
    return names

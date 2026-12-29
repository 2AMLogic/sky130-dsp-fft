// SPDX-License-Identifier: Apache-2.0
// Bounded SDF annotation smoke of the as-built fft256_stream netlist (issue
// #342): reset, then a fixed number of samples with in_valid/out_ready high.
// It shows that the annotated netlist elaborates and the stimulus completes.
// It compares no data against the reference model and is not the timed
// functional suite.
`timescale 1ns/1ps
module tb_sdf_smoke;
  integer CYCLES;  // +cycles=N
  reg clk = 0;
  reg rst = 1;
  reg in_valid = 0;
  reg out_ready = 1;
  reg signed [15:0] in_re = 0, in_im = 0;
  wire in_ready, out_valid, out_first, out_last;
  wire signed [15:0] out_re, out_im;
  integer i, accepted;

  fft256_stream dut (
      .clk(clk), .rst(rst), .in_valid(in_valid), .in_ready(in_ready),
      .in_re(in_re), .in_im(in_im), .out_valid(out_valid), .out_ready(out_ready),
      .out_re(out_re), .out_im(out_im), .out_first(out_first), .out_last(out_last));

  always #10 clk = ~clk;  // the 20 ns constraint

  // The cell models' specify delays are all zero, so a delay between a clock
  // edge and a flop output settling comes from the SDF. ocnt[0] goes from x to
  // 0 on the first edge in reset.
  realtime last_edge = 0;
  reg settled = 0;
  always @(posedge clk) last_edge = $realtime;
  always @(dut.ocnt[0])
    if (!settled && last_edge > 0 && dut.ocnt[0] === 1'b0) begin
      settled = 1;
      $display("ocnt0_delay_after_clk_ns=%0.3f", $realtime - last_edge);
    end

  initial begin
    if (!$value$plusargs("cycles=%d", CYCLES)) CYCLES = 64;
    accepted = 0;
    repeat (4) @(negedge clk);
    rst = 0;
    in_valid = 1;
    for (i = 0; i < CYCLES; i = i + 1) begin
      in_re = (i * 1237) % 4096 - 2048;
      in_im = (i * 733) % 4096 - 2048;
      @(posedge clk);
      if (in_ready === 1'b1) accepted = accepted + 1;
      @(negedge clk);
    end
    $display("cycles=%0d accepted=%0d in_ready=%b out_valid=%b out_re=%h out_im=%h",
             CYCLES, accepted, in_ready, out_valid, out_re, out_im);
    if (accepted == CYCLES) $display("SDF_SMOKE_PASS");
    else $display("SDF_SMOKE_FAIL");
    $finish;
  end
endmodule

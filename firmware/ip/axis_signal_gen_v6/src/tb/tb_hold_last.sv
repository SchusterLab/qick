// Self-checking bench for the idle "hold last value" output of signal_gen (axis_signal_gen_v6).
//
// With stdysel = "last" (0), the output between pulses must hold the final sample the
// generator produced, i.e. lane N_DDS-1 of the last valid output word. With stdysel = "zero" (1)
// it must be 0. The bench plays pulses of every output source (product, DDS, envelope), with
// both stdysel settings, back to back and separated by gaps, and checks every idle cycle.
//
// It also writes every valid output word and every idle cycle with stdysel = "zero" to
// trace_valid.txt, so that run_hold_last.sh can show that this part of the output is
// bit-identical between two versions of the RTL.
//
// Stand-ins: fifo_xpm (behavioural copy: FWFT plus hold register), dds_compiler_0 (a
// deterministic function of the phase with the core's latency of 10), envelope memory (a
// function of the address, one clock of read latency).

module dds_compiler_0 (
   input  wire        aclk,
   input  wire        s_axis_phase_tvalid,
   input  wire [71:0] s_axis_phase_tdata,
   output wire        m_axis_data_tvalid,
   output wire [31:0] m_axis_data_tdata
);
   reg [31:0] acc = 0;
   reg [31:0] ph;
   reg [31:0] dly [0:9];
   integer k;
   always @(posedge aclk) begin
      if (s_axis_phase_tdata[64]) acc = 0; else acc = acc + s_axis_phase_tdata[31:0];
      ph = acc + s_axis_phase_tdata[63:32];
      dly[0] <= {ph[23:8], ph[31:16]};   // {sin, cos} stand-in
      for (k=1;k<10;k=k+1) dly[k] <= dly[k-1];
   end
   assign m_axis_data_tdata  = dly[9];
   assign m_axis_data_tvalid = 1'b1;
endmodule

module tb;
   localparam N     = 12;
   localparam N_DDS = 4;

   reg clk = 0, rstn = 0;
   always #1 clk = ~clk;

   // FIFO stand-in (fifo_xpm behaviour).
   reg  [159:0] mem [0:63];
   integer rd = 0, wr = 0;
   wire         empty = (rd == wr);
   wire         rd_en;
   wire [159:0] dout_int = mem[rd];
   reg  [159:0] dout_r = 0;
   wire [159:0] dout = (rd_en & ~empty) ? dout_int : dout_r;
   always @(posedge clk) if (rd_en & ~empty) begin dout_r <= dout_int; rd <= rd + 1; end

   // Envelope memory stand-in.
   wire [N-1:0]          mem_addr;
   reg  [N_DDS*16-1:0]   env_re, env_im;
   integer l;
   always @(posedge clk) for (l=0;l<N_DDS;l=l+1) begin
      env_re[l*16 +: 16] <= (mem_addr*N_DDS + l) * 16'd1237 + 16'd4000;
      env_im[l*16 +: 16] <= (mem_addr*N_DDS + l) * 16'd977  - 16'd3000;
   end

   wire                  tvalid;
   wire [N_DDS*16-1:0]   tdata;

   signal_gen #(.N(N), .N_DDS(N_DDS), .GEN_DDS("TRUE")) dut (
      .rstn(rstn), .clk(clk),
      .fifo_rd_en_o(rd_en), .fifo_empty_i(empty), .fifo_dout_i(dout),
      .mem_addr_o(mem_addr), .mem_dout_real_i(env_re), .mem_dout_imag_i(env_im),
      .m_axis_tready_i(1'b1), .m_axis_tvalid_o(tvalid), .m_axis_tdata_o(tdata));

   // Pulse list. Each group of words is played back to back; groups are separated by gaps.
   localparam NW = 14;
   reg  [159:0] w     [0:NW-1];
   integer      gapafter [0:NW-1];   // idle cycles after this word (0: next word follows at once)
   integer      grp_stdy [0:NW-1];   // stdysel of the word that ends each group, in group order
   integer      ngrp;

   function [159:0] word(input [31:0] freq, input [31:0] phase, input [15:0] addr,
                         input [15:0] gain, input [15:0] nsamp, input [1:0] outsel,
                         input stdysel, input phrst);
      word = 0;
      word[31:0] = freq; word[63:32] = phase; word[79:64] = addr; word[111:96] = gain;
      word[143:128] = nsamp; word[145:144] = outsel; word[146] = 1'b0;
      word[147] = stdysel; word[148] = phrst;
   endfunction

   integer i, c, f, nerr, nidle, nhold, g, last_valid_seen;
   reg [15:0] last_lane, exp_v;

   initial begin
      // freq, phase, addr, gain, nsamp, outsel (0 product, 1 dds, 2 envelope), stdysel (0 last, 1 zero), phrst
      w[0]  = word(32'h0137_9a11, 32'h1000_0000, 0,   16'd30000, 5, 2'd1, 1'b0, 1'b1); gapafter[0]  = 40;
      w[1]  = word(32'h0137_9a11, 32'h2000_0000, 3,   16'd20000, 4, 2'd0, 1'b0, 1'b0); gapafter[1]  = 40;
      w[2]  = word(32'h0000_0000, 32'h0000_0000, 7,   16'd25000, 6, 2'd2, 1'b0, 1'b0); gapafter[2]  = 40;
      w[3]  = word(32'h0bad_cafe, 32'h7000_0000, 0,   16'd32767, 3, 2'd1, 1'b1, 1'b0); gapafter[3]  = 40;
      w[4]  = word(32'h0bad_cafe, 32'h7000_0000, 11,  16'd12345, 8, 2'd0, 1'b1, 1'b1); gapafter[4]  = 40;
      w[5]  = word(32'h0123_4567, 32'h0000_0000, 2,   16'd31000, 3, 2'd1, 1'b0, 1'b0); gapafter[5]  = 0;
      w[6]  = word(32'h0765_4321, 32'h4000_0000, 5,   16'd29000, 4, 2'd0, 1'b0, 1'b0); gapafter[6]  = 0;
      w[7]  = word(32'h0fed_cba9, 32'h0000_0000, 9,   16'd28000, 3, 2'd2, 1'b0, 1'b0); gapafter[7]  = 40;
      w[8]  = word(32'h00ff_00ff, 32'h0000_0000, 1,   16'd27000, 7, 2'd1, 1'b0, 1'b1); gapafter[8]  = 0;
      w[9]  = word(32'h00ff_00ff, 32'h0000_0000, 4,   16'd26000, 3, 2'd0, 1'b1, 1'b0); gapafter[9]  = 40;
      w[10] = word(32'h3333_3333, 32'h1234_5678, 6,   16'd32000, 9, 2'd0, 1'b0, 1'b0); gapafter[10] = 40;
      w[11] = word(32'h0555_0555, 32'h0000_0000, 8,   16'd16000, 3, 2'd2, 1'b0, 1'b1); gapafter[11] = 40;
      w[12] = word(32'h0a0a_0a0a, 32'hf000_0000, 10,  16'd24000, 5, 2'd1, 1'b1, 1'b0); gapafter[12] = 40;
      w[13] = word(32'h0606_0606, 32'h0000_0000, 12,  16'd22000, 4, 2'd0, 1'b0, 1'b0); gapafter[13] = 60;
      ngrp = 0;
      for (i=0;i<NW;i=i+1) if (gapafter[i] > 0) begin grp_stdy[ngrp] = w[i][147]; ngrp = ngrp + 1; end

      for (i=0;i<NW;i=i+1) mem[i] = w[i];
      repeat (8) @(posedge clk); rstn = 1;
      repeat (8) @(posedge clk);
      // Push words: a group at once, then wait for it to play and for the gap.
      i = 0;
      while (i < NW) begin
         @(posedge clk); wr = wr + 1;
         if (gapafter[i] > 0) begin
            // wait until the FIFO is drained and the group has left the pipeline, then the gap
            wait (empty); repeat (gapafter[i]) @(posedge clk);
         end
         i = i + 1;
      end
      repeat (40) @(posedge clk);
      $display("RESULT idle_cycles_checked=%0d hold_last_cycles=%0d errors=%0d valid_words=%0d",
               nidle, nhold, nerr, last_valid_seen);
      if (nerr == 0 && nhold > 0) $display("PASS"); else $display("FAIL");
      $fclose(f);
      $finish;
   end

   // Checker.
   reg tvalid_d = 0;
   initial begin
      f = $fopen("trace_valid.txt", "w");
      nerr = 0; nidle = 0; nhold = 0; g = -1; last_lane = 0; last_valid_seen = 0;
   end
   always @(posedge clk) if (rstn) begin
      tvalid_d <= tvalid;
      if (tvalid) begin
         last_lane = tdata[(N_DDS-1)*16 +: 16];
         last_valid_seen = last_valid_seen + 1;
         $fdisplay(f, "valid %h", tdata);
      end else begin
         if (tvalid_d) g = g + 1;           // a group just ended
         if (g >= 0) begin
            nidle = nidle + 1;
            if (grp_stdy[g] == 0) begin
               nhold = nhold + 1;
               exp_v = last_lane;
            end else begin
               exp_v = 16'h0000;
               $fdisplay(f, "idle_zero %h", tdata);
            end
            if (tdata !== {N_DDS{exp_v}}) begin
               if (nerr < 10)
                  $display("ERROR t=%0t group %0d idle (stdysel=%s): output lane0 %h, expected %h (last valid sample)",
                           $time, g, grp_stdy[g] ? "zero" : "last", tdata[15:0], exp_v);
               nerr = nerr + 1;
            end
         end
      end
   end
endmodule

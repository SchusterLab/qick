`timescale 1ns/1ps
// mt_core bench: static registers from cfg.hex, one input record per clock from stim.hex,
// one output line per clock to out.txt ({clip, dvalid, dout}).
module tb_mt_core;
   parameter NT = 6, NS = 4, K = 1000;
   localparam NCFG = 3 * NT + 4 * 2 * NS + 1;
   reg clk = 0; always #0.8346 clk = ~clk;
   reg [31:0] cfg [0:NCFG-1];
   reg [31:0] stim [0:6*K-1];
   reg [NT*32-1:0] tf, tph; reg [NT*16-1:0] tg;
   reg [2*NS*16-1:0] sg_g, sg_len; reg [2*NS*32-1:0] sg_grate; reg [2*NS*28-1:0] sg_gacc;
   reg [15:0] etop;
   reg [31:0] t = 0; reg ev_valid = 0; reg [16:0] ev_nclk = 1; reg [NT-1:0] ev_mask = 0;
   reg [15:0] ev_gain = 0; reg [31:0] ev_phase = 0;
   wire [255:0] dout; wire dvalid, clip;
   mt_core #(.NT(NT), .NS(NS)) dut (.clk(clk), .t(t), .ev_valid(ev_valid), .ev_nclk(ev_nclk),
      .ev_mask(ev_mask), .ev_gain(ev_gain), .ev_phase(ev_phase), .tf(tf), .tph(tph), .tg(tg),
      .sg_g(sg_g), .sg_grate(sg_grate), .sg_gacc(sg_gacc), .sg_len(sg_len), .etop(etop),
      .dout(dout), .dvalid(dvalid), .clip(clip));
   integer i, c, fo, fe;
   // envelope engine probe: event in, lane-0 envelope out (latency measurement)
   initial fe = $fopen("env.txt", "w");
   always @(posedge clk) $fwrite(fe, "%0d %0d\n", dut.e_v, |dut.e_out);
   initial begin
      $readmemh("cfg.hex", cfg);
      $readmemh("stim.hex", stim);
      for (i = 0; i < NT; i = i + 1) begin
         tf[32*i +: 32] = cfg[i]; tph[32*i +: 32] = cfg[NT + i]; tg[16*i +: 16] = cfg[2*NT + i];
      end
      for (i = 0; i < 2*NS; i = i + 1) begin
         sg_g[16*i +: 16] = cfg[3*NT + i]; sg_grate[32*i +: 32] = cfg[3*NT + 2*NS + i];
         sg_gacc[28*i +: 28] = cfg[3*NT + 4*NS + i]; sg_len[16*i +: 16] = cfg[3*NT + 6*NS + i];
      end
      etop = cfg[3*NT + 8*NS];
      fo = $fopen("out.txt", "w");
      repeat (40) @(posedge clk);            // j f_k tables and slot tables settle
      for (c = 0; c < K; c = c + 1) begin
         #0.1;
         t = stim[6*c]; ev_valid = stim[6*c+1][0]; ev_nclk = stim[6*c+2]; ev_mask = stim[6*c+3];
         ev_gain = stim[6*c+4]; ev_phase = stim[6*c+5];
         @(posedge clk); #0.05;
         $fwrite(fo, "%0d %0d %064h\n", clip, dvalid, dout);
      end
      $fclose(fo);
      $finish;
   end
endmodule

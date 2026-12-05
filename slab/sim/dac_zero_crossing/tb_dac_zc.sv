`timescale 1ns/1ps
// dac_zc (firmware/projects/slab_tprocv2_216/hdl/dac_zc.v) against model_dac_zc.py:
// the configuration phases in cfg.hex are written over AXI-Lite (then UPDATE) at their cycle;
// random input samples and tvalid windows; per clock the bench writes, for each channel, the
// input, tvalid, the internal load strobe, and the output.
module tb_dac_zc;
   localparam LANES = 16, NCH = 4, NCMAX = 256;
   reg aclk = 0, sclk = 0, rstn = 0, srstn = 0;
   always #0.8347 aclk = ~aclk;   // 599.04 MHz
   always #5 sclk = ~sclk;        // 100 MHz
   reg [8:0] awaddr = 0; reg awvalid = 0; reg [31:0] wdata = 0; reg wvalid = 0;
   reg [8:0] araddr = 0; reg arvalid = 0;
   wire awready, wready, bvalid, arready, rvalid; wire [31:0] rdata;
   reg [16*LANES-1:0] din [0:NCH-1]; reg [NCH-1:0] vin = 0;
   wire [16*LANES-1:0] dout [0:NCH-1];
   dac_zc #(.LANES(LANES), .TILE(0)) dut (
      .s_axi_aclk(sclk), .s_axi_aresetn(srstn), .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0),
      .s_axi_awvalid(awvalid), .s_axi_awready(awready), .s_axi_wdata(wdata), .s_axi_wstrb(4'hf),
      .s_axi_wvalid(wvalid), .s_axi_wready(wready), .s_axi_bresp(), .s_axi_bvalid(bvalid), .s_axi_bready(1'b1),
      .s_axi_araddr(araddr), .s_axi_arprot(3'd0), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
      .s_axi_rdata(rdata), .s_axi_rresp(), .s_axi_rvalid(rvalid), .s_axi_rready(1'b1),
      .aclk(aclk), .aresetn(rstn),
      .s0_axis_tdata(din[0]), .s0_axis_tvalid(vin[0]), .s0_axis_tready(),
      .s1_axis_tdata(din[1]), .s1_axis_tvalid(vin[1]), .s1_axis_tready(),
      .s2_axis_tdata(din[2]), .s2_axis_tvalid(vin[2]), .s2_axis_tready(),
      .s3_axis_tdata(din[3]), .s3_axis_tvalid(vin[3]), .s3_axis_tready(),
      .m0_axis_tdata(dout[0]), .m0_axis_tvalid(), .m0_axis_tready(1'b1),
      .m1_axis_tdata(dout[1]), .m1_axis_tvalid(), .m1_axis_tready(1'b1),
      .m2_axis_tdata(dout[2]), .m2_axis_tvalid(), .m2_axis_tready(1'b1),
      .m3_axis_tdata(dout[3]), .m3_axis_tvalid(), .m3_axis_tready(1'b1));
   wire [NCH-1:0] load = {dut.G_ch[3].ch_i.load, dut.G_ch[2].ch_i.load, dut.G_ch[1].ch_i.load, dut.G_ch[0].ch_i.load};

   task axi_write(input [8:0] a, input [31:0] d);
      begin
         @(posedge sclk); awaddr <= a; awvalid <= 1; wdata <= d; wvalid <= 1;
         @(posedge sclk); while (!awready) @(posedge sclk);
         awvalid <= 0;
         while (!wready && !bvalid) @(posedge sclk);
         wvalid <= 0;
         while (!bvalid) @(posedge sclk);
         @(posedge sclk);
      end
   endtask
   reg [31:0] rd;
   task axi_read(input [8:0] a);
      begin
         @(posedge sclk); araddr <= a; arvalid <= 1;
         @(posedge sclk); while (!arready) @(posedge sclk);
         arvalid <= 0;
         while (!rvalid) @(posedge sclk);
         rd = rdata;
         @(posedge sclk);
      end
   endtask

   // configuration writes: "<phase> <addr> <data>"; phase p is written at aclk cycle 700*p
   reg [31:0] cph [0:NCMAX-1]; reg [31:0] cad [0:NCMAX-1]; reg [31:0] cdt [0:NCMAX-1];
   integer ncfg, f, r, n, k, c, ph, ncyc;
   integer seed = 12345;
   initial begin
      f = $fopen("cfg.hex", "r"); ncfg = 0;
      while (!$feof(f) && ncfg < NCMAX) begin r = $fscanf(f, "%h %h %h\n", cph[ncfg], cad[ncfg], cdt[ncfg]); ncfg = ncfg + 1; end
      $fclose(f);
      ncyc = 700 * (cph[ncfg-1] + 2);
      for (c = 0; c < NCH; c = c + 1) din[c] = 0;
      repeat (10) @(posedge sclk); srstn = 1; rstn = 1;
   end
   // writer: runs in the AXI domain, phase by phase
   reg [31:0] cyc = 0;
   always @(posedge aclk) cyc <= cyc + 1;
   integer i = 0;
   initial begin
      wait (srstn);
      axi_read(9'h100); $display("ID %h", rd);
      axi_read(9'h104); $display("PARAMS %h", rd);
      while (i < ncfg) begin
         wait (cyc >= 700 * cph[i]);
         axi_write(cad[i][8:0], cdt[i]);
         i = i + 1;
      end
      axi_read(9'h024); $display("readback ch1 OFFSET %h", rd);
   end
   // stimulus and dump
   initial begin
      wait (rstn);
      f = $fopen("zc_dump.txt", "w");
      for (n = 0; n < ncyc; n = n + 1) begin
         @(posedge aclk); #0.1;
         for (c = 0; c < NCH; c = c + 1) begin
            for (k = 0; k < LANES; k = k + 1) begin
               // mostly full-range random, some small values near 0 and near the rails
               case ((n / 97 + c) % 3)
                  0: din[c][16*k +: 16] = $random(seed);
                  1: din[c][16*k +: 16] = ($random(seed) % 9);
                  2: din[c][16*k +: 16] = (($random(seed) & 1) ? 16'h7ff0 : 16'h8010) + ($random(seed) % 16);
               endcase
            end
            vin[c] = ((n + 13 * c) % 60) < 37;
         end
         for (c = 0; c < NCH; c = c + 1) $fwrite(f, "%h %0d %0d %h ", din[c], vin[c], load[c], dout[c]);
         $fwrite(f, "\n");
      end
      $fclose(f);
      $finish;
   end
endmodule

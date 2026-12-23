// Integration bench: tProc-port command words -> qick2_player_axi -> sg_b_top (candidate B
// behind the v6 wave word) -> DAC words. Tables and envelopes are loaded through the
// wrapper's AXI-Lite port and the generator's s0_axis, as the PS would. Driven by
// integ_check.py, which compares the DAC words with the emulator's records through
// candidate B's bit model, and the flags read back with the emulator's.
//
// XING = 0: the tProc time clock is aclk and command words go straight to the wrapper.
// XING = 1: the clocks of the ZCU216 standard design in their ratio, aclk : t_clk = 39 : 28
// (periods 1680 ps and 2340 ps: 595.2 and 427.4 MHz, the same 28-cycle pattern as 599.04 and
// 430.08 MHz), t_clk started +TPH ps after aclk; the tProc time t_abs counts in t_clk; each
// word leaves the tProc port at its tProc time and crosses through axis_cdcsync_v1 (its RTL,
// as in the block design) to the wrapper; the wrapper converts tProc-time commands with
// TP_NUM / TP_DEN = 39 / 28.
//
// Vector file (+VEC), one item per line:
//   case NAME              start of a case (the next "z" restarts the cycle count)
//   a OFF VAL              AXI-Lite write (hex value)
//   W                      wait until STATUS[0] (commit pending) is clear
//   e ADDR N  + N lines    envelope: N 32-bit samples ({Q, I}, hex) from sample ADDR
//   z                      tProc time zero (t_time_abs leaves 0)
//   c T HEX                command word (168 bits, hex): XING = 0, reaching the player at
//                          player time T; XING = 1, leaving the tProc port at tProc time T
//   r N                    run N cycles after the last command, then read the snapshot
// Output (+OUT): "dac C HEX PS" (C: cycles since time zero, PS: simulation time), "push C
// TNOW" (wave word to the generator), "issue C TCNT" (the generator takes a word; its sample
// counter at the word's first sample), "arr TNOW CT TT" (a command at the player's inputs in
// its model cycle TNOW; CT, TT: the start and timed-write times it carries), "rel T PS" (a
// word leaves the tProc port, XING = 1), "zero PS" (tProc time leaves 0), "snap OFF VAL",
// "case NAME".
`timescale 1ps/1ps
module tb_integ;
parameter int T_OFF = 0;
parameter int CHIRP = 0;
parameter bit SLIM = 0;            // 1: player SLIM = 1, PASS = 0 and generator SLIM = 1 (QICK2_PLAYER_SLIM in integ_check.py)
parameter int XING = 0;
parameter int RAMPS = 0;           // 1: the 240-bit wave word (player RAMP_WORD = 1, CHIRP = 1) into sg_b_top RAMPS = 1
localparam int WW = RAMPS ? 240 : 160;
localparam int TP_NUM = XING ? 39 : 1, TP_DEN = XING ? 28 : 1;

logic aclk = 0, sclk = 0, tclk_x = 0, tclk_go = 0;
always #840 aclk = ~aclk;          // 595.2 MHz (1.680 ns)
always #1667 sclk = ~sclk;         // 300 MHz (asynchronous to aclk; faster loads in simulation)
int tph = 0;
initial begin
   void'($value$plusargs("TPH=%d", tph));
   #(tph) tclk_go = 1;
end
always @(posedge tclk_go or tclk_x) if (tclk_go) tclk_x <= #1170 ~tclk_x;   // 2340 ps
wire tclk = XING ? tclk_x : aclk;
logic aresetn = 0, saresetn = 0;

// AXI-Lite
logic [7:0] awaddr, araddr; logic awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
logic [31:0] wdata; wire awready, wready, bvalid, arready, rvalid; wire [31:0] rdata; wire [1:0] bresp, rresp;
// tProc side (t_clk); the wrapper's command port (aclk)
logic [167:0] tp_tdata = '0; logic tp_tvalid = 0;
logic [167:0] cmd_d = '0; logic cmd_dv = 0;
wire  [167:0] cmd_tdata; wire cmd_tvalid, cmd_tready;
logic [47:0] t_abs = '0;
generate if (XING) begin : G_x
   axis_cdcsync_v1 #(.N(1), .B(168)) xing (
      .s_axis_aresetn(aresetn), .s_axis_aclk(tclk),
      .s0_axis_tready(), .s0_axis_tvalid(tp_tvalid), .s0_axis_tdata(tp_tdata),
      .s1_axis_tvalid(1'b0), .s1_axis_tdata('0), .s2_axis_tvalid(1'b0), .s2_axis_tdata('0),
      .s3_axis_tvalid(1'b0), .s3_axis_tdata('0), .s4_axis_tvalid(1'b0), .s4_axis_tdata('0),
      .s5_axis_tvalid(1'b0), .s5_axis_tdata('0), .s6_axis_tvalid(1'b0), .s6_axis_tdata('0),
      .s7_axis_tvalid(1'b0), .s7_axis_tdata('0), .s8_axis_tvalid(1'b0), .s8_axis_tdata('0),
      .s9_axis_tvalid(1'b0), .s9_axis_tdata('0), .s10_axis_tvalid(1'b0), .s10_axis_tdata('0),
      .s11_axis_tvalid(1'b0), .s11_axis_tdata('0), .s12_axis_tvalid(1'b0), .s12_axis_tdata('0),
      .s13_axis_tvalid(1'b0), .s13_axis_tdata('0), .s14_axis_tvalid(1'b0), .s14_axis_tdata('0),
      .s15_axis_tvalid(1'b0), .s15_axis_tdata('0),
      .m_axis_aresetn(aresetn), .m_axis_aclk(aclk),
      .m0_axis_tready(cmd_tready), .m0_axis_tvalid(cmd_tvalid), .m0_axis_tdata(cmd_tdata),
      .m1_axis_tready(1'b1), .m2_axis_tready(1'b1), .m3_axis_tready(1'b1), .m4_axis_tready(1'b1),
      .m5_axis_tready(1'b1), .m6_axis_tready(1'b1), .m7_axis_tready(1'b1), .m8_axis_tready(1'b1),
      .m9_axis_tready(1'b1), .m10_axis_tready(1'b1), .m11_axis_tready(1'b1), .m12_axis_tready(1'b1),
      .m13_axis_tready(1'b1), .m14_axis_tready(1'b1), .m15_axis_tready(1'b1));
end else begin : G_d
   assign cmd_tdata = cmd_d;  assign cmd_tvalid = cmd_dv;
end endgenerate
// player -> generator
wire [WW-1:0] wave_tdata; wire wave_tvalid, wave_tready;
// envelope load
logic [31:0] s0_tdata; logic s0_tvalid = 0; wire s0_tready;
logic [31:0] start_addr = '0; logic we_reg = 0;
wire [255:0] dac_tdata; wire dac_tvalid;

qick2_player_axi #(.CHIRP(CHIRP), .T_OFF(T_OFF), .TIME_ZERO(1), .TP_NUM(TP_NUM), .TP_DEN(TP_DEN),
                   .RAMP_WORD(RAMPS), .SLIM(SLIM), .PASS(!SLIM)) dut (
   .s_axi_aclk(sclk), .s_axi_aresetn(saresetn),
   .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
   .s_axi_wdata(wdata), .s_axi_wstrb(4'hf), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
   .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
   .s_axi_araddr(araddr), .s_axi_arprot(3'd0), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
   .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready),
   .aclk(aclk), .aresetn(aresetn),
   .s_cmd_axis_tdata(cmd_tdata), .s_cmd_axis_tvalid(cmd_tvalid), .s_cmd_axis_tready(cmd_tready),
   .m_wave_axis_tdata(wave_tdata), .m_wave_axis_tvalid(wave_tvalid), .m_wave_axis_tready(wave_tready),
   .t_clk(tclk), .t_time_abs(t_abs));

sg_b_top #(.N(12), .COMPAT_HALF(0), .TIME_ZERO(1), .TZ_LOAD(0), .RAMPS(RAMPS), .SLIM(SLIM)) gen (
   .aresetn(aresetn), .aclk(aclk),
   .s0_axis_aresetn(saresetn), .s0_axis_aclk(sclk),
   .s0_axis_tdata_i(s0_tdata), .s0_axis_tvalid_i(s0_tvalid), .s0_axis_tready_o(s0_tready),
   .s1_axis_tdata_i(wave_tdata), .s1_axis_tvalid_i(wave_tvalid), .s1_axis_tready_o(wave_tready),
   .m_axis_tready_i(1'b1), .m_axis_tvalid_o(dac_tvalid), .m_axis_tdata_o(dac_tdata),
   .START_ADDR_REG(start_addr), .WE_REG(we_reg),
   .t_clk(tclk), .t_time_abs_i(t_abs));

int fd, fo, r, n, cyc = -1000000;
string tok, name;
logic [31:0] a1, v32; longint unsigned T; logic [167:0] w168;
logic [167:0] cq_w [$]; longint unsigned cq_t [$];

int watchdog = 0;
always @(posedge aclk) begin
   watchdog <= watchdog + 1;
   if (watchdog % 5000 == 0) $display("tb_integ: cycle %0d at %0t", watchdog, $time);
   if (watchdog > 3000000) $fatal(1, "tb_integ: watchdog (stuck at token %s)", tok);
   cyc <= cyc + 1;
   if (cyc >= 0) begin
      if (dac_tvalid) $fdisplay(fo, "dac %0d %h %0t", cyc, dac_tdata, $time);
      if (wave_tvalid) $fdisplay(fo, "push %0d %0d", cyc, dut.t_now);
      if (gen.fifo_rd_en) $fdisplay(fo, "issue %0d %0d", cyc, gen.tcnt + 16);
      if (dut.cmd_valid || dut.tslot_valid || dut.slot_we != 0 || dut.frame_we != 0 || dut.bus_we != 0)
         $fdisplay(fo, "arr %0d %0d %0d", dut.t_now, dut.cmd_time, dut.tslot_time);
   end
end
// tProc time
always @(posedge tclk) if (t_abs != 0) t_abs <= t_abs + 1;
// command words. XING = 0: a beat taken while t_now = v reaches the player in model cycle
// v + CMD_LAT; XING = 1: on the tProc port in the t_clk cycle with t_abs = T
always @(negedge aclk) if (!XING) begin
   cmd_dv <= 1'b0;
   if (cq_t.size() > 0 && dut.t_now == cq_t[0] - dut.CMD_LAT) begin
      cmd_d <= cq_w[0];  cmd_dv <= 1'b1;
      void'(cq_w.pop_front());  void'(cq_t.pop_front());
   end
end
always @(negedge tclk) if (XING) begin
   tp_tvalid <= 1'b0;
   if (cq_t.size() > 0 && t_abs != 0 && t_abs == cq_t[0]) begin
      tp_tdata <= cq_w[0];  tp_tvalid <= 1'b1;
      $fdisplay(fo, "rel %0d %0t", t_abs, $time + 1170);
      void'(cq_w.pop_front());  void'(cq_t.pop_front());
   end
end

// the slave answers in the cycle after it accepts (bvalid / rvalid for one cycle, ready
// tied high): sampled at the clock edge, before that edge's updates
task automatic axi_w(input logic [7:0] a, input logic [31:0] d);
   @(posedge sclk); #1;
   awaddr = a; wdata = d; awvalid = 1; wvalid = 1;
   do @(posedge sclk); while (!bvalid);
   #1 awvalid = 0; wvalid = 0;
endtask
task automatic axi_r(input logic [7:0] a, output logic [31:0] d);
   @(posedge sclk); #1;
   araddr = a; arvalid = 1;
   do @(posedge sclk); while (!rvalid);
   d = rdata;
   #1 arvalid = 0;
endtask

initial begin
   string vec, out; logic [31:0] st;
   if (!$value$plusargs("VEC=%s", vec)) $fatal(1, "VEC");
   if (!$value$plusargs("OUT=%s", out)) $fatal(1, "OUT");
   fd = $fopen(vec, "r");  fo = $fopen(out, "w");
   repeat (20) @(posedge sclk);
   aresetn = 1; saresetn = 1;
   repeat (20) @(posedge sclk);
   while (1) begin
      r = $fscanf(fd, "%s", tok);
      if (r != 1) break;
      if (tok == "case") begin
         r = $fscanf(fd, "%s", name);  $fdisplay(fo, "case %s", name);  $fflush(fo);
         $display("tb_integ: case %s at %0t", name, $time);
      end else if (tok == "a") begin
         r = $fscanf(fd, "%h %h", a1, v32);  axi_w(a1[7:0], v32);
      end else if (tok == "W") begin
         do axi_r(8'h14, st); while (st[0]);
      end else if (tok == "e") begin
         r = $fscanf(fd, "%d %d", a1, n);
         @(posedge sclk); start_addr = a1; we_reg = 1;
         repeat (8) @(posedge sclk);
         for (int k = 0; k < n; k++) begin
            r = $fscanf(fd, "%h", v32);
            @(posedge sclk); #1 s0_tdata = v32; s0_tvalid = 1;
         end
         @(posedge sclk); #1 s0_tvalid = 0;
         repeat (40) @(posedge sclk);
         we_reg = 0;
         repeat (8) @(posedge sclk);
      end else if (tok == "z") begin
         $display("tb_integ: time zero at %0t", $time);
         @(posedge tclk); #1 t_abs = 48'd0;
         repeat (4) @(posedge tclk);
         #1 t_abs = 48'd1;  $fdisplay(fo, "zero %0t", $time - 1);
         @(posedge aclk); #1 cyc = -2;       // cycle 0: about the first cycle of the new count
      end else if (tok == "c") begin
         r = $fscanf(fd, "%d %h", T, w168);  cq_t.push_back(T);  cq_w.push_back(w168);
      end else if (tok == "r") begin
         r = $fscanf(fd, "%d", n);
         $display("tb_integ: commands queued at %0t", $time);
         while (cq_t.size() > 0) @(posedge aclk);
         repeat (n) @(posedge aclk);
         axi_w(8'h10, 32'd1);
         do axi_r(8'h14, st); while (st[1]);
         for (int k = 16; k <= 26; k++) begin axi_r(8'(4 * k), st); $fdisplay(fo, "snap %0d %0d", 4 * k, st); end
      end else $fatal(1, "bad token %s", tok);
   end
   $fclose(fo);
   $finish;
end
endmodule

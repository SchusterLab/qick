// Integration bench: tProc-port command words -> qick2_player_axi -> sg_b_top (candidate B
// behind the v6 wave word) -> DAC words. Tables and envelopes are loaded through the
// wrapper's AXI-Lite port and the generator's s0_axis, as the PS would. Driven by
// integ_check.py, which compares the DAC words with the emulator's records through
// candidate B's bit model, and the flags read back with the emulator's.
//
// Vector file (+VEC), one item per line:
//   case NAME              start of a case (the next "z" restarts the cycle count)
//   a OFF VAL              AXI-Lite write (hex value)
//   W                      wait until STATUS[0] (commit pending) is clear
//   e ADDR N  + N lines    envelope: N 32-bit samples ({Q, I}, hex) from sample ADDR
//   z                      tProc time zero (t_time_abs leaves 0)
//   c T HEX                command word (168 bits, hex) reaching the player at player time T
//   r N                    run N cycles after the last command, then read the snapshot
// Output (+OUT): "dac C HEX" (C: cycles since time zero), "push C TNOW" (wave word to the
// generator), "issue C TCNT" (the generator takes a word; its sample counter at the word's
// first sample), "snap OFF VAL", "case NAME".
`timescale 1ps/1ps
module tb_integ;
parameter int T_OFF = 0;
parameter int CHIRP = 0;

logic aclk = 0, sclk = 0;
always #834 aclk = ~aclk;          // 599.5 MHz (1.668 ns)
always #1667 sclk = ~sclk;         // 300 MHz (asynchronous to aclk; faster loads in simulation)
logic aresetn = 0, saresetn = 0;

// AXI-Lite
logic [7:0] awaddr, araddr; logic awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
logic [31:0] wdata; wire awready, wready, bvalid, arready, rvalid; wire [31:0] rdata; wire [1:0] bresp, rresp;
// tProc side
logic [167:0] cmd_tdata = '0; logic cmd_tvalid = 0; wire cmd_tready;
logic [47:0] t_abs = '0;
// player -> generator
wire [159:0] wave_tdata; wire wave_tvalid, wave_tready;
// envelope load
logic [31:0] s0_tdata; logic s0_tvalid = 0; wire s0_tready;
logic [31:0] start_addr = '0; logic we_reg = 0;
wire [255:0] dac_tdata; wire dac_tvalid;

qick2_player_axi #(.CHIRP(CHIRP), .T_OFF(T_OFF), .TIME_ZERO(1)) dut (
   .s_axi_aclk(sclk), .s_axi_aresetn(saresetn),
   .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
   .s_axi_wdata(wdata), .s_axi_wstrb(4'hf), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
   .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
   .s_axi_araddr(araddr), .s_axi_arprot(3'd0), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
   .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready),
   .aclk(aclk), .aresetn(aresetn),
   .s_cmd_axis_tdata(cmd_tdata), .s_cmd_axis_tvalid(cmd_tvalid), .s_cmd_axis_tready(cmd_tready),
   .m_wave_axis_tdata(wave_tdata), .m_wave_axis_tvalid(wave_tvalid), .m_wave_axis_tready(wave_tready),
   .t_clk(aclk), .t_time_abs(t_abs));

sg_b_top #(.N(12), .COMPAT_HALF(0), .TIME_ZERO(1), .TZ_LOAD(0)) gen (
   .aresetn(aresetn), .aclk(aclk),
   .s0_axis_aresetn(saresetn), .s0_axis_aclk(sclk),
   .s0_axis_tdata_i(s0_tdata), .s0_axis_tvalid_i(s0_tvalid), .s0_axis_tready_o(s0_tready),
   .s1_axis_tdata_i(wave_tdata), .s1_axis_tvalid_i(wave_tvalid), .s1_axis_tready_o(wave_tready),
   .m_axis_tready_i(1'b1), .m_axis_tvalid_o(dac_tvalid), .m_axis_tdata_o(dac_tdata),
   .START_ADDR_REG(start_addr), .WE_REG(we_reg),
   .t_clk(aclk), .t_time_abs_i(t_abs));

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
   if (t_abs != 0) t_abs <= t_abs + 1;
   if (cyc >= 0) begin
      if (dac_tvalid) $fdisplay(fo, "dac %0d %h", cyc, dac_tdata);
      if (wave_tvalid) $fdisplay(fo, "push %0d %0d", cyc, dut.t_now);
      if (gen.fifo_rd_en) $fdisplay(fo, "issue %0d %0d", cyc, gen.tcnt + 16);
   end
end
// command words: presented in the cycle before the player sees them (t_now = T - 1)
always @(negedge aclk) begin
   cmd_tvalid <= 1'b0;
   if (cq_t.size() > 0 && dut.t_now == cq_t[0] - 1) begin
      cmd_tdata <= cq_w[0];  cmd_tvalid <= 1'b1;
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
         @(posedge aclk); #1 t_abs = 48'd0;
         repeat (4) @(posedge aclk);
         #1 t_abs = 48'd1;  cyc = -3;         // cycle 0 = the first cycle of the new count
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

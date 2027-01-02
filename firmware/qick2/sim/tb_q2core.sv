// End-to-end bench of a generated q2_core: AXI-Lite transactions in (as the PS would make
// them), DAC words and capture memory out. Driven by run_core.py, which compares the DAC
// words with the player emulator's records through the generator's bit model, summed and
// saturated as q2_sum does, and the capture memory with the ADC words the bench fed in.
//
// The per-build parts (core module, its converter ports, per-tone probes) come from
// tb_cfg.svh, written by run_core.py from the configuration.
//
// Clocks: aclk 100 MHz (10 ns); gclk 1670 ps (598.8 MHz); rclk = gclk / 2, its rising
// edges on gclk rising edges (as the two BUFGCE_DIV of the top). aclk is unrelated.
//
// Vector file (+VEC), one item per line (addresses: offsets in the 16 MB QICK II window, hex):
//   mark NAME          copied to the output
//   w ADDR VAL         AXI-Lite write
//   r ADDR             AXI-Lite read: "rd ADDR VAL" in the output
//   p ADDR BIT VAL     read ADDR until bit BIT equals VAL
//   n N                wait N aclk cycles
//   g T                wait until the system time (q2_sys t_now) is >= T
//   a K                wait for an aclk edge at R phase K (0: the first half of an R period
//                      after an R edge, 1: the second half; 200 ps clear of the G edges), so
//                      that the next write's crossing lands at a chosen G phase of R
// +LOOP=1: ADC ports carry channel 0's DAC port, decimated (see below).
// Output (+OUT): "rd ADDR VAL"; "dac K T HEX" (DAC port K's word at a gclk edge while
// non-zero, T: player 0's time at that edge); "adc K TS HEX" (ADC port K's word at an
// rclk edge, TS: system time sampled at that edge), for system times within +ADCWIN;
// "arr I T" (a command reaches player I at its time T); "push I T" / "issue I TCNT" (wave
// word to generator I / generator I takes it, its sample counter); "mark NAME"; "tz P T"
// (a time zero is taken at a G edge, P = 0 if that edge is also an R edge, T: tb time, ps).
`timescale 1ps/1ps
`include "tb_cfg.svh"
module tb_q2core;
logic aclk = 0, gclk = 0, rclk = 0;
always #5000 aclk = ~aclk;
initial forever begin #835 gclk = 1; rclk = ~rclk; #835 gclk = 0; end
logic aresetn = 0;

logic [31:0] awaddr = 0, araddr = 0, wdata = 0;
logic awvalid = 0, wvalid = 0, bready = 0, arvalid = 0, rready = 0;
wire awready, wready, bvalid, arready, rvalid;
wire [31:0] rdata; wire [1:0] bresp, rresp;
wire [255:0] dac [`ND];
logic [127:0] adc [`NA];
longint unsigned rcnt = 0;

`ifdef STREAM_MEM
wire mclk, mresetn, mcalib, str_arvalid, str_arready, str_rlast, str_rvalid;
wire [31:0] str_araddr; wire [255:0] str_rdata; wire [1:0] str_rresp;
stream_mem u_smem (.araddr(str_araddr), .arvalid(str_arvalid), .arready(str_arready), .rdata(str_rdata), .rresp(str_rresp),
   .rlast(str_rlast), .rvalid(str_rvalid), .mclk(mclk), .mresetn(mresetn), .calib(mcalib));
`endif
`Q2_CORE u_core (
   .aclk(aclk), .aresetn(aresetn),
   .s_axi_awaddr(awaddr), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
   .s_axi_wdata(wdata), .s_axi_wstrb(4'hF), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
   .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
   .s_axi_araddr(araddr), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
   .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready),
   .uid(32'h1234ABCD), .uid_valid(1'b1), .gclk(gclk), .rclk(rclk)
   `CONV_PORTS);

int fo, fd, r, watchdog = 0;
string tok;
logic [47:0] tsys;
assign tsys = u_core.u_sys.t_now;
longint adcwin_lo = -1, adcwin_hi = -1;

// ADC words: a fixed pseudo-random sequence per port, changed shortly after each rclk edge.
// +LOOP=1: digital loopback instead: every ADC port gets channel 0's DAC port (LOOP_DAC) decimated by 4 (the
// DAC runs at 4x the ADC rate: the 32 DAC samples of the last two G words give the 8 ADC
// samples of one R word) plus small pseudo-random noise (+-64 LSB).
int loopback = 0;
logic [255:0] d1 = '0, d2 = '0;
always @(posedge gclk) begin d1 <= dac[`LOOP_DAC]; d2 <= d1; end
function automatic logic [15:0] prn(longint unsigned n, int k);
   return 16'((n * 40503 + k * 7919) ^ (n >> 3));
endfunction
always @(posedge rclk) begin : adc_drive
   logic [15:0] nz, dv;
   rcnt <= rcnt + 1;
   for (int k = 0; k < `NA; k++)
      for (int j = 0; j < 8; j++) begin
         nz = prn((rcnt + 1) * 8 + j, k);
         dv = (j < 4) ? d2[16*(4*j) +: 16] : d1[16*(4*(j-4)) +: 16];
         if (loopback)
            adc[k][16*j +: 16] <= #100 16'($signed(dv) + $signed({{9{nz[6]}}, nz[6:0]}));
         else
            adc[k][16*j +: 16] <= #100 nz;
      end
end
initial for (int k = 0; k < `NA; k++) adc[k] = '0;
always @(posedge rclk)
   if (adcwin_lo >= 0 && tsys >= adcwin_lo && tsys < adcwin_hi)
      for (int k = 0; k < `NA; k++) $fdisplay(fo, "adc %0d %0d %h", k, tsys, adc[k]);
always @(posedge gclk) begin
   watchdog <= watchdog + 1;
   if (watchdog > 4000000) $fatal(1, "tb_q2core: watchdog (token %s)", tok);
   for (int k = 0; k < `ND; k++)
      if (dac[k] !== 256'd0) $fdisplay(fo, "dac %0d %0d %h", k, `T_PLAYER, dac[k]);   // !==: an X word is logged (and fails)
end
`PROBES
always @(posedge gclk)
   if (u_core.u_sys.tz_s[2] ^ u_core.u_sys.tz_s[1]) $fdisplay(fo, "tz %0d %0d", (($time - 835) / 1670) % 2, $time);

// AXI-Lite master: every handshake is sampled at a rising edge (the values the slave's flops
// see at that edge), so a response in the same cycle as the address is not missed
task automatic axi_w(input logic [31:0] a, input logic [31:0] d);
   bit aw_done = 0, w_done = 0, b_done = 0;
   @(posedge aclk); #1;
   awaddr = a; wdata = d; awvalid = 1; wvalid = 1; bready = 1;
   while (!b_done) begin
      @(posedge aclk);
      if (awvalid && awready) aw_done = 1;
      if (wvalid && wready) w_done = 1;
      if (bvalid && bready) b_done = 1;
      #1;
      if (aw_done) awvalid = 0;
      if (w_done) wvalid = 0;
   end
   bready = 0;
endtask
task automatic axi_r(input logic [31:0] a, output logic [31:0] d);
   bit ar_done = 0, r_done = 0;
   @(posedge aclk); #1;
   araddr = a; arvalid = 1; rready = 1;
   while (!r_done) begin
      @(posedge aclk);
      if (arvalid && arready) ar_done = 1;
      if (rvalid && rready) begin r_done = 1; d = rdata; end
      #1;
      if (ar_done) arvalid = 0;
   end
   rready = 0;
endtask

initial begin
   string vec, out, name; logic [31:0] a, v, st; int bitn, n; longint unsigned T;
   if (!$value$plusargs("VEC=%s", vec)) $fatal(1, "VEC");
   if (!$value$plusargs("OUT=%s", out)) $fatal(1, "OUT");
   void'($value$plusargs("ADCLO=%d", adcwin_lo));
   void'($value$plusargs("ADCHI=%d", adcwin_hi));
   void'($value$plusargs("LOOP=%d", loopback));
   fd = $fopen(vec, "r");  fo = $fopen(out, "w");
   repeat (5) @(posedge aclk);
   aresetn = 1;
   repeat (20) @(posedge aclk);
   while (1) begin
      r = $fscanf(fd, "%s", tok);
      if (r != 1) break;
      if (tok == "mark") begin
         r = $fscanf(fd, "%s", name); $fdisplay(fo, "mark %s", name); $fflush(fo);
         $display("tb_q2core: %s at %0t (system time %0d)", name, $time, tsys);
      end else if (tok == "w") begin
         r = $fscanf(fd, "%h %h", a, v); axi_w(a, v);
      end else if (tok == "r") begin
         r = $fscanf(fd, "%h", a); axi_r(a, v); $fdisplay(fo, "rd %h %h", a, v);
      end else if (tok == "p") begin
         r = $fscanf(fd, "%h %d %d", a, bitn, n);
         do axi_r(a, st); while (st[bitn] != n[0]);
      end else if (tok == "n") begin
         r = $fscanf(fd, "%d", n); repeat (n) @(posedge aclk);
      end else if (tok == "a") begin
         r = $fscanf(fd, "%d", n);
         do @(posedge aclk); while (!(((($time - 835) % 3340) >= 200 + 1670 * n) &&
                                      ((($time - 835) % 3340) <= 1470 + 1670 * n)));
      end else if (tok == "g") begin
         r = $fscanf(fd, "%d", T); while (tsys < T) @(posedge aclk);
      end else $fatal(1, "bad token %s", tok);
   end
   $fclose(fo);
   $finish;
end
endmodule

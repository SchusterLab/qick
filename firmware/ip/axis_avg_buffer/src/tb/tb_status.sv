`timescale 1ns/1ps
// Bench for the status register (register 15) of axis_avg_buffer: sticky "trigger lost" and
// "memory wrapped" flags of the accumulated and decimated buffers, read over AXI-lite.
// Bits: 0 avg trigger lost, 1 avg wrapped, 2 buf trigger lost, 3 buf wrapped.
//
// Whole IP (axis_avg_buffer top), N_AVG = 4 (16 windows), N_BUF = 6 (64 samples), window 10:
//   1. armed, 5 triggers well apart                      -> 0x0
//   2. a second trigger 6 clocks into a window           -> 0x5 (both buffers lost it)
//   3. disarmed                                           -> 0x5 (held for reading)
//   4. armed again                                        -> 0x0 (cleared)
//   5. 20 windows (200 samples)                           -> 0xa (both memories wrapped)
//   6. armed again                                        -> 0x0
// Every readout clock the memory writes of both buffers (we, addr, data) are written to
// trace.txt, so run_status.sh can show they are identical to an older version of the IP.
// With an older version (no status) the register reads back as written (0), so step 2 fails.
module tb;
  localparam integer N_AVG = 4, N_BUF = 6, B = 16, L = 10;

  reg axi_clk = 0;  always #5     axi_clk = ~axi_clk;     // 100 MHz
  reg ro_clk = 0;   always #1.628 ro_clk = ~ro_clk;       // 307.2 MHz
  reg m_clk = 0;    always #2     m_clk = ~m_clk;         // 250 MHz
  reg rstn = 0;

  reg  [5:0]  awaddr = 0, araddr = 0;
  reg         awvalid = 0, wvalid = 0, arvalid = 0;
  reg  [31:0] wdata = 0;
  wire        awready, wready, bvalid, arready, rvalid;
  wire [1:0]  bresp, rresp;
  wire [31:0] rdata;
  reg         trigger = 0;
  reg  [31:0] tdata = 0;

  axis_avg_buffer #(.N_AVG(N_AVG), .N_BUF(N_BUF), .B(B)) dut (
    .s_axi_aclk(axi_clk), .s_axi_aresetn(rstn),
    .s_axi_awaddr(awaddr), .s_axi_awprot(3'b0), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
    .s_axi_wdata(wdata), .s_axi_wstrb(4'hf), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
    .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(1'b1),
    .s_axi_araddr(araddr), .s_axi_arprot(3'b0), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
    .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(1'b1),
    .trigger(trigger),
    .s_axis_aclk(ro_clk), .s_axis_aresetn(rstn), .s_axis_tvalid(1'b1), .s_axis_tready(), .s_axis_tdata(tdata),
    .m_axis_aclk(m_clk), .m_axis_aresetn(rstn),
    .m0_axis_tvalid(), .m0_axis_tready(1'b1), .m0_axis_tdata(), .m0_axis_tlast(),
    .m1_axis_tvalid(), .m1_axis_tready(1'b1), .m1_axis_tdata(), .m1_axis_tlast(),
    .m2_axis_tvalid(), .m2_axis_tready(1'b1), .m2_axis_tdata());

  task axi_write(input integer reg_i, input [31:0] d);
    begin
      @(negedge axi_clk); awaddr = reg_i * 4; wdata = d; awvalid = 1; wvalid = 1;
      @(posedge axi_clk); while (!(awready && wready)) @(posedge axi_clk);
      @(negedge axi_clk); awvalid = 0; wvalid = 0;
      repeat (4) @(negedge axi_clk);
    end
  endtask

  task axi_read(input integer reg_i, output [31:0] d);
    begin
      @(negedge axi_clk); araddr = reg_i * 4; arvalid = 1;
      @(posedge axi_clk); while (!arready) @(posedge axi_clk);
      @(negedge axi_clk); arvalid = 0;
      while (!rvalid) @(posedge axi_clk);
      d = rdata;
      repeat (2) @(negedge axi_clk);
    end
  endtask

  // Input stream and memory-write trace (readout clock).
  integer ft;
  always @(posedge ro_clk) tdata <= tdata + 32'h00010001;
  always @(negedge ro_clk) if (rstn)
    $fdisplay(ft, "avg we %b addr %0d di %h  buf we %b addr %0d di %h",
              dut.avg_buffer_i.avg_top_i.avg_i.mem_we_o, dut.avg_buffer_i.avg_top_i.avg_i.mem_addr_o,
              dut.avg_buffer_i.avg_top_i.avg_i.mem_di_o,
              dut.avg_buffer_i.buffer_top_i.buffer_i.mem_we_o, dut.avg_buffer_i.buffer_top_i.buffer_i.mem_addr_o,
              dut.avg_buffer_i.buffer_top_i.buffer_i.mem_di_o);

  task trig(input integer gap);   // 3-clock trigger pulse, then gap readout clocks
    begin
      @(negedge ro_clk); trigger = 1; repeat (3) @(negedge ro_clk); trigger = 0;
      repeat (gap) @(negedge ro_clk);
    end
  endtask

  task arm(input integer on);
    begin axi_write(0, on); axi_write(6, on); repeat (10) @(negedge axi_clk); end
  endtask

  integer nerr = 0, i;
  reg [31:0] st;
  task check(input [31:0] exp, input [8*48-1:0] what);
    begin
      repeat (20) @(negedge axi_clk);
      axi_read(15, st);
      $display("STATUS %0s: read 0x%0h, expected 0x%0h %s", what, st, exp, (st === exp) ? "" : "(MISMATCH)");
      if (st !== exp) nerr = nerr + 1;
    end
  endtask

  initial begin
    ft = $fopen("trace.txt", "w");
    repeat (10) @(negedge axi_clk); rstn = 1; repeat (10) @(negedge axi_clk);
    axi_write(1, 0); axi_write(2, L); axi_write(7, 0); axi_write(8, L); axi_write(12, 0);
    arm(1);
    for (i = 0; i < 5; i = i + 1) trig(40);
    check(32'h0, "1. triggers well apart");
    trig(3); trig(40);                       // second rising edge 6 clocks after the first
    check(32'h5, "2. trigger 6 clocks into a window");
    arm(0);
    check(32'h5, "3. disarmed");
    arm(1);
    check(32'h0, "4. armed again");
    for (i = 0; i < 20; i = i + 1) trig(40);
    check(32'ha, "5. 20 windows of 10 into 16 / 64 entries");
    arm(0); arm(1);
    check(32'h0, "6. armed again");
    $display("RESULT mismatches=%0d", nerr);
    if (nerr == 0) $display("PASS"); else $display("FAIL");
    $fclose(ft);
    $finish;
  end
endmodule

`timescale 1fs/1fs
`include "_qproc_defines.svh"
// Latency vs start / reset-release bench (Task B): tProc (lab RTL, TIME_SYNC_PERIOD `TSP) -> wave port 0 ->
// cdcsync (fifo_dc_axi_xpm, dac2 -> dac0 at 599.04 MHz) and trigger port 10 -> 2-FF synchronizer_n (adc2 307.2 MHz),
// as in r31 and the baseline. Clocks phase-locked, 28 t_clk = 39 gen = 20 adc = 65.104 ns, exact in fs.
module tb;
  localparam longint TH = 1162590, CH = 2325180, GH = 834680, AH = 1627626, T = 2*TH;
  localparam int NTRIG = 20, NW = 16;
  longint phg, pha, php, rel, sd;
  reg tclk = 0, cclk = 0, pclk = 0, gclk = 0, aclk = 0;
  initial begin
    if (!$value$plusargs("PHG=%d", phg)) phg = 0;
    if (!$value$plusargs("PHA=%d", pha)) pha = 0;
    if (!$value$plusargs("PHP=%d", php)) php = 0;
    if (!$value$plusargs("REL=%d", rel)) rel = 0;
    if (!$value$plusargs("SD=%d", sd)) sd = 0;
    $display("ARGS PHG=%0d PHA=%0d PHP=%0d REL=%0d SD=%0d TSP=%0d", phg, pha, php, rel, sd, `TSP);
  end
  always #(TH) tclk = ~tclk;
  always #(CH) cclk = ~cclk;
  initial begin #1; #(phg); forever #(GH) gclk = ~gclk; end
  initial begin #1; #(pha); forever #(AH) aclk = ~aclk; end
  initial begin #1; #(php); forever #(64'd5000000) pclk = ~pclk; end
  reg rstn = 0;
  TYPE_IF_AXI_REG axi();
  wire trig [NTRIG]; wire dvalid [1]; wire [7:0] ddata [1];
  wire [167:0] wdata [NW]; wire wvalid [NW]; wire wready [NW];
  genvar g;
  generate for (g = 0; g < NW; g++) begin : RDY assign wready[g] = 1'b1; end endgenerate
  wire in_valid [1]; wire [63:0] in_data [1];
  assign in_valid[0] = 1'b0; assign in_data[0] = 64'd0;
  wire [31:0] qdt [2]; assign qdt[0] = 0; assign qdt[1] = 0;
  wire [47:0] time_abs;
  qick_processor #(
    .TIME_SYNC_PERIOD(`TSP),
    .DEBUG(0), .DUAL_CORE(0), .LFSR(1), .DIVIDER(1), .ARITH(0), .TIME_READ(1),
    .FIFO_DEPTH(9), .PMEM_AW(12), .DMEM_AW(14), .WMEM_AW(10), .REG_AW(4),
    .IN_PORT_QTY(1), .OUT_TRIG_QTY(NTRIG), .OUT_DPORT_QTY(1), .OUT_DPORT_DW(8), .OUT_WPORT_QTY(NW)
  ) DUT (
    .t_clk_i(tclk), .t_rst_ni(rstn), .c_clk_i(cclk), .c_rst_ni(rstn), .ps_clk_i(pclk), .ps_rst_ni(rstn),
    .ext_flag_i(1'b0), .proc_start_i(1'b0), .proc_stop_i(1'b0),
    .core_start_i(1'b0), .core_stop_i(1'b0), .time_rst_i(1'b0), .time_init_i(1'b0),
    .time_updt_i(1'b0), .time_updt_dt_i(32'd0), .time_abs_o(time_abs),
    .periph_a_dt_o(), .periph_b_dt_o(), .periph_c_dt_o(), .periph_d_dt_o(), .periph_op_o(),
    .qnet_en_o(), .qnet_rdy_i(1'b1), .qnet_dt_i(qdt), .qnet_vld_i(1'b0), .qnet_flag_i(1'b0),
    .qcom_en_o(), .qcom_rdy_i(1'b1), .qcom_dt_i(qdt), .qcom_vld_i(1'b0), .qcom_flag_i(1'b0),
    .qp1_en_o(), .qp1_rdy_i(1'b1), .qp1_dt_i(qdt), .qp1_vld_i(1'b0), .qp1_flag_i(1'b0),
    .qp2_en_o(), .qp2_rdy_i(1'b1), .qp2_dt_i(qdt), .qp2_vld_i(1'b0),
    .s_dma_axis_tdata_i(256'd0), .s_dma_axis_tlast_i(1'b0), .s_dma_axis_tvalid_i(1'b0),
    .s_dma_axis_tready_o(), .m_dma_axis_tdata_o(), .m_dma_axis_tlast_o(),
    .m_dma_axis_tvalid_o(), .m_dma_axis_tready_i(1'b1),
    .IF_s_axireg(axi),
    .port_tvalid_i(in_valid), .port_tdata_i(in_data),
    .port_trig_o(trig), .port_tvalid_o(dvalid), .port_tdata_o(ddata),
    .m_axis_tdata(wdata), .m_axis_tvalid(wvalid), .m_axis_tready(wready),
    .dport_di(4'd0), .ps_debug_do(), .t_debug_do(), .t_fifo_do(), .c_time_usr_do(),
    .c_debug_do(), .c_time_ref_do(), .c_proc_do(), .c_port_do(), .c_core_do()
  );
  initial begin
    axi.axi_awvalid = 0; axi.axi_wvalid = 0; axi.axi_bready = 1;
    axi.axi_arvalid = 0; axi.axi_rready = 1; axi.axi_awprot = 0; axi.axi_arprot = 0;
    axi.axi_wstrb = 4'hf; axi.axi_awaddr = 0; axi.axi_araddr = 0; axi.axi_wdata = 0;
  end
  task automatic axi_write(input [5:0] addr, input [31:0] data);
    @(posedge pclk); #1;
    axi.axi_awaddr = addr; axi.axi_wdata = data; axi.axi_awvalid = 1; axi.axi_wvalid = 1;
    do @(posedge pclk); while (!(axi.axi_awready && axi.axi_wready));
    #1; axi.axi_awvalid = 0; axi.axi_wvalid = 0;
    do @(posedge pclk); while (!axi.axi_bvalid);
  endtask
  task automatic axi_read(input [5:0] addr, output [31:0] data);
    @(posedge pclk); #1;
    axi.axi_araddr = addr; axi.axi_arvalid = 1;
    do @(posedge pclk); while (!axi.axi_arready);
    #1; axi.axi_arvalid = 0;
    while (!axi.axi_rvalid) @(posedge pclk);
    data = axi.axi_rdata;
  endtask

  // cdcsync as in axis_cdcsync_v1 (one channel): {valid, data} through fifo_dc_axi_xpm, read whenever not empty
  wire [168:0] cdc_dout; wire cdc_full, cdc_empty;
  fifo_dc_axi_xpm #(.B(169), .N(16)) CDC (.wr_rstn(rstn), .wr_clk(tclk), .rd_rstn(rstn), .rd_clk(gclk),
     .wr_en(wvalid[0]), .din({wvalid[0], wdata[0]}), .rd_en(1'b1), .dout(cdc_dout), .full(cdc_full), .empty(cdc_empty));
  wire gvalid = cdc_dout[168] & ~cdc_empty;
  // trigger as in axis_avg_buffer / axis_weighted_buffer: synchronizer_n N=2 on s_axis_aclk
  wire trig_rs;
  synchronizer_n #(.N(2)) TRS (.rstn(rstn), .clk(aclk), .data_in(trig[10]), .data_out(trig_rs));
  longint tcnt = 0; reg trig_q = 0, trs_q = 0; int np = 0, nw = 0, nz = 0;
  always @(posedge tclk) begin
    tcnt <= tcnt + 1;
    trig_q <= trig[10];
    if (trig[10] && !trig_q) begin $display("Z %0d %0d", nz, tcnt); nz++; end
  end
  always @(posedge gclk) if (rstn && gvalid) begin $display("P %0d %0d", np, $time); np++; end
  always @(posedge aclk) begin
    trs_q <= trig_rs;
    if (trig_rs && !trs_q) begin $display("W %0d %0d", nw, $time); nw++; end
  end
  initial begin
    $readmemh("prog.mem", DUT.CORE_0.CORE_MEM.P_MEM.RAM);
    $readmemh("wave.mem", DUT.CORE_0.CORE_MEM.W_MEM.RAM);
    $readmemh("dmem.mem", DUT.CORE_0.CORE_MEM.D_MEM.RAM);
    #(64'd200000000 + rel); rstn = 1;
    #(64'd2000000000);
    axi_write(6'd4, 32'd0);
    repeat (10) @(posedge pclk);
    #(sd);
    axi_write(6'd0, 32'd4);                     // PROC_START
    #(64'd10000000000);
    $display("END np=%0d nw=%0d nz=%0d", np, nw, nz);
    $finish;
  end
endmodule

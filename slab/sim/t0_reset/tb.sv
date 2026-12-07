`timescale 1ps/1ps
`include "_qproc_defines.svh"
// t0-reset bench (from the loop-lead bench): how far ahead of its time the core pushes each wave-port-0 and -4
// entry (the library's phase resets at T0 and the shots after them), and
// when the entry leaves the port. Stock 216 clocks: t_clk 430.08, c_clk t_clk/2.
module tb;
  localparam real T_HALF = 1162.6, C_HALF = 2325.2, P_HALF = 5000.0;
  localparam int NTRIG = 20, NW = 16, PW = 4;
  reg tclk = 0, cclk = 0, pclk = 0;
  always #(T_HALF) tclk = ~tclk;
  always #(C_HALF) cclk = ~cclk;
  always #(P_HALF) pclk = ~pclk;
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
  // every push into the queues of wave ports 0 and 4: entry time and the t_clk time at that moment, and when it leaves
  wire push0 = DUT.DISPATCHER.WAVE_PORT[0].wave_fifo_inst.push_i;
  wire push4 = DUT.DISPATCHER.WAVE_PORT[PW].wave_fifo_inst.push_i;
  always @(posedge cclk) if (rstn && (push0 || push4))
    $display("PUSH port=%0d entry=%0d now=%0d lead=%0d", push0 ? 0 : PW, $signed(DUT.DISPATCHER.c_fifo_time_in_r), time_abs,
             $signed(DUT.DISPATCHER.c_fifo_time_in_r) - $signed({1'b0,time_abs}));
  always @(posedge tclk) if (rstn && wvalid[0]) $display("OUT port=0 now=%0d", time_abs);
  always @(posedge tclk) if (rstn && wvalid[PW]) $display("OUT port=%0d now=%0d", PW, time_abs);
`ifdef LAB
  reg [2:0] late_q = 0;
  always @(posedge tclk) begin
    if (DUT.DISPATCHER.LATE.late_r != late_q) $display("LATEFLAG %b first=%h now=%0d", DUT.DISPATCHER.LATE.late_r, DUT.DISPATCHER.LATE.first_r, time_abs);
    late_q <= DUT.DISPATCHER.LATE.late_r;
  end
`endif
  integer run_ns; reg [31:0] rd;
  initial begin
    if (!$value$plusargs("RUN_NS=%d", run_ns)) run_ns = 20000;
    $readmemh("prog.mem", DUT.CORE_0.CORE_MEM.P_MEM.RAM);
    $readmemh("wave.mem", DUT.CORE_0.CORE_MEM.W_MEM.RAM);
    $readmemh("dmem.mem", DUT.CORE_0.CORE_MEM.D_MEM.RAM);
    #200000; rstn = 1;
    #2000000;
    axi_write(6'd4, 32'd0);
    #100000;
    axi_write(6'd0, 32'd4);                     // PROC_START
    #(run_ns * 1000.0);
    axi_read(6'd36, rd);
    $display("END REG9=%08h", rd);
    $finish;
  end
endmodule

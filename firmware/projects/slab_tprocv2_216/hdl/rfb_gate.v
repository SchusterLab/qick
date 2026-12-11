// Lab ZCU216 firmware: output gate for the RF-board (QICK box) connector pins.
//
// Every FPGA output that goes to the RF board passes through an OBUFT here.
// The outputs are driven only when
//     enable = sw_en & (present | bypass)
// and are high-impedance otherwise, including after reset (sw_en and bypass
// reset to 0 in rfb_gate_gpio). Inputs from the RF board are not gated.
//
// present: the RF main board drives FANFAILn_1V8 (ADCIO_04) and OVERTEMPn_1V8
// (ADCIO_05) through a level translator; both are high when the board is
// powered and no alarm is raised. On a bare ZCU216 the pins float and the
// PULLDOWN in ios.xdc makes them read 0. present = either line high.
//
// status (to rfb_gate_gpio channel 2):
//   bit 0  present (after a 2-flop synchroniser)
//   bit 1  FANFAILn_1V8 as read
//   bit 2  OVERTEMPn_1V8 as read
//   bit 3  outputs enabled
module rfb_gate (
    input  wire       clk,          // AXI clock of rfb_gate_gpio
    input  wire [1:0] ctrl,         // bit 0 sw_en, bit 1 bypass (rfb_gate_gpio channel 1)
    output wire [3:0] status,
    input  wire       FANFAILn_1V8,
    input  wire       OVERTEMPn_1V8,

    // from the design
    input  wire       DB_1V8_BRD_SEL_i,
    input  wire       DB_1V8_BRD_SEL_SEL0_i,
    input  wire       DB_1V8_BRD_SEL_SEL1_i,
    input  wire       DB_1V8_BRD_SEL_SEL2_i,
    input  wire       DB_1V8_PE_SI_i,
    (* X_INTERFACE_IGNORE = "true" *) input  wire       DB_1V8_PE_CLK_i,
    input  wire [0:0] DB_1V8_PE_LE_i,
    input  wire       DB_1V8_SDI_i,
    (* X_INTERFACE_IGNORE = "true" *) input  wire       DB_1V8_SER_CLK_i,
    input  wire       DB_1V8_CSn_i,
    input  wire       DB_1V8_SEL0_i,
    input  wire       DB_1V8_SEL1_i,
    input  wire       DB_1V8_SEL2_i,
    (* X_INTERFACE_IGNORE = "true" *) input  wire       DAC_1V8_BIAS_SCLK_i,
    input  wire       DAC_1V8_BIAS_SDIN_i,
    input  wire [0:0] DAC_1V8_BIAS_CLRn_i,
    input  wire       DAC_1V8_BIAS_SYNCn_i,
    input  wire       DAC_1V8_BIAS_S0_i,
    input  wire       DAC_1V8_BIAS_S1_i,
    input  wire       DAC_1V8_BIAS_S2_i,
    input  wire [0:0] DAC_1V8_BIAS_SWEN_i,
    (* X_INTERFACE_IGNORE = "true" *) input  wire       TWOMHZ_1V8_PWR_SYNC_i,
    input  wire       SPARE0_1V8_i,
    input  wire       SPARE1_1V8_i,
    input  wire       SPARE2_1V8_i,
    input  wire       SPARE3_1V8_i,
    input  wire       SPARE4_1V8_i,

    // to the pins
    output wire       DB_1V8_BRD_SEL,
    output wire       DB_1V8_BRD_SEL_SEL0,
    output wire       DB_1V8_BRD_SEL_SEL1,
    output wire       DB_1V8_BRD_SEL_SEL2,
    output wire       DB_1V8_PE_SI,
    (* X_INTERFACE_IGNORE = "true" *) output wire       DB_1V8_PE_CLK,
    output wire [0:0] DB_1V8_PE_LE,
    output wire       DB_1V8_SDI,
    (* X_INTERFACE_IGNORE = "true" *) output wire       DB_1V8_SER_CLK,
    output wire       DB_1V8_CSn,
    output wire       DB_1V8_SEL0,
    output wire       DB_1V8_SEL1,
    output wire       DB_1V8_SEL2,
    (* X_INTERFACE_IGNORE = "true" *) output wire       DAC_1V8_BIAS_SCLK,
    output wire       DAC_1V8_BIAS_SDIN,
    output wire [0:0] DAC_1V8_BIAS_CLRn,
    output wire       DAC_1V8_BIAS_SYNCn,
    output wire       DAC_1V8_BIAS_S0,
    output wire       DAC_1V8_BIAS_S1,
    output wire       DAC_1V8_BIAS_S2,
    output wire [0:0] DAC_1V8_BIAS_SWEN,
    (* X_INTERFACE_IGNORE = "true" *) output wire       TWOMHZ_1V8_PWR_SYNC,
    output wire       SPARE0_1V8,
    output wire       SPARE1_1V8,
    output wire       SPARE2_1V8,
    output wire       SPARE3_1V8,
    output wire       SPARE4_1V8
);

(* ASYNC_REG = "TRUE" *) reg [1:0] s0 = 2'b00, s1 = 2'b00;
always @(posedge clk) begin
    s0 <= {OVERTEMPn_1V8, FANFAILn_1V8};
    s1 <= s0;
end
wire present = s1[0] | s1[1];

// registered, so the tri-state controls come from flops; reset value: off
reg en = 1'b0;
always @(posedge clk) en <= ctrl[0] & (present | ctrl[1]);

assign status = {en, s1[1], s1[0], present};

localparam N = 27;
wire [N-1:0] d = {DB_1V8_BRD_SEL_i, DB_1V8_BRD_SEL_SEL0_i, DB_1V8_BRD_SEL_SEL1_i, DB_1V8_BRD_SEL_SEL2_i,
                  DB_1V8_PE_SI_i, DB_1V8_PE_CLK_i, DB_1V8_PE_LE_i[0], DB_1V8_SDI_i, DB_1V8_SER_CLK_i,
                  DB_1V8_CSn_i, DB_1V8_SEL0_i, DB_1V8_SEL1_i, DB_1V8_SEL2_i,
                  DAC_1V8_BIAS_SCLK_i, DAC_1V8_BIAS_SDIN_i, DAC_1V8_BIAS_CLRn_i[0], DAC_1V8_BIAS_SYNCn_i,
                  DAC_1V8_BIAS_S0_i, DAC_1V8_BIAS_S1_i, DAC_1V8_BIAS_S2_i, DAC_1V8_BIAS_SWEN_i[0],
                  TWOMHZ_1V8_PWR_SYNC_i, SPARE0_1V8_i, SPARE1_1V8_i, SPARE2_1V8_i, SPARE3_1V8_i, SPARE4_1V8_i};
wire [N-1:0] o;
assign {DB_1V8_BRD_SEL, DB_1V8_BRD_SEL_SEL0, DB_1V8_BRD_SEL_SEL1, DB_1V8_BRD_SEL_SEL2,
        DB_1V8_PE_SI, DB_1V8_PE_CLK, DB_1V8_PE_LE[0], DB_1V8_SDI, DB_1V8_SER_CLK,
        DB_1V8_CSn, DB_1V8_SEL0, DB_1V8_SEL1, DB_1V8_SEL2,
        DAC_1V8_BIAS_SCLK, DAC_1V8_BIAS_SDIN, DAC_1V8_BIAS_CLRn[0], DAC_1V8_BIAS_SYNCn,
        DAC_1V8_BIAS_S0, DAC_1V8_BIAS_S1, DAC_1V8_BIAS_S2, DAC_1V8_BIAS_SWEN[0],
        TWOMHZ_1V8_PWR_SYNC, SPARE0_1V8, SPARE1_1V8, SPARE2_1V8, SPARE3_1V8, SPARE4_1V8} = o;

genvar k;
generate for (k = 0; k < N; k = k + 1) begin : g
    OBUFT ob (.O(o[k]), .I(d[k]), .T(~en));
end endgenerate

endmodule

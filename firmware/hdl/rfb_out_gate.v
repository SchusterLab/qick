`timescale 1ns / 1ps
// Output enable for the RF-board control lines of the ZCU216 RF-board design.
//
// Every listed output to the RF-board connectors goes through an OBUFT. The
// outputs are driven only while en is 1 and are high-impedance otherwise,
// as they are before the FPGA is configured. en comes from a GPIO that resets
// to 0, so after configuration (and after a PL reset) nothing is driven onto
// the RF-board connectors until software enables it; the QICK library does so
// when it initializes the RF board. No register or delay: while en is 1 each
// output equals its input.
module rfb_out_gate (
    input  wire [0:0] en,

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
    (* X_INTERFACE_IGNORE = "true" *) output wire       TWOMHZ_1V8_PWR_SYNC
);

localparam N = 22;
wire [N-1:0] d = {DB_1V8_BRD_SEL_i, DB_1V8_BRD_SEL_SEL0_i, DB_1V8_BRD_SEL_SEL1_i, DB_1V8_BRD_SEL_SEL2_i,
                  DB_1V8_PE_SI_i, DB_1V8_PE_CLK_i, DB_1V8_PE_LE_i[0], DB_1V8_SDI_i, DB_1V8_SER_CLK_i,
                  DB_1V8_CSn_i, DB_1V8_SEL0_i, DB_1V8_SEL1_i, DB_1V8_SEL2_i,
                  DAC_1V8_BIAS_SCLK_i, DAC_1V8_BIAS_SDIN_i, DAC_1V8_BIAS_CLRn_i[0], DAC_1V8_BIAS_SYNCn_i,
                  DAC_1V8_BIAS_S0_i, DAC_1V8_BIAS_S1_i, DAC_1V8_BIAS_S2_i, DAC_1V8_BIAS_SWEN_i[0],
                  TWOMHZ_1V8_PWR_SYNC_i};
wire [N-1:0] o;
assign {DB_1V8_BRD_SEL, DB_1V8_BRD_SEL_SEL0, DB_1V8_BRD_SEL_SEL1, DB_1V8_BRD_SEL_SEL2,
        DB_1V8_PE_SI, DB_1V8_PE_CLK, DB_1V8_PE_LE[0], DB_1V8_SDI, DB_1V8_SER_CLK,
        DB_1V8_CSn, DB_1V8_SEL0, DB_1V8_SEL1, DB_1V8_SEL2,
        DAC_1V8_BIAS_SCLK, DAC_1V8_BIAS_SDIN, DAC_1V8_BIAS_CLRn[0], DAC_1V8_BIAS_SYNCn,
        DAC_1V8_BIAS_S0, DAC_1V8_BIAS_S1, DAC_1V8_BIAS_S2, DAC_1V8_BIAS_SWEN[0],
        TWOMHZ_1V8_PWR_SYNC} = o;

genvar k;
generate for (k = 0; k < N; k = k + 1) begin : g
    OBUFT ob (.O(o[k]), .I(d[k]), .T(~en[0]));
end endgenerate

endmodule

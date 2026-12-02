// Envelope memory of axis_sg_b_v1: 2^N words of 16 samples {Q16, I16} (512 bits), written
// per byte (one lane's 32 bits = 4 byte enables), read once per clock.
// MEM selects the primitive: "auto" (by depth, the configurator's rule: N <= 6 LUT RAM,
// N = 7..9 block RAM, N >= 10 UltraRAM), "ultra", "block" or "distributed".
// Read latency is the same for every type: raddr -> rdata 6 clocks (2 address registers,
// READ_LATENCY_B 3, 1 fabric register), so the core's ENV_LAT and the player offsets do not
// change with the type.
`timescale 1ns/1ps
module sg_b_envmem #(
   parameter N   = 12,
   parameter L   = 16,
   parameter MEM = "auto"
)(
   input  wire               clk,
   input  wire               we,
   input  wire [L*4-1:0]     be,       // byte enables
   input  wire [N-1:0]       waddr,
   input  wire [L*32-1:0]    wdata,
   input  wire [N-1:0]       raddr,
   output reg  [L*32-1:0]    rdata
);
localparam PRIM = (MEM != "auto") ? MEM : (N <= 6) ? "distributed" : (N <= 9) ? "block" : "ultra";
reg  [N-1:0]    ra1, ra2;
wire [L*32-1:0] q;
always @(posedge clk) begin ra1 <= raddr; ra2 <= ra1; rdata <= q; end
xpm_memory_sdpram #(
   .ADDR_WIDTH_A(N), .ADDR_WIDTH_B(N), .AUTO_SLEEP_TIME(0), .BYTE_WRITE_WIDTH_A(8),
   .CASCADE_HEIGHT(0), .CLOCKING_MODE("common_clock"), .ECC_MODE("no_ecc"),
   .MEMORY_INIT_FILE("none"), .MEMORY_INIT_PARAM("0"), .MEMORY_OPTIMIZATION("true"),
   .MEMORY_PRIMITIVE(PRIM), .MEMORY_SIZE((1<<N)*L*32), .MESSAGE_CONTROL(0),
   .READ_DATA_WIDTH_B(L*32), .READ_LATENCY_B(3), .READ_RESET_VALUE_B("0"),
   .RST_MODE_A("SYNC"), .RST_MODE_B("SYNC"), .SIM_ASSERT_CHK(0), .USE_EMBEDDED_CONSTRAINT(0),
   .USE_MEM_INIT(0), .WAKEUP_TIME("disable_sleep"), .WRITE_DATA_WIDTH_A(L*32),
   .WRITE_MODE_B("read_first")
) mem_i (
   .clka(clk), .ena(we), .wea(be), .addra(waddr), .dina(wdata), .injectdbiterra(1'b0),
   .injectsbiterra(1'b0),
   .clkb(clk), .enb(1'b1), .addrb(ra2), .doutb(q), .regceb(1'b1), .rstb(1'b0),
   .sleep(1'b0), .dbiterrb(), .sbiterrb());
endmodule

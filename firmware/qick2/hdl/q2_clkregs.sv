// QICK II top, [clocks] tile_sync: registers of the clock tree (q2_clktree), region 6 of the window.
//
//   0x00 ID      r   0x51324354 ("Q2CT")
//   0x04 STATUS  r   [0] MMCM locked, [1] G and R run (their reset is released), [2] divider started on a
//                    SYSREF edge, [3] SYSREF edges arriving, [4] PL_CLK present, [5] slip: a SYSREF edge at
//                    another phase of the divider, [6] the lock was lost, [15:8] locks since the load.
//                    [5] and [6] stay until the next reset of the tree. Without PL_CLK [2], [3] and [5] are old.
//   0x08 CTRL    w   [0] reset the divider and the MMCM (every block on G and R is reset with them)
//   0x40..0x7C   rw  16 words for software, zero after a load: the library notes the last tile sync here,
//                    so that a process that attaches to the image later finds it
`timescale 1ns/1ps
module q2_clkregs (
   input  wire          aclk,
   input  wire          aresetn,
   input  wire [15:0]   s_awaddr,
   input  wire          s_awvalid,
   output reg           s_awready,
   input  wire [31:0]   s_wdata,
   input  wire [3:0]    s_wstrb,
   input  wire          s_wvalid,
   output reg           s_wready,
   output wire [1:0]    s_bresp,
   output reg           s_bvalid,
   input  wire          s_bready,
   input  wire [15:0]   s_araddr,
   input  wire          s_arvalid,
   output reg           s_arready,
   output reg  [31:0]   s_rdata,
   output wire [1:0]    s_rresp,
   output reg           s_rvalid,
   input  wire          s_rready,
   input  wire [15:0]   status,
   output reg           rst_req = 1'b0
);
assign s_bresp = 2'b00;
assign s_rresp = 2'b00;
(* ram_style = "distributed" *) reg [31:0] note [0:15];
initial for (int i = 0; i < 16; i++) note[i] = 32'd0;
wire take = s_awvalid && s_wvalid && !s_awready && !s_bvalid;
always_ff @(posedge aclk) if (aresetn && take && s_awaddr[7:6] == 2'b01) note[s_awaddr[5:2]] <= s_wdata;
always_ff @(posedge aclk) begin
   rst_req <= 1'b0;
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
   end else begin
      s_awready <= take; s_wready <= take;
      if (take) begin
         s_bvalid <= 1'b1;
         rst_req <= s_awaddr[7:0] == 8'h08 && s_wdata[0];
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      s_arready <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         s_rdata <= s_araddr[7:6] == 2'b01 ? note[s_araddr[5:2]] : s_araddr[7:0] == 8'h00 ? 32'h5132_4354 :
                    s_araddr[7:0] == 8'h04 ? {16'd0, status} : 32'd0;
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
   end
end
endmodule

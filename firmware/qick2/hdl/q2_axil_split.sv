// QICK II top: one AXI-Lite slave (the PS window M_AXI_Q2) split into NS AXI-Lite
// masters, one per 64 KB region: region r = awaddr[23:16] / araddr[23:16], offset = [15:0].
// One transaction at a time (write or read); the PS issues register accesses one by one,
// so this costs nothing measurable and keeps the logic small. A region with no block
// answers reads with 0xDEADBEEF and writes with OKAY (the description lists the regions).
// Generated designs instantiate it from q2_core (firmware/qick2/q2cfg/gen.py).
`timescale 1ns/1ps
module q2_axil_split #(
   parameter int NS = 4,                    // number of slaves
   parameter logic [NS*8-1:0] REGION = '0   // region number of slave k at [8k +: 8]
)(
   input  wire              aclk,
   input  wire              aresetn,
   // slave port (from the PS)
   input  wire [31:0]       s_awaddr,
   input  wire              s_awvalid,
   output reg               s_awready,
   input  wire [31:0]       s_wdata,
   input  wire [3:0]        s_wstrb,
   input  wire              s_wvalid,
   output reg               s_wready,
   output reg  [1:0]        s_bresp,
   output reg               s_bvalid,
   input  wire              s_bready,
   input  wire [31:0]       s_araddr,
   input  wire              s_arvalid,
   output reg               s_arready,
   output reg  [31:0]       s_rdata,
   output reg  [1:0]        s_rresp,
   output reg               s_rvalid,
   input  wire              s_rready,
   // master ports (16-bit offsets)
   output reg  [NS*16-1:0]  m_awaddr,
   output reg  [NS-1:0]     m_awvalid,
   input  wire [NS-1:0]     m_awready,
   output reg  [NS*32-1:0]  m_wdata,
   output reg  [NS*4-1:0]   m_wstrb,
   output reg  [NS-1:0]     m_wvalid,
   input  wire [NS-1:0]     m_wready,
   input  wire [NS*2-1:0]   m_bresp,
   input  wire [NS-1:0]     m_bvalid,
   output reg  [NS-1:0]     m_bready,
   output reg  [NS*16-1:0]  m_araddr,
   output reg  [NS-1:0]     m_arvalid,
   input  wire [NS-1:0]     m_arready,
   input  wire [NS*32-1:0]  m_rdata,
   input  wire [NS*2-1:0]   m_rresp,
   input  wire [NS-1:0]     m_rvalid,
   output reg  [NS-1:0]     m_rready
);
localparam int SW = (NS > 1) ? $clog2(NS) : 1;

typedef enum logic [2:0] {IDLE, WR, WRESP, RD, RRESP} st_t;
st_t st = IDLE;
logic [SW-1:0] sel;
logic          hit;
logic          aw_done, w_done;

function automatic logic [SW:0] lookup(input logic [7:0] reg_n);
   lookup = '0;
   for (int k = 0; k < NS; k++) if (REGION[8*k +: 8] == reg_n) lookup = {1'b1, SW'(k)};
endfunction

always_ff @(posedge aclk) begin
   if (!aresetn) begin
      st <= IDLE;
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
      m_awvalid <= '0; m_wvalid <= '0; m_bready <= '0; m_arvalid <= '0; m_rready <= '0;
      s_bresp <= 2'b00; s_rresp <= 2'b00; s_rdata <= '0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      case (st)
         IDLE: begin
            if (s_awvalid && s_wvalid) begin
               // take address and data together
               s_awready <= 1'b1; s_wready <= 1'b1;
               {hit, sel} <= lookup(s_awaddr[23:16]);
               if (lookup(s_awaddr[23:16]) >> SW) begin
                  for (int k = 0; k < NS; k++) begin
                     m_awaddr[16*k +: 16] <= s_awaddr[15:0];
                     m_wdata[32*k +: 32]  <= s_wdata;
                     m_wstrb[4*k +: 4]    <= s_wstrb;
                  end
                  m_awvalid[SW'(lookup(s_awaddr[23:16]))] <= 1'b1;
                  m_wvalid[SW'(lookup(s_awaddr[23:16]))]  <= 1'b1;
                  aw_done <= 1'b0; w_done <= 1'b0;
                  st <= WR;
               end else begin
                  s_bresp <= 2'b00; s_bvalid <= 1'b1; st <= WRESP;
               end
            end else if (s_arvalid) begin
               s_arready <= 1'b1;
               {hit, sel} <= lookup(s_araddr[23:16]);
               if (lookup(s_araddr[23:16]) >> SW) begin
                  for (int k = 0; k < NS; k++) m_araddr[16*k +: 16] <= s_araddr[15:0];
                  m_arvalid[SW'(lookup(s_araddr[23:16]))] <= 1'b1;
                  st <= RD;
               end else begin
                  s_rdata <= 32'hDEADBEEF; s_rresp <= 2'b00; s_rvalid <= 1'b1; st <= RRESP;
               end
            end
         end
         WR: begin
            if (m_awvalid[sel] && m_awready[sel]) m_awvalid[sel] <= 1'b0;
            if (m_wvalid[sel] && m_wready[sel])   m_wvalid[sel]  <= 1'b0;
            m_bready[sel] <= 1'b1;
            if (m_bvalid[sel] && m_bready[sel]) begin
               m_bready[sel] <= 1'b0;
               s_bresp <= m_bresp[2*sel +: 2]; s_bvalid <= 1'b1; st <= WRESP;
            end
         end
         WRESP: if (s_bready) begin s_bvalid <= 1'b0; st <= IDLE; end
         RD: begin
            if (m_arvalid[sel] && m_arready[sel]) m_arvalid[sel] <= 1'b0;
            m_rready[sel] <= 1'b1;
            if (m_rvalid[sel] && m_rready[sel]) begin
               m_rready[sel] <= 1'b0;
               s_rdata <= m_rdata[32*sel +: 32]; s_rresp <= m_rresp[2*sel +: 2]; s_rvalid <= 1'b1;
               st <= RRESP;
            end
         end
         RRESP: if (s_rready) begin s_rvalid <= 1'b0; st <= IDLE; end
         default: st <= IDLE;
      endcase
   end
end
endmodule

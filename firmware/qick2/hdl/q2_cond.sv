// QICK II top: the conductor system. A RISC-V core (RISC-Q, generated Verilog; see
// hdl/riscq/) with its program/data RAM, the QICK II registers it sees, the helper
// registers (q2_helper), a loader the PS uses to write the program, and a command output
// that merges in front of the tone players. Everything except the loader and the PS
// registers runs in G.
//
// The core's bus is the measurement harness's (slab/sim/qick2_conductor/rtl/cond_sys.sv,
// whose RAM and I/O logic this follows) with the request and response registered
// (REQ_REG, RSP_REG: the "_rrr" system that routed at 599.04 MHz, +12 ps, out of context).
//
// Core memory map
//   0x8000_0000  RAM, 2**AW bytes (instructions and data; block RAM, read-first)
//   0x1000_0000  registers:
//     0x00 RES_POLL  R  {valid, 15'b0, bits[15:0]} at once
//     0x04 RES_WAIT  R  bits; stalls until the result is valid
//     0x08 TIME      R  system time (G cycles since time zero, q2_sys) [31:0]
//     0x0C TIME_HI   R  [47:32] (read TIME first; TIME_HI is the value latched by it)
//     0x10 RES_HI    R  result bits [31:16] of the latest result (RW = 32; 0 with RW = 16), held
//                       until the next result: read after RES_WAIT / RES_POLL, before RES_ACK
//     0x14 RES_ACK   W  the result is consumed (clears valid)
//     0x18 MARK      W  marker word for the PS (latest value, and a count)
//                    R  the MODE word the PS wrote
//     0x1C DONE      W  end of program (seen by the PS; the core keeps running)
//     0x20..0x34 CMD0..CMD5  W  the player command word being staged (168 bits, LSW first)
//     0x38 PUSH      W  push the staged word to target wdata[7:0]; the write stalls
//                       while the previous push has not left the push register
//     0x3C PUSHED    R  pushes so far
//   0x1000_0100  q2_helper (decoders, LUT, stalling waits; WAIT_UNTIL compares with TIME)
//   0x1000_0200  streams (STREAM = 1: q2_stream.sv lists them; the accesses leave through cs_*)
//
// PS registers (AXI clock)
//   0x00 CTRL    rw [0] run (0: the core is held in reset; the loader works only then)
//   0x04 STATUS  r  [0] running, [1] DONE written since run, [2] loader busy
//   0x08 LADDR   rw RAM byte address for the loader (word aligned)
//   0x0C LDATA   w  write the word at LADDR, then LADDR += 4 (wait for STATUS[2] clear
//                   before the next; it is a handful of AXI clocks)
//   0x10 LREAD   w  read the word at LADDR into RDATA (then LADDR += 4)
//   0x14 RDATA   r
//   0x18 MARK    r  the core's latest MARK word
//   0x1C NMARK   r  MARK writes since run
//   0x20 MODE    rw the word the core reads at MARK
//   0x24 RES     w  result bits [15:0] for the core (a stand-in for the readout's result
//                   until step 3; sets valid)
//   0x28 INFO    r  [7:0] AW, [15:8] helper present
//   0x2C NPUSH   r  pushes so far (crossed)
`timescale 1ns/1ps
module q2_cond #(
   parameter int AW = 14,          // RAM bytes = 2**AW
   parameter int NT = 1,           // tone players
   parameter bit HELPER = 1'b1,
   parameter int RW = 16,          // result word bits: 16, or 32 for more than 16 readouts (RES_HI)
   parameter bit STREAM = 1'b0     // 1: stream registers (q2_stream, COND = 1)
)(
   input  wire            aclk,
   input  wire            aresetn,
   input  wire [15:0]     s_awaddr,
   input  wire            s_awvalid,
   output reg             s_awready,
   input  wire [31:0]     s_wdata,
   input  wire [3:0]      s_wstrb,
   input  wire            s_wvalid,
   output reg             s_wready,
   output wire [1:0]      s_bresp,
   output reg             s_bvalid,
   input  wire            s_bready,
   input  wire [15:0]     s_araddr,
   input  wire            s_arvalid,
   output reg             s_arready,
   output reg  [31:0]     s_rdata,
   output wire [1:0]      s_rresp,
   output reg             s_rvalid,
   input  wire            s_rready,
   input  wire            gclk,
   input  wire            gresetn,
   input  wire [47:0]     t_now,
   // results (step 3: the readout); here also the PS stand-in
   input  wire            res_set_g,
   input  wire [RW-1:0]   res_bits_g,
   // command output (one word at a time) to target m_target (also given one-hot: m_sel,
   // or m_bad for a target >= NT); from an output register stage after the push register
   output reg  [167:0]    m_tdata,
   output reg  [7:0]      m_target,
   output reg  [NT-1:0]   m_sel,
   output reg             m_bad,
   output reg             m_tvalid = 1'b0,
   input  wire            m_tready,     // the target's port took it
   // stream registers (STREAM = 1)
   output wire            cs_rst,
   output wire            cs_req,
   output wire            cs_we,
   output wire [2:0]      cs_addr,
   output wire [31:0]     cs_wdata,
   input  wire            cs_rv,
   input  wire [31:0]     cs_rdata
);
assign s_bresp = 2'b00; assign s_rresp = 2'b00;

// ================================================================ PS side (aclk)
reg run_q = 1'b0;
reg [AW-1:0] laddr = '0;
reg [31:0] ldata, mode_q = 32'd0;
reg [15:0] res_q;
reg ld_tog = 1'b0, lr_tog = 1'b0, res_tog = 1'b0, lwr = 1'b0;
wire l_busy_a, running_a, done_a, ld_done_a;
wire [31:0] rdata_a, mark_a, nmark_a, npush_a;
always_ff @(posedge aclk) begin
   if (!aresetn) begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_bvalid <= 1'b0; s_arready <= 1'b0; s_rvalid <= 1'b0;
      run_q <= 1'b0;
   end else begin
      s_awready <= 1'b0; s_wready <= 1'b0; s_arready <= 1'b0;
      if (s_awvalid && s_wvalid && !s_awready && !s_bvalid) begin
         s_awready <= 1'b1; s_wready <= 1'b1; s_bvalid <= 1'b1;
         case (s_awaddr[7:0])
            8'h00: run_q <= s_wdata[0];
            8'h08: laddr <= s_wdata[AW-1:0];
            8'h0C: begin ldata <= s_wdata; lwr <= 1'b1; ld_tog <= ~ld_tog; end
            8'h10: begin lwr <= 1'b0; ld_tog <= ~ld_tog; end
            8'h20: mode_q <= s_wdata;
            8'h24: begin res_q <= s_wdata[15:0]; res_tog <= ~res_tog; end
            default: ;
         endcase
      end
      if (s_bvalid && s_bready) s_bvalid <= 1'b0;
      if (s_arvalid && !s_arready && !s_rvalid) begin
         s_arready <= 1'b1; s_rvalid <= 1'b1;
         case (s_araddr[7:0])
            8'h00: s_rdata <= {31'd0, run_q};
            8'h04: s_rdata <= {29'd0, l_busy_a, done_a, running_a};
            8'h08: s_rdata <= 32'(laddr);
            8'h14: s_rdata <= rdata_a;
            8'h18: s_rdata <= mark_a;
            8'h1C: s_rdata <= nmark_a;
            8'h20: s_rdata <= mode_q;
            8'h28: s_rdata <= {16'd0, 7'd0, HELPER, 8'(AW)};
            8'h2C: s_rdata <= npush_a;
            default: s_rdata <= 32'd0;
         endcase
      end
      if (s_rvalid && s_rready) s_rvalid <= 1'b0;
      // the loader's address advances when its operation has been done in G
      if (ld_done_a) laddr <= laddr + 4;
   end
end
// loader handshake: ld_tog crosses to G, G does the access and toggles ld_ack back
(* ASYNC_REG = "TRUE" *) reg [2:0] ack_a = 3'b000;
reg ld_ack = 1'b0;
always_ff @(posedge aclk) ack_a <= {ack_a[1:0], ld_ack};
assign ld_done_a = ack_a[2] ^ ack_a[1];
assign l_busy_a = ld_tog ^ ack_a[1];

// ================================================================ G side
// Loader word and PS result word are quasi-static while their toggle crosses; each is taken
// CDLY clocks after its two-flop synchroniser (the player's commit rule), so their data
// routes (AXI-to-G maximum delay 5 ns) land well before the take.
localparam int CDLY = 4, KS = 2 + CDLY;
(* ASYNC_REG = "TRUE" *) reg [2:0] run_s = 3'b000;
(* ASYNC_REG = "TRUE" *) reg [1:0] ld_a = 2'b00, res_a = 2'b00;
reg [KS:0] ld_s = '0, res_s = '0;
always_ff @(posedge gclk) begin
   run_s <= {run_s[1:0], run_q};
   ld_a  <= {ld_a[0], ld_tog};
   res_a <= {res_a[0], res_tog};
   ld_s  <= {ld_s[KS-1:0], ld_a[1]};
   res_s <= {res_s[KS-1:0], res_a[1]};
end
reg rst = 1'b1;
always_ff @(posedge gclk) rst <= !gresetn || !run_s[2];
wire ld_ev  = ld_s[KS] ^ ld_s[KS-1];
wire ld_req = ld_ev && rst;          // the loader reaches the RAM only while the core is held

// core
logic        i_req, i_gnt, i_rvalid;
logic [31:0] i_addr, i_rdata;
logic        d_req, d_we, d_gnt, d_rvalid;
logic [3:0]  d_be;
logic [31:0] d_addr, d_wdata, d_rdata;
q2_riscq u_core (.clk(gclk), .rst(rst),
   .i_req, .i_addr, .i_gnt, .i_rvalid, .i_rdata,
   .d_req, .d_we, .d_be, .d_addr, .d_wdata, .d_gnt, .d_rvalid, .d_rdata);

// RAM: port A instruction read, port B data read/write (the loader uses port B while held)
localparam int WORDS = 2 ** (AW - 2);
(* ram_style = "block" *) logic [31:0] ram [WORDS];
assign i_gnt = 1'b1;
always_ff @(posedge gclk) begin
   i_rdata  <= ram[i_addr[AW-1:2]];
   i_rvalid <= rst ? 1'b0 : i_req;
end

// data request, registered (REQ_REG)
logic        r_req, r_we, r_gnt;
logic [3:0]  r_be;
logic [31:0] r_addr, r_wdata;
logic busy;
always_ff @(posedge gclk) begin
   if (rst) begin busy <= 1'b0; r_req <= 1'b0; end
   else begin
      r_req <= d_req & d_gnt;
      if (d_req && d_gnt) busy <= 1'b1;
      else if (d_rvalid) busy <= 1'b0;
   end
   if (d_req && d_gnt) begin r_we <= d_we; r_be <= d_be; r_addr <= d_addr; r_wdata <= d_wdata; end
end
assign d_gnt = ~busy | d_rvalid;

logic is_ram, is_io, is_hlp, is_st;
assign is_ram = r_addr[31:28] == 4'h8;
assign is_io  = r_addr[31:28] == 4'h1;
assign is_hlp = is_io & r_addr[8];
assign is_st  = STREAM & is_io & r_addr[9] & ~r_addr[8];

logic        res_v, wait_pend, push_pend, io_rv, ram_rv;
logic [RW-1:0] res_b;
logic [31:0] io_rd, ram_rd, mark_g, nmark_g, npush_g;
logic [15:0] t_hi;
logic        done_g;
wire         res_set = res_set_g | (res_s[KS] ^ res_s[KS-1]);
wire  [RW-1:0] res_bits = res_set_g ? res_bits_g : RW'(res_q);     // res_q: quasi-static (PS stand-in)

// helper
logic h_gnt, h_rvalid, h_pend;
logic [31:0] h_rdata;
logic ack_w;
assign ack_w = r_req & r_gnt & is_io & ~r_addr[8] & ~is_st & r_we & (r_addr[5:2] == 4'd5);
generate if (HELPER) begin : g_hlp
   q2_helper hlp (.clk(gclk), .rst(rst), .req(r_req & is_hlp), .we(r_we),
      .addr(r_addr[5:0]), .wdata(r_wdata), .gnt(h_gnt), .rvalid(h_rvalid), .rdata(h_rdata),
      .res_set(res_set), .res_bits(res_bits[7:0]), .res_clear(ack_w), .time_now(t_now[31:0]));
end else begin : g_nohlp
   assign h_gnt = 1'b1; assign h_rdata = 32'd0;
   always_ff @(posedge gclk) h_rvalid <= r_req & is_hlp & ~rst;
end endgenerate
always_ff @(posedge gclk)
   if (rst) h_pend <= 1'b0;
   else if (h_rvalid) h_pend <= 1'b0;
   else if (r_req && is_hlp && h_gnt) h_pend <= 1'b1;
// The core has one data access outstanding (busy above): a request (r_req) comes two clocks
// after the response to the previous one, and every pending state (wait_pend, h_pend,
// push_pend) ends with that response. So no request meets a pending state and the grant
// needs no term for them (which kept them off the RAM write enable); the bench asserts it.
assign r_gnt = ~is_hlp | h_gnt;
`ifndef SYNTHESIS
always @(posedge gclk)
   if (!rst && r_req && (wait_pend || h_pend || push_pend))
      $error("q2_cond: a request while a response is pending at %0t", $time);
`endif
logic acc;
assign acc = r_req & r_gnt & ~is_hlp & ~is_st;
assign cs_rst = rst;  assign cs_req = r_req & is_st;  assign cs_we = r_we;  assign cs_addr = r_addr[4:2];  assign cs_wdata = r_wdata;
wire st_rv = STREAM & cs_rv;

// port B: the core's data access, or the loader while held
logic [AW-3:0] b_idx;
logic          b_we;
logic [3:0]    b_be;
logic [31:0]   b_wd;
always_comb begin
   if (rst) begin
      b_idx = laddr[AW-1:2]; b_we = ld_req & lwr; b_be = 4'hF; b_wd = ldata;   // quasi-static
   end else begin
      b_idx = r_addr[AW-1:2]; b_we = acc & is_ram & r_we; b_be = r_be; b_wd = r_wdata;
   end
end
always_ff @(posedge gclk) begin
   if (b_we) for (int b = 0; b < 4; b++) if (b_be[b]) ram[b_idx][8*b +: 8] <= b_wd[8*b +: 8];
   ram_rd <= ram[b_idx];
end
// loader completion: one clock after the access (the read data is in ram_rd). A request
// while the core runs is acknowledged and does nothing (RDATA is then meaningless).
reg ld_ev_d = 1'b0;
reg [31:0] rdata_g;
always_ff @(posedge gclk) begin
   ld_ev_d <= ld_ev;
   if (ld_ev_d) begin rdata_g <= ram_rd; ld_ack <= ~ld_ack; end
end

// command staging and push: a push writes the push register (p_*); the output register
// (m_*) takes it when empty, with the target decoded one-hot, so neither the target compare
// nor the players' ready reaches the push logic or the 168-bit enables.
reg [167:0] stage;
reg [167:0] p_tdata; reg [7:0] p_target; reg p_tvalid = 1'b0;
always_ff @(posedge gclk) begin
   if (rst) m_tvalid <= 1'b0;
   else if (m_tvalid) begin if (m_tready) m_tvalid <= 1'b0; end
   else if (p_tvalid) begin
      m_tvalid <= 1'b1; m_tdata <= p_tdata; m_target <= p_target; m_bad <= p_target >= NT;
      for (int k = 0; k < NT; k++) m_sel[k] <= p_target == k;
   end
end
always_ff @(posedge gclk) begin
   if (rst) begin
      res_v <= 1'b0; res_b <= '0; wait_pend <= 1'b0; push_pend <= 1'b0; io_rv <= 1'b0; ram_rv <= 1'b0;
      done_g <= 1'b0; nmark_g <= 32'd0; npush_g <= 32'd0; p_tvalid <= 1'b0;
   end else begin
      io_rv  <= 1'b0;
      ram_rv <= acc & is_ram;
      if (p_tvalid && !m_tvalid) p_tvalid <= 1'b0;          // taken by the output register
      if (res_set) begin res_v <= 1'b1; res_b <= res_bits; end
      if (wait_pend && res_v) begin wait_pend <= 1'b0; io_rv <= 1'b1; io_rd <= {16'b0, res_b[15:0]}; end
      // a pending push completes when the output register is free
      if (push_pend && !p_tvalid) begin
         push_pend <= 1'b0; io_rv <= 1'b1;
         p_tdata <= stage; p_target <= r_wdata[7:0]; p_tvalid <= 1'b1; npush_g <= npush_g + 1;
      end
      if (acc && is_io) begin
         if (!r_we) begin
            case (r_addr[5:2])
               4'd0: begin io_rv <= 1'b1; io_rd <= {res_v, 15'b0, res_b[15:0]}; end
               4'd1: if (res_v) begin io_rv <= 1'b1; io_rd <= {16'b0, res_b[15:0]}; end
                     else wait_pend <= 1'b1;
               4'd2: begin io_rv <= 1'b1; io_rd <= t_now[31:0]; t_hi <= t_now[47:32]; end
               4'd3: begin io_rv <= 1'b1; io_rd <= {16'd0, t_hi}; end
               4'd4: begin io_rv <= 1'b1; io_rd <= (RW > 16) ? 32'(res_b >> 16) : 32'd0; end   // RES_HI
               4'd6: begin io_rv <= 1'b1; io_rd <= mode_q; end                // quasi-static
               4'd15: begin io_rv <= 1'b1; io_rd <= npush_g; end
               default: begin io_rv <= 1'b1; io_rd <= '0; end
            endcase
         end else begin
            case (r_addr[5:2])
               4'd5: begin res_v <= 1'b0; io_rv <= 1'b1; end
               4'd6: begin mark_g <= r_wdata; nmark_g <= nmark_g + 1; io_rv <= 1'b1; end
               4'd7: begin done_g <= 1'b1; io_rv <= 1'b1; end
               4'd8, 4'd9, 4'd10, 4'd11, 4'd12, 4'd13: begin
                  stage[32*(r_addr[5:2] - 4'd8) +: 32] <= r_wdata; io_rv <= 1'b1; end
               4'd14: if (!p_tvalid) begin
                     io_rv <= 1'b1; p_tdata <= stage; p_target <= r_wdata[7:0]; p_tvalid <= 1'b1;
                     npush_g <= npush_g + 1;
                  end else push_pend <= 1'b1;
               default: io_rv <= 1'b1;
            endcase
         end
      end
      if (acc && !is_ram && !is_io) begin io_rv <= 1'b1; io_rd <= '0; end
   end
end

// response, registered (RSP_REG)
logic        m_rvalid;
logic [31:0] m_rdata;
assign m_rvalid = ram_rv | io_rv | h_rvalid | st_rv;
assign m_rdata  = ram_rv ? ram_rd : h_rvalid ? h_rdata : st_rv ? cs_rdata : io_rd;
always_ff @(posedge gclk) begin
   d_rvalid <= rst ? 1'b0 : m_rvalid;
   d_rdata  <= m_rdata;
end

// ================================================================ G -> PS (levels and counts)
(* ASYNC_REG = "TRUE" *) reg [1:0] st_a1 = 2'b00, st_a2 = 2'b00;
always_ff @(posedge aclk) begin st_a1 <= {done_g, ~rst}; st_a2 <= st_a1; end
assign {done_a, running_a} = st_a2;
// mark word, mark count and push count: slow-changing; read through two flops (a value may
// be read mid-change only as a mix of two consecutive values of a count: good enough for
// a status read; the mark word is written before its count changes)
(* ASYNC_REG = "TRUE" *) reg [31:0] mk1, mk2, nm1, nm2, np1, np2;
always_ff @(posedge aclk) begin
   mk1 <= mark_g; mk2 <= mk1; nm1 <= nmark_g; nm2 <= nm1; np1 <= npush_g; np2 <= np1;
end
assign mark_a = mk2; assign nmark_a = nm2; assign npush_a = np2;
assign rdata_a = rdata_g;     // stable when the loader is not busy
endmodule

// The RISC-Q core on the bus above (as slab/sim/qick2_conductor/rtl/wrap_riscq.sv).
module q2_riscq (
   input  logic clk, rst,
   output logic i_req, output logic [31:0] i_addr, input logic i_gnt, i_rvalid, input logic [31:0] i_rdata,
   output logic d_req, d_we, output logic [3:0] d_be, output logic [31:0] d_addr, d_wdata,
   input  logic d_gnt, d_rvalid, input logic [31:0] d_rdata
);
   logic [0:0] a_src, d_src;
   logic [2:0] a_opc, a_par; logic [1:0] a_size;
   always_ff @(posedge clk) if (i_req && i_gnt) d_src <= a_src;
   rq_np_zicond_mulreg core (
      .FetchPlugin_logic_iBus_a_valid(i_req), .FetchPlugin_logic_iBus_a_ready(i_gnt),
      .FetchPlugin_logic_iBus_a_payload_opcode(a_opc), .FetchPlugin_logic_iBus_a_payload_param(a_par),
      .FetchPlugin_logic_iBus_a_payload_source(a_src), .FetchPlugin_logic_iBus_a_payload_address(i_addr),
      .FetchPlugin_logic_iBus_a_payload_size(a_size),
      .FetchPlugin_logic_iBus_d_valid(i_rvalid), .FetchPlugin_logic_iBus_d_ready(),
      .FetchPlugin_logic_iBus_d_payload_opcode(3'd1), .FetchPlugin_logic_iBus_d_payload_param(3'd0),
      .FetchPlugin_logic_iBus_d_payload_source(d_src), .FetchPlugin_logic_iBus_d_payload_size(2'd2),
      .FetchPlugin_logic_iBus_d_payload_denied(1'b0), .FetchPlugin_logic_iBus_d_payload_data(i_rdata),
      .FetchPlugin_logic_iBus_d_payload_corrupt(1'b0),
      .LsuPlugin_logic_dBus_cmd_valid(d_req), .LsuPlugin_logic_dBus_cmd_ready(d_gnt),
      .LsuPlugin_logic_dBus_cmd_payload_write(d_we), .LsuPlugin_logic_dBus_cmd_payload_address(d_addr),
      .LsuPlugin_logic_dBus_cmd_payload_data(d_wdata), .LsuPlugin_logic_dBus_cmd_payload_mask(d_be),
      .LsuPlugin_logic_dBus_rsp_valid(d_rvalid), .LsuPlugin_logic_dBus_rsp_payload_data(d_rdata),
      .clk(clk), .reset(rst));
endmodule

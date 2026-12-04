// Bench for q2_rawcap (firmware/qick2/hdl/q2_rawcap.sv), driven by check_raw.py.
// G = 599.04 MHz, R = G / 2 from the same edges (R rises at every other G rise), g_redge as
// q2_core makes it, t_now_g counting G clocks. The ADC word of every R clock carries its own
// G time: x = {f(t)[79:0], t[47:0]}, t = t_now_g as it is at the R edge that samples x, and
// f a fixed scramble of t (raw_model.word), so the model knows every word from its time.
//   a.txt: commands, run in order on the AXI side:
//     ARM <delta> <len>   START = t_now_g + delta (logged: ARM start len), LEN, then CTRL = 1
//     ABORT               CTRL = 2
//     WAIT <n>            n AXI clocks
//     POLL <bit> <val>    until STATUS[bit] == val (timeout logged)
//     STAT                log STAT status t0 info page
//     DUMP <lo> <hi>      words lo..hi through the data region (PAGE as needed): D w d0 d1 d2 d3
//     END
`timescale 1ns/1ps
module tb_raw;
parameter int    AW = 13, RL = 4;
parameter string MEM = "ultra";
localparam int L = 8;
reg gclk = 0, rclk = 0, aclk = 0, rph = 0;
initial forever begin #0.83475 gclk = 1; rph = ~rph; rclk = rph; #0.83475 gclk = 0; end
always #5.0 aclk = ~aclk;     // 100 MHz (unrelated)
reg g_redge = 0;
always @(posedge gclk) g_redge <= ~rph;     // rph = 0 now: the coming G edge is an R edge
reg [47:0] t_now_g = 0; reg trun = 0;
always @(posedge gclk) if (trun) t_now_g <= t_now_g + 1;
function automatic [L*16-1:0] mkx(input [47:0] t);
   reg [63:0] a, b;
   a = {16'd0, t} * 64'h9E3779B97F4A7C15;
   b = {16'd0, t} * 64'hC2B2AE3D27D4EB4F;
   mkx = {b[63:48], a, t};
endfunction
reg [L*16-1:0] x = 0;
reg [47:0] trec = 0;
always @(posedge rclk) begin
   trec <= t_now_g;            // a record time (the value at this edge)
   x <= mkx(t_now_g + 2);      // sampled by the DUT at the next R edge, when t_now_g is old + 2
end
reg rresetn = 0, aresetn = 0;
reg [15:0] awaddr = 0, araddr = 0, mawaddr = 0, maraddr = 0;
reg awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
reg mawvalid = 0, mwvalid = 0, mbready = 1, marvalid = 0, mrready = 1;
reg [31:0] wdata = 0;
wire awready, wready, bvalid, arready, rvalid; wire [1:0] bresp, rresp; wire [31:0] rdata;
wire mawready, mwready, mbvalid, marready, mrvalid; wire [1:0] mbresp, mrresp; wire [31:0] mrdata;
q2_rawcap #(.L(L), .AW(AW), .MEM(MEM), .RL(RL)) dut (
   .aclk(aclk), .aresetn(aresetn),
   .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready), .s_wdata(wdata), .s_wstrb(4'hF),
   .s_wvalid(wvalid), .s_wready(wready), .s_bresp(bresp), .s_bvalid(bvalid), .s_bready(bready),
   .s_araddr(araddr), .s_arvalid(arvalid), .s_arready(arready), .s_rdata(rdata), .s_rresp(rresp),
   .s_rvalid(rvalid), .s_rready(rready),
   .m_awaddr(mawaddr), .m_awvalid(mawvalid), .m_awready(mawready), .m_wdata(32'd0), .m_wstrb(4'hF),
   .m_wvalid(mwvalid), .m_wready(mwready), .m_bresp(mbresp), .m_bvalid(mbvalid), .m_bready(mbready),
   .m_araddr(maraddr), .m_arvalid(marvalid), .m_arready(marready), .m_rdata(mrdata), .m_rresp(mrresp),
   .m_rvalid(mrvalid), .m_rready(mrready),
   .rclk(rclk), .rresetn(rresetn), .gclk(gclk), .g_redge(g_redge), .t_now_g(t_now_g), .x(x));

task automatic axw(input [15:0] a, input [31:0] d);
   @(posedge aclk); #0.1; awaddr = a; wdata = d; awvalid = 1; wvalid = 1;
   do begin @(posedge aclk); #0.1; end while (!awready);
   awvalid = 0; wvalid = 0;
   while (!bvalid) begin @(posedge aclk); #0.1; end
endtask
task automatic axr(input [15:0] a, output [31:0] d);
   @(posedge aclk); #0.1; araddr = a; arvalid = 1;
   do begin @(posedge aclk); #0.1; end while (!arready);
   arvalid = 0;
   while (!rvalid) begin @(posedge aclk); #0.1; end
   d = rdata;
endtask
task automatic mxr(input [15:0] a, output [31:0] d);
   @(posedge aclk); #0.1; maraddr = a; marvalid = 1;
   do begin @(posedge aclk); #0.1; end while (!marready);
   marvalid = 0;
   while (!mrvalid) begin @(posedge aclk); #0.1; end
   d = mrdata;
endtask

integer fo, fa, rc;
initial begin
   string op; integer p1, p2, n, page, wpp; longint delta; reg [47:0] st; reg [31:0] d, d0, d1, d2, d3, i0, i1;
   fo = $fopen("out.txt", "w");
   fa = $fopen("a.txt", "r");
   wpp = 1 << (14 - $clog2(L / 2));
   page = -1;
   repeat (10) @(posedge aclk);
   aresetn = 1; rresetn = 1;
   @(posedge gclk); trun = 1;
   repeat (20) @(posedge aclk);
   $fwrite(fo, "RT %0d\n", trec);
   axr(16'h14, d); $fwrite(fo, "INFO %0d\n", d);
   axr(16'h10, d); $fwrite(fo, "STAT0 %0d\n", d);
   while (!$feof(fa)) begin
      rc = $fscanf(fa, "%s", op);
      if (rc != 1) continue;
      if (op == "ARM") begin
         rc = $fscanf(fa, "%d %d\n", delta, p2);
         st = t_now_g + delta;
         axw(16'h04, st[31:0]); axw(16'h08, {16'd0, st[47:32]}); axw(16'h0C, p2); axw(16'h00, 1);
         $fwrite(fo, "ARM %0d %0d %0d\n", st, p2, t_now_g);
      end else if (op == "ABORT") begin
         rc = $fscanf(fa, "\n"); axw(16'h00, 2); $fwrite(fo, "ABORT %0d\n", t_now_g);
      end else if (op == "WAIT") begin
         rc = $fscanf(fa, "%d\n", p1); repeat (p1) @(posedge aclk);
      end else if (op == "POLL") begin
         rc = $fscanf(fa, "%d %d\n", p1, p2);
         n = 0;
         do begin axr(16'h10, d); n = n + 1; end while (d[p1] != p2 && n < 100000);
         if (n >= 100000) $fwrite(fo, "POLLTIMEOUT %0d %0d\n", p1, p2);
      end else if (op == "STAT") begin
         rc = $fscanf(fa, "\n");
         axr(16'h10, d); axr(16'h18, i0); axr(16'h1C, i1);
         $fwrite(fo, "STAT %0d %0d\n", d, {i1[15:0], i0});
      end else if (op == "DUMP") begin
         rc = $fscanf(fa, "%d %d\n", p1, p2);
         for (int w = p1; w <= p2; w++) begin
            if (w / wpp != page) begin page = w / wpp; axw(16'h20, page); end
            mxr(16'(16 * (w % wpp) + 0), d0); mxr(16'(16 * (w % wpp) + 4), d1);
            mxr(16'(16 * (w % wpp) + 8), d2); mxr(16'(16 * (w % wpp) + 12), d3);
            $fwrite(fo, "D %0d %0d %0d %0d %0d\n", w, d0, d1, d2, d3);
         end
      end else if (op == "END") begin
         $fwrite(fo, "END\n"); $fclose(fo); $finish;
      end
   end
   $fwrite(fo, "EOF\n"); $fclose(fo); $finish;
end
initial begin #200ms; $display("TIMEOUT"); $finish; end
endmodule

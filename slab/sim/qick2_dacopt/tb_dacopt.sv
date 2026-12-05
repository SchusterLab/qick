// Bench of q2_dacopt + q2_sum (OPT = 1) beside a plain q2_sum (OPT = 0) on the same tone words.
// Commands (VEC): "w ADDR DATA" AXI write, "r ADDR" AXI read (printed), "g N" wait N G clocks,
// "amp N" tone samples uniform in -N..N-1 from now on. Output (OUT), per G clock:
//   "c CLK DIN DOPT DREF CLIPOPT CLIPREF" (hex words), and "a CLK" when an APPLY write ends,
//   "rd ADDR DATA" for reads.
`timescale 1ps/1ps
module tb_dacopt;
localparam int K = 2, L = 16;
reg aclk = 0, gclk = 0, aresetn = 0;
always #5000 aclk = ~aclk;          // 100 MHz
always #930 gclk = ~gclk;           // 537.6 MHz (1.860 ns)
reg [7:0] awaddr = 0, araddr = 0; reg awvalid = 0, wvalid = 0, bready = 1, arvalid = 0, rready = 1;
reg [31:0] wdata = 0;
wire awready, wready, bvalid, arready, rvalid; wire [1:0] bresp, rresp; wire [31:0] rdata;
wire [L*18-1:0] od; wire raw_en, rnd14; wire [L*16-1:0] raw_w;
reg [K*L*16-1:0] din = '0;
wire [L*16-1:0] dopt, dref; wire clip_opt, clip_ref;
q2_dacopt #(.L(L)) u_opt (.aclk(aclk), .aresetn(aresetn), .s_awaddr(awaddr), .s_awvalid(awvalid), .s_awready(awready),
   .s_wdata(wdata), .s_wstrb(4'hF), .s_wvalid(wvalid), .s_wready(wready), .s_bresp(bresp), .s_bvalid(bvalid),
   .s_bready(bready), .s_araddr(araddr), .s_arvalid(arvalid), .s_arready(arready), .s_rdata(rdata), .s_rresp(rresp),
   .s_rvalid(rvalid), .s_rready(rready), .gclk(gclk), .od(od), .raw_en(raw_en), .rnd14(rnd14), .raw_w(raw_w));
q2_sum #(.K(K), .OPT(1)) u_s1 (.clk(gclk), .din(din), .dout(dopt), .clip(clip_opt), .od(od), .raw_en(raw_en), .rnd14(rnd14), .raw_w(raw_w));
q2_sum #(.K(K), .OPT(0)) u_s0 (.clk(gclk), .din(din), .dout(dref), .clip(clip_ref), .od('0), .raw_en(1'b0), .rnd14(1'b0), .raw_w('0));

integer fo, fv, amp = 1000, clk = 0, n, rc;
reg [8*8-1:0] cmd;
reg [31:0] a, d;
always @(posedge gclk) begin
   clk <= clk + 1;
   $fwrite(fo, "c %0d %h %h %h %0d %0d\n", clk, din, dopt, dref, clip_opt, clip_ref);
   for (int j = 0; j < K * L; j++) din[16*j +: 16] <= 16'($urandom_range(0, 2 * amp - 1) - amp);
end
task automatic axw(input [7:0] ad, input [31:0] dt);
   @(posedge aclk); awaddr <= ad; wdata <= dt; awvalid <= 1; wvalid <= 1;
   if (ad == 8'h18) $fwrite(fo, "a %0d\n", clk);   // the write starts (it lands two AXI clocks later)
   do @(posedge aclk); while (!awready);        // the slave raises awready and bvalid together
   awvalid <= 0; wvalid <= 0;
endtask
task automatic axr(input [7:0] ad);
   @(posedge aclk); araddr <= ad; arvalid <= 1;
   do @(posedge aclk); while (!arready);
   arvalid <= 0;                                // arready and rvalid come together
   $fwrite(fo, "rd %h %h\n", ad, rdata);
endtask
initial begin
   string fvn, fon;
   if (!$value$plusargs("VEC=%s", fvn)) fvn = "vec.txt";
   if (!$value$plusargs("OUT=%s", fon)) fon = "out.txt";
   fv = $fopen(fvn, "r"); fo = $fopen(fon, "w");
   process::self().srandom(12345);
   repeat (10) @(posedge aclk);
   aresetn = 1;
   while (!$feof(fv)) begin
      rc = $fscanf(fv, "%s", cmd);
      if (rc != 1) break;
      if (cmd == "w") begin rc = $fscanf(fv, "%h %h", a, d); axw(a[7:0], d); end
      else if (cmd == "r") begin rc = $fscanf(fv, "%h", a); axr(a[7:0]); end
      else if (cmd == "g") begin rc = $fscanf(fv, "%d", n); repeat (n) @(posedge gclk); end
      else if (cmd == "amp") begin rc = $fscanf(fv, "%d", n); amp = n; end
   end
   repeat (20) @(posedge gclk);
   $fclose(fo);
   $finish;
end
endmodule

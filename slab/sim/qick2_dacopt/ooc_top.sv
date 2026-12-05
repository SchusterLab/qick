// Out-of-context wrapper: one channel's sum stage (K tones) with or without the output options.
`timescale 1ns/1ps
module ooc_dacopt #(parameter int K = 2, parameter int OPT = 1) (
   input  wire aclk, input wire aresetn,
   input  wire [7:0] s_awaddr, input wire s_awvalid, output wire s_awready,
   input  wire [31:0] s_wdata, input wire s_wvalid, output wire s_wready,
   output wire s_bvalid, input wire s_bready,
   input  wire [7:0] s_araddr, input wire s_arvalid, output wire s_arready,
   output wire [31:0] s_rdata, output wire s_rvalid, input wire s_rready,
   input  wire gclk, input wire [K*256-1:0] din, output wire [255:0] dout, output wire clip);
wire [16*18-1:0] od; wire raw_en, rnd14; wire [255:0] raw_w; wire [1:0] br, rr;
generate if (OPT) begin : G_opt
   q2_dacopt u_opt (.aclk(aclk), .aresetn(aresetn), .s_awaddr(s_awaddr), .s_awvalid(s_awvalid), .s_awready(s_awready),
      .s_wdata(s_wdata), .s_wstrb(4'hF), .s_wvalid(s_wvalid), .s_wready(s_wready), .s_bresp(br), .s_bvalid(s_bvalid),
      .s_bready(s_bready), .s_araddr(s_araddr), .s_arvalid(s_arvalid), .s_arready(s_arready), .s_rdata(s_rdata),
      .s_rresp(rr), .s_rvalid(s_rvalid), .s_rready(s_rready), .gclk(gclk), .od(od), .raw_en(raw_en), .rnd14(rnd14), .raw_w(raw_w));
end else begin : G_no
   assign od = '0; assign raw_en = 1'b0; assign rnd14 = 1'b0; assign raw_w = '0;
   assign s_awready = 1'b0; assign s_wready = 1'b0; assign s_bvalid = 1'b0; assign s_arready = 1'b0;
   assign s_rdata = '0; assign s_rvalid = 1'b0;
end endgenerate
q2_sum #(.K(K), .OPT(OPT)) u_sum (.clk(gclk), .din(din), .dout(dout), .clip(clip), .od(od), .raw_en(raw_en), .rnd14(rnd14), .raw_w(raw_w));
endmodule

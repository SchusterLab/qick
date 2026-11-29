// Drives a ctrl block (ctrl_sg_v6 or int4 ctrl) from a behavioural copy of fifo_xpm (FWFT + hold register).
// Each queued word: gain = pulse id, addr = 100*id, nsamp from the list. Prints one line per cycle.
module tb;
  reg clk=0, rstn=0;
  always #1 clk = ~clk;
  localparam NW = 9;
  reg [159:0] mem [0:15];
  integer rd=0, wr=0;
  wire empty = (rd==wr);
  wire rd_en;
  wire [159:0] dout_int = mem[rd];
  reg  [159:0] dout_r = 0;
  wire [159:0] dout = (rd_en & ~empty) ? dout_int : dout_r;
  always @(posedge clk) if (rd_en & ~empty) begin dout_r <= dout_int; rd <= rd+1; end
  wire [`NDDS*72-1:0] dds_ctrl; wire [15:0] addr, gain; wire [1:0] src; wire stdy, en;
  `CTRL #(.N(16), .N_DDS(`NDDS)) dut (.rstn(rstn), .clk(clk), .fifo_rd_en_o(rd_en), .fifo_empty_i(empty),
     .fifo_dout_i(dout), .dds_ctrl_o(dds_ctrl), .mem_addr_o(addr), .gain_o(gain), .src_o(src), .stdy_o(stdy), .en_o(en));
  integer lens [0:NW-1];
  integer i, c;
  initial begin
    `LENS
    for (i=0;i<NW;i=i+1) begin
      mem[i] = 0; mem[i][143:128] = lens[i]; mem[i][111:96] = i+1; mem[i][79:64] = 100*(i+1);
    end
    repeat(4) @(posedge clk); rstn = 1;
    @(posedge clk); wr = NW;
    for (c=0;c<70;c=c+1) begin @(negedge clk); $display("cyc %0d en %0d gain %0d addr %0d", c, en, gain, addr); end
    $finish;
  end
endmodule

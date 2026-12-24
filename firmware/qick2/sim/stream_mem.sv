// Memory behind q2_core's stream port in the core bench (run_core.py): 1 KB read bursts from smem.hex
// (32-byte words) after about 1 us, one every 148 ns, with short pauses in the data.
`timescale 1ps/1ps
module stream_mem (input logic [31:0] araddr, input logic arvalid, output logic arready, output logic [255:0] rdata,
                   output logic [1:0] rresp, output logic rlast, output logic rvalid, output logic mclk, output logic mresetn, output logic calib);
initial begin mclk = 0;  mresetn = 0;  calib = 0;  arready = 0;  rvalid = 0;  rlast = 0;  rresp = 0;  #2000000 mresetn = 1;  #1000000 calib = 1; end
always #1500 mclk = ~mclk;
logic [255:0] mem [1 << 14];
initial $readmemh("smem.hex", mem);
logic [31:0] aq [$];  longint tq [$];
always @(posedge mclk) begin
   if (arvalid && arready) begin aq.push_back(araddr);  tq.push_back($time); end
   arready <= #100 calib && aq.size() < 12;
end
initial forever begin
   @(posedge mclk);
   if (aq.size() != 0) begin
      logic [31:0] a;  longint t;
      a = aq.pop_front();  t = tq.pop_front();
      repeat (16) @(posedge mclk);
      while ($time < t + 1000000) @(posedge mclk);
      if (a[9:0] != 0 || a[31:19] != 0) $fatal(1, "stream_mem: address %h", a);
      for (int i = 0; i < 32; i++) begin
         while ($urandom_range(15) == 0) begin rvalid <= #100 0;  @(posedge mclk); end
         rvalid <= #100 1;  rdata <= #100 mem[a[18:5] + i];  rlast <= #100 i == 31;
         @(posedge mclk);
      end
      rvalid <= #100 0;  rlast <= #100 0;
   end
end
endmodule

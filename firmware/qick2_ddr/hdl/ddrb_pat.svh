// Test pattern: a beat (32 bytes) holds eight 32-bit lanes computed from its own byte address and a
// seed. xorshift32 is a bijection, so two addresses never give the same lane 0: address faults show.
function automatic logic [31:0] pat_mix(input logic [31:0] addr, input logic [31:0] seed);
   logic [31:0] v;
   v = {5'd0, addr[31:5]} ^ seed;
   v = v ^ (v << 13);
   v = v ^ (v >> 17);
   v = v ^ (v << 5);
   return v;
endfunction
function automatic logic [255:0] pat_lanes(input logic [31:0] v);
   logic [255:0] c = {32'h9E3779B9, 32'h3C6EF372, 32'hDAA66D2B, 32'h78DDE6E4,
                      32'h1715609D, 32'hB54CDA56, 32'h5384540F, 32'hF1BBCDC8};
   logic [63:0] d;
   for (int i = 0; i < 8; i++) begin
      d = {v, v} << (4*i);
      pat_lanes[32*i +: 32] = d[63:32] ^ c[32*i +: 32];
   end
endfunction

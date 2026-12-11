`timescale 1ns/1ps
// Behavioural stand-in for the Xilinx DDS Compiler instance of axis_signal_gen_v6
// (streaming phase increment and offset, resync, latency 10, 16-bit cos/sin).
// Assumed semantics: on resync the accumulator restarts, so that sample's phase is the
// offset; otherwise acc += pinc and phase = acc + offset. Output = round(32767 * cos/sin).
// The real core's table and Taylor errors (96 dB SFDR) are not modelled.
module dds_compiler_0 (
   input  wire        aclk,
   input  wire        s_axis_phase_tvalid,
   input  wire [71:0] s_axis_phase_tdata,
   output wire        m_axis_data_tvalid,
   output wire [31:0] m_axis_data_tdata
);
   reg [31:0] acc = 0;
   reg [31:0] dly [0:9];
   integer k;
   wire [31:0] pinc = s_axis_phase_tdata[31:0];
   wire [31:0] poff = s_axis_phase_tdata[63:32];
   wire        rsy  = s_axis_phase_tdata[64];
   reg  [31:0] ph;
   real r;
   reg signed [15:0] c, s;
   always @(posedge aclk) begin
      if (rsy) begin acc = 0; end else begin acc = acc + pinc; end
      ph = acc + poff;
      r = ph * 6.283185307179586 / 4294967296.0;
      c = $rtoi(32767.0 * $cos(r) + ((32767.0 * $cos(r)) >= 0 ? 0.5 : -0.5));
      s = $rtoi(32767.0 * $sin(r) + ((32767.0 * $sin(r)) >= 0 ? 0.5 : -0.5));
      dly[0] <= {s, c};
      for (k=1;k<10;k=k+1) dly[k] <= dly[k-1];
   end
   assign m_axis_data_tdata = dly[9];
   assign m_axis_data_tvalid = 1'b1;
endmodule

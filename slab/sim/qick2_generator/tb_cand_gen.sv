`timescale 1ns/1ps
// Loads tab.hex and env.hex through the write ports, plays sched.hex (one line per cycle:
// {valid, sub[3:0], idx}) into cand_gen, dumps dout per cycle and the ramp-end reports.
module tb_cand_gen;
   parameter SR = 0, RAMPS = 0, BB = 0, COMPAT_HALF = 0, GORD = 2, MOD = 0, NC = 700;
   parameter PIPE_IN = 0, PIPE_PH = 0, PIPE_DSP = 0, PIPE_OUT = 0, FOLD_NEG = 0, TAY_DSP = 0, FOLD_DSP = 0, TH_DSP = 0, OS_ENV = 1, OS_DDS = 1, HOLD = 1;
   parameter [31:0] T_START = 0;
   localparam L=16, NE=12, NT=9;
   reg clk=0, rst=1;
   always #0.8346 clk = ~clk;     // 599.04 MHz
   reg [NT+4:0] sched [0:NC-1];
   reg [255:0] tabm [0:(1<<NT)-1];
   reg [79:0] modm [0:NC-1];                 // {amp16, phase32, freq32} per cycle (mod.hex)
   reg [31:0] mod_freq=0, mod_phase=0; reg [15:0] mod_amp=0;
   reg [L*32-1:0] envm [0:(1<<NE)-1];
   reg cmd_valid=0; reg [NT-1:0] cmd_idx=0; reg [3:0] cmd_sub=0;
   reg tab_we=0; reg [NT-1:0] tab_addr=0; reg [255:0] tab_din=0;
   reg env_we=0; reg [NE-1:0] env_waddr=0; reg [L*32-1:0] env_din=0;
   wire [L*16-1:0] dout; wire q_valid; wire [31:0] q;
   cand_gen #(.T_START(T_START), .L(L), .NE(NE), .NT(NT), .SR(SR), .RAMPS(RAMPS), .BB(BB), .COMPAT_HALF(COMPAT_HALF), .GORD(GORD), .MOD(MOD),
      .PIPE_IN(PIPE_IN), .PIPE_PH(PIPE_PH), .PIPE_DSP(PIPE_DSP), .PIPE_OUT(PIPE_OUT), .FOLD_NEG(FOLD_NEG), .TAY_DSP(TAY_DSP), .FOLD_DSP(FOLD_DSP), .TH_DSP(TH_DSP), .OS_ENV(OS_ENV), .OS_DDS(OS_DDS), .HOLD(HOLD)) dut (
      .clk(clk), .rst(rst), .cmd_valid(cmd_valid), .cmd_idx(cmd_idx), .cmd_sub(cmd_sub),
      .tab_we(tab_we), .tab_addr(tab_addr), .tab_din(tab_din), .env_we(env_we), .env_waddr(env_waddr),
      .env_din(env_din), .mod_freq(mod_freq), .mod_phase(mod_phase), .mod_amp(mod_amp), .dout(dout), .q_valid(q_valid), .q(q));
   integer f, fq, n;
   initial begin
      $readmemh("sched.hex", sched);
      $readmemh("tab.hex", tabm);
      $readmemh("env.hex", envm);
      if (MOD != 0) $readmemh("mod.hex", modm);
      for (n=0; n<(1<<NT); n=n+1) begin
         @(posedge clk); #0.1 tab_we = 1; tab_addr = n; tab_din = tabm[n];
      end
      for (n=0; n<(1<<NE); n=n+1) begin
         @(posedge clk); #0.1 tab_we = 0; env_we = 1; env_waddr = n; env_din = envm[n];
      end
      @(posedge clk); #0.1 env_we = 0;
      repeat (60) @(posedge clk);
      #0.1 rst = 0;
      f = $fopen("dout.hex", "w"); fq = $fopen("q.txt", "w");
      for (n=0; n<NC+80; n=n+1) begin
         if (n < NC) begin cmd_valid = sched[n][NT+4]; cmd_sub = sched[n][NT+3:NT]; cmd_idx = sched[n][NT-1:0]; end
         else cmd_valid = 0;
         if (MOD != 0 && n < NC) {mod_amp, mod_phase, mod_freq} = modm[n];
         else begin mod_amp = 0; mod_phase = 0; mod_freq = 0; end
         @(posedge clk); #0.1;
         $fwrite(f, "%h\n", dout);
         if (q_valid) $fwrite(fq, "%0d\n", q);
      end
      $fclose(f); $fclose(fq);
      $finish;
   end
endmodule

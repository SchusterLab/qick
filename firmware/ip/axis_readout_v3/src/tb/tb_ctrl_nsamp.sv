// Self-checking bench for the control block (ctrl.sv) of axis_readout_v2 and axis_readout_v3
// (same state machine) with the IP's own fifo, as in readout_top.v / axis_readout_v3.v.
// Compile with -d RO_V3 for axis_readout_v3 (88-bit word, phrst, en output), without it
// for axis_readout_v2 (83-bit word).
//
// Every word pushed into the fifo must start (sync bit on dds_ctrl) exactly max(nsamp,2)
// clocks after the previous word started, as long as the fifo is kept non-empty.
//   +TEST=short : words with nsamp 3,3,2,10,3,3,4,1,5,0,6,2,2,7 (before the fix the first 2
//                 runs on until cnt wraps, and 1 and 0 never end on axis_readout_v2).
//   +TEST=long  : 400 random words with nsamp 3..40 and random fields, some of them periodic
//                 (mode = 1), fed with gaps; every clock of dds_ctrl and outsel (and en on v3)
//                 is written to +TRACE=<file> so two versions of the block can be compared.
`timescale 1ns/1ps
module tb_ctrl_nsamp;

localparam N = 8;
`ifdef RO_V3
localparam B = 88;
`else
localparam B = 83;
`endif

reg             aresetn = 0;
reg             aclk    = 0;
always #1.6 aclk = ~aclk;

reg             fifo_wr_en = 0;
reg   [B-1:0]   fifo_din   = 0;
wire            fifo_rd_en;
wire  [B-1:0]   fifo_dout;
wire            fifo_full;
wire            fifo_empty;
wire  [N*72-1:0] dds_ctrl;
wire  [1:0]     outsel;
wire            en;

fifo #(.B(B), .N(8)) fifo_i (
    .rstn(aresetn), .clk(aclk),
    .wr_en(fifo_wr_en), .din(fifo_din),
    .rd_en(fifo_rd_en), .dout(fifo_dout),
    .full(fifo_full), .empty(fifo_empty));

`ifdef RO_V3
ctrl #(.N(N)) DUT (
    .aresetn(aresetn), .aclk(aclk),
    .fifo_rd_en(fifo_rd_en), .fifo_empty(fifo_empty), .fifo_dout(fifo_dout),
    .dds_ctrl(dds_ctrl), .outsel(outsel), .en(en));
`else
ctrl #(.N_DDS(N)) DUT (
    .rstn(aresetn), .clk(aclk),
    .fifo_rd_en_o(fifo_rd_en), .fifo_empty_i(fifo_empty), .fifo_dout_i(fifo_dout),
    .dds_ctrl_o(dds_ctrl), .outsel_o(outsel));
assign en = 1'b0;
`endif

// freq carries the word index (so pinc*N on dds_ctrl identifies the word).
function [B-1:0] word(input [31:0] idx, input [15:0] nsamp, input [31:0] phase,
                      input [1:0] osel, input mode, input phrst);
`ifdef RO_V3
    word = {4'h0, phrst, mode, osel, nsamp, phase, idx};
`else
    word = {mode, osel, nsamp, phase, idx};
`endif
endfunction

integer     n_words;
reg [15:0]  nsamp_q [0:1023];
reg         fed_q   [0:1023];   // fifo kept non-empty and previous word not periodic: timed
integer     cyc = 0;
integer     n_sync = 0;
integer     last_sync = -1;
integer     last_idx = -1;
integer     errors = 0;
integer     trace_fd = 0;
reg [8*16-1:0] test;
reg [8*256-1:0] trace_name;

always @(posedge aclk) cyc <= cyc + 1;

// Sync monitor: dds_ctrl bit 64 of lane 0 is the delayed load flag; pinc_N (lane 0, bits
// 31:0) = idx*N. On axis_readout_v2 the flag (load_r8) comes one clock before the new
// pinc_N (9 clocks after the load), so the word is identified one clock later there.
reg sync_d = 0;
`ifdef RO_V3
wire sync_mon = dds_ctrl[64];
`else
wire sync_mon = sync_d;
`endif
always @(posedge aclk) if (aresetn) begin
    if (trace_fd != 0)
        $fdisplay(trace_fd, "%0d %h %h %b", cyc, dds_ctrl, outsel, en);
    sync_d <= dds_ctrl[64];
    if (sync_mon) begin
        integer idx;
        idx = dds_ctrl[31:0] / N;
        if (last_idx >= 0) begin
            integer exp_d;
            exp_d = (nsamp_q[last_idx] < 2) ? 2 : nsamp_q[last_idx];
            if (idx != last_idx + 1) begin
                $display("ERROR word order: got word %0d after word %0d", idx, last_idx);
                errors = errors + 1;
            end
            else if (fed_q[idx] && (cyc - last_sync) != exp_d) begin
                $display("ERROR word %0d (nsamp %0d) lasted %0d clocks, expected %0d",
                         last_idx, nsamp_q[last_idx], cyc - last_sync, exp_d);
                errors = errors + 1;
            end
        end
        last_sync = cyc;
        last_idx  = idx;
        n_sync    = n_sync + 1;
    end
end

// Push one word, waiting while the fifo is full. Inputs change on the falling edge.
task push(input [B-1:0] w);
    begin
        while (fifo_full) @(negedge aclk);
        fifo_din   = w;
        fifo_wr_en = 1;
        @(negedge aclk);
        fifo_wr_en = 0;
    end
endtask

integer i, gap, seed, per, prev_per;
initial begin
    if (!$value$plusargs("TEST=%s", test)) test = "short";
    if ($value$plusargs("TRACE=%s", trace_name)) trace_fd = $fopen(trace_name, "w");
    seed = 12345;
    repeat (10) @(posedge aclk);
    aresetn <= 1;
    repeat (5) @(negedge aclk);

    if (test == "short") begin
        reg [15:0] seq [0:13];
        seq[0]=3; seq[1]=3; seq[2]=2; seq[3]=10; seq[4]=3; seq[5]=3; seq[6]=4;
        seq[7]=1; seq[8]=5; seq[9]=0; seq[10]=6; seq[11]=2; seq[12]=2; seq[13]=7;
        n_words = 14;
        for (i = 0; i < n_words; i = i + 1) begin
            nsamp_q[i] = seq[i]; fed_q[i] = 1;
        end
        // A terminating word of nsamp 3, so that the last word's length is checked too.
        nsamp_q[n_words] = 3; fed_q[n_words] = 1;
        n_words = n_words + 1;
        for (i = 0; i < n_words; i = i + 1)
            push(word(i, nsamp_q[i], 32'h1000*i, i[1:0], 1'b0, 1'b0));
        repeat (2000) @(posedge aclk);
    end
    else begin
        n_words = 400;
        prev_per = 0;
        for (i = 0; i < n_words; i = i + 1) begin
            nsamp_q[i] = 3 + ($unsigned($random(seed)) % 38);
            fed_q[i]   = 1;
            per = ($unsigned($random(seed)) % 10 == 0);
            // Occasional gap: let the fifo run empty before this word (always after a
            // periodic word, so that it replays a few times; the start of a word after a
            // periodic one depends on where the replay is, so it is not timed).
            gap = prev_per || ($unsigned($random(seed)) % 16 == 0);
            if (gap) begin
                fed_q[i] = 0;
                while (!fifo_empty) @(negedge aclk);
                repeat (($unsigned($random(seed)) % 50) + 45) @(negedge aclk);
            end
            push(word(i, nsamp_q[i], $random(seed), $random(seed), per, $random(seed)));
            prev_per = per;
        end
        repeat (200) @(posedge aclk);
    end

    report();
end

// Watchdog: a stalled block leaves the fifo full and the pusher waiting.
always @(posedge aclk) if (cyc == 100000) begin
    $display("ERROR watchdog: no progress by clock %0d", cyc);
    errors = errors + 1;
    report();
end

task report;
    begin
        if (trace_fd != 0) $fclose(trace_fd);
        if (n_sync != n_words) begin
            $display("ERROR %0d of %0d words started (last at clock %0d, now %0d)",
                     n_sync, n_words, last_sync, cyc);
            errors = errors + 1;
        end
        $display("TEST %0s: %0d words, %0d started, %0d errors", test, n_words, n_sync, errors);
        if (errors == 0) $display("RESULT PASS");
        else             $display("RESULT FAIL");
        $finish;
    end
endtask

endmodule

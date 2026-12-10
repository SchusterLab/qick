// Reset an MMCM again when it has lost lock and not regained it.
//
// An MMCM whose input clock stops (for example an RF data converter tile that
// restarts for a run-time sample-rate change and feeds the MMCM with its fabric
// clock) drops LOCKED and needs RST after the input clock returns; it does not
// relock by itself. Without a reset the clocks derived from it stay unlocked
// (and the logic whose reset waits for LOCKED stays in reset) until the next
// PL reset.
//
// rst_o = rst_i, plus a 16-cycle pulse of clk each time LOCKED has been low for
// 2**WAIT_LOG2 cycles of clk (2**16 cycles of a 100 MHz clock = 655 us, well
// above the MMCM lock time). While LOCKED is high, rst_o = rst_i.
// clk must be free running and not derived from the MMCM (e.g. pl_clk0).
module mmcm_relock #(
    parameter WAIT_LOG2 = 16
) (
    input  wire clk,
    input  wire rst_i,
    input  wire locked,
    output wire rst_o
);
    (* ASYNC_REG = "TRUE" *) reg [1:0] locked_cdc = 2'b00;
    reg [WAIT_LOG2-1:0] cnt   = 0;
    reg [4:0]           pulse = 0;
    always @(posedge clk) begin
        locked_cdc <= {locked_cdc[0], locked};
        if (locked_cdc[1] || pulse != 0) cnt <= 0;
        else                             cnt <= cnt + 1'b1;
        if      (pulse != 0) pulse <= pulse - 1'b1;
        else if (&cnt)       pulse <= 5'd16;
    end
    assign rst_o = rst_i | (pulse != 0);
endmodule

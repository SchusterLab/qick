// Lab: reset an MMCM again when it has lost lock and not regained it.
//
// An MMCM whose input clock stops (an RF-data-converter tile restarting for a
// sample-rate change) drops LOCKED and, per UG572, needs RST after the input
// returns. Without this the tProc clocks stay stopped and rst_core / rst_time
// hold the tProc in reset until the next PL reset. clk is a free-running clock
// (pl_clk0). rst_o = rst_i, or a 16-cycle pulse once LOCKED has been low for
// 2**WAIT_LOG2 cycles of clk (2**16 at 100 MHz = 655 us, against a 100 us lock
// time), repeated while it stays low.
module mmcm_relock #(parameter WAIT_LOG2 = 16) (
    input  wire clk,
    input  wire rst_i,
    input  wire locked,
    output wire rst_o
);
    (* ASYNC_REG = "TRUE" *) reg [1:0] lk = 2'b00;
    reg [WAIT_LOG2-1:0] cnt = 0;
    reg [4:0] pulse = 0;
    always @(posedge clk) begin
        lk <= {lk[0], locked};
        if (lk[1] || pulse != 0) cnt <= 0;
        else                     cnt <= cnt + 1'b1;
        if (pulse != 0)                pulse <= pulse - 1'b1;
        else if (&cnt)                 pulse <= 5'd16;
    end
    assign rst_o = rst_i | (pulse != 0);
endmodule

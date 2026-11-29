// Behavioural model of the TI DAC11001A serial interface, for the bias-player testbench.
// Source: data sheet SLASEL0B (Oct 2019, rev. Jun 2020).  [DS x.y] = section of it.
// Simulation only.
//
//  - 32-bit frame framed by SYNC low; SDIN sampled on SCLK falling edges, MSB first; R/W in
//    bit 31, address in 30:24, data in 23:0 [DS 8.5, Fig. 46].
//  - Registers [DS 8.6, Table 3]: 01h DAC-DATA (20 bits left-justified in 23:4), 02h CONFIG1
//    (reset 004C80h), 03h DAC-CLEAR-DATA (reset 0), 04h TRIGGER (SRST bit 6, SCLR bit 5),
//    05h STATUS, 06h CONFIG2 (reset 000040h).  Address 00h is NOP.
//  - Update [DS 8.5.3]: LDACMODE (CONFIG1 bit 14) = 0 and DSDO (bit 11) = 1: at the 32nd
//    SCLK falling edge; LDACMODE = 0, DSDO = 0: at SYNC rising.  LDACMODE = 1 waits for an
//    LDAC falling edge; on this board LDAC is grounded, so the model updates at SYNC rising
//    and counts the frame as "undocumented" (what the part does is not stated [NF]).
//  - Read [DS Fig. 47]: a frame with R/W = 1 makes the NEXT frame clock the register out on
//    SDO, launched on SCLK rising edges with FSDO = 0 (CONFIG1 bit 13), on falling edges with
//    FSDO = 1, valid within tSDODLY.  The word returned is {1, address, register[23:0]}
//    [A: the upper byte is not stated; the library uses only bits 23:0].  SDO is Z while SYNC
//    is high.
//  - Timing checks, 4.5 V <= DVDD <= 5.5 V, IOVDD >= 2.7 V [DS 7.6, 7.8]: SCLK period >= 20 ns
//    (50 MHz), high and low >= 10 ns, SDI setup and hold >= 8 ns, SYNC fall to SCLK fall >=
//    18 ns, SCLK fall to SYNC rise >= 10 ns, SYNC high >= 50 ns.  For a frame that clocks out
//    read data with FSDO = 0: SCLK <= 15 MHz, high and low >= 33 ns (30 MHz, 16 ns with FSDO = 1).
//  - A frame that ends (SYNC rises) after a number of bits other than 32 is ignored and
//    reported as truncated (or as too long: daisy chain is not used on this board).  What the
//    real part does with such a frame is not stated [NF].
`timescale 1ps/1ps

module dac11001a_model #(
    parameter int  ID       = 0,
    parameter time T_SDODLY = 20000          // ps, SCLK edge to SDO valid (data sheet max 25 ns)
) (
    input  wire sclk,
    input  wire sdin,
    input  wire syncn,
    output wire sdo
);
    logic [19:0] data   = 20'd0;
    logic [23:0] config1 = 24'h004C80;
    logic [23:0] clrdata = 24'h0;
    logic [23:0] config2 = 24'h000040;

    int   n_err = 0, n_upd = 0, n_undoc = 0, n_frames = 0;
    logic in_frame = 0, done32 = 0, rd_next = 0, rd_frame = 0;
    logic [31:0] sh, out_sr, rd_word;
    int   nbits;
    time  t_sync_fall = 0, t_sync_rise = -1000000, t_rise = 0, t_fall = 0, t_sdin = 0, t_prev_fall = 0;
    logic sdo_r = 1'bz;
    // smallest timing seen (write frames; read-out frames separately), ps
    time m_synch = 1e9, m_css = 1e9, m_csh = 1e9, m_hi = 1e9, m_lo = 1e9, m_per = 1e9, m_su = 1e9, m_ho = 1e9;
    time r_hi = 1e9, r_lo = 1e9, r_per = 1e9;
    task automatic report();
        $display("TMIN %0d synchigh %0t css %0t csh %0t high %0t low %0t period %0t setup %0t hold %0t rd_high %0t rd_low %0t rd_period %0t",
                 ID, m_synch, m_css, m_csh, m_hi, m_lo, m_per, m_su, m_ho, r_hi, r_lo, r_per);
    endtask
    assign sdo = sdo_r;

    wire ldacmode = config1[14];
    wire fsdo     = config1[13];
    wire dsdo     = config1[11];

    function automatic logic [23:0] regval(input logic [6:0] a);
        case (a)
        7'h01: return {data, 4'h0};
        7'h02: return config1;
        7'h03: return clrdata;
        7'h05: return 24'h0;
        7'h06: return config2;
        default: return 24'h0;
        endcase
    endfunction

    task automatic err(input string msg);
        n_err++;
        $display("DACERR %0d %0t %s", ID, $time, msg);
    endtask

    task automatic execute(input logic [31:0] w, input string when);
        logic [6:0] a = w[30:24];
        if (w[31]) begin
            rd_next = 1; rd_word = {1'b1, a, regval(a)};
        end else case (a)
            7'h01: begin
                data = w[23:4]; n_upd++;
                if (ldacmode) n_undoc++;
                if (ldacmode) $display("UPD %0d %0t %0d %s undocumented", ID, $time, w[23:4], when);
                else          $display("UPD %0d %0t %0d %s", ID, $time, w[23:4], when);
            end
            7'h02: config1 = w[23:0] & 24'h8CFFD0;
            7'h03: clrdata = w[23:0] & 24'hFF0000;
            7'h04: if (w[6]) begin data = 0; config1 = 24'h004C80; clrdata = 0; config2 = 24'h40; end
            7'h06: config2 = w[23:0] & 24'h0000F0;
            default: ;
        endcase
    endtask

    // check against x/z: a deselected line (bus switch open) is Z and is ignored
    always @(negedge syncn) if (syncn === 1'b0) begin
        if ($time - t_sync_rise < 50000) err($sformatf("SYNC high %0t < 50 ns", $time - t_sync_rise));
        if ($time - t_sync_rise < m_synch) m_synch = $time - t_sync_rise;
        in_frame = 1; done32 = 0; nbits = 0; t_sync_fall = $time;
        rd_frame = rd_next; rd_next = 0;
        if (rd_frame) out_sr = rd_word;
        n_frames++;
    end

    always @(posedge syncn) if (in_frame) begin
        if ($time - t_fall < 10000 && nbits > 0) err($sformatf("SCLK fall to SYNC rise %0t < 10 ns", $time - t_fall));
        if (nbits > 0 && $time - t_fall < m_csh) m_csh = $time - t_fall;
        in_frame = 0; sdo_r = 1'bz; t_sync_rise = $time;
        if (nbits < 32) err($sformatf("truncated frame: %0d bits", nbits));
        else if (nbits > 32) err($sformatf("frame of %0d bits (daisy chain not expected)", nbits));
        else if (!done32) begin
            if (ldacmode) execute(sh, "ldac1");
            else          execute(sh, "syncrise");
        end
    end

    task automatic on_rise(); if (in_frame) begin
        if (nbits > 0 && $time - t_fall < (rd_frame && !fsdo ? 33000 : rd_frame ? 16000 : 10000))
            err($sformatf("SCLK low %0t too short", $time - t_fall));
        if (nbits > 0) begin
            if (rd_frame) begin if ($time - t_fall < r_lo) r_lo = $time - t_fall; end
            else if ($time - t_fall < m_lo) m_lo = $time - t_fall;
        end
        t_rise = $time;
        if (rd_frame && !fsdo) begin
            automatic logic b = out_sr[31];
            out_sr = {out_sr[30:0], 1'b0};
            fork begin #(T_SDODLY) if (in_frame) sdo_r = b; end join_none
        end
    end endtask

    task automatic on_fall(); if (in_frame) begin
        if ($time - t_rise < (rd_frame && !fsdo ? 33000 : rd_frame ? 16000 : 10000))
            err($sformatf("SCLK high %0t too short", $time - t_rise));
        if (nbits == 0 && $time - t_sync_fall < 18000) err($sformatf("SYNC fall to SCLK fall %0t < 18 ns", $time - t_sync_fall));
        if (nbits > 0 && $time - t_prev_fall < (rd_frame && !fsdo ? 66667 : rd_frame ? 33333 : 20000))
            err($sformatf("SCLK period %0t too short", $time - t_prev_fall));
        if ($time - t_sdin < 8000) err($sformatf("SDI setup %0t < 8 ns", $time - t_sdin));
        if (rd_frame) begin
            if ($time - t_rise < r_hi) r_hi = $time - t_rise;
            if (nbits > 0 && $time - t_prev_fall < r_per) r_per = $time - t_prev_fall;
        end else begin
            if ($time - t_rise < m_hi) m_hi = $time - t_rise;
            if (nbits > 0 && $time - t_prev_fall < m_per) m_per = $time - t_prev_fall;
        end
        if (nbits == 0 && $time - t_sync_fall < m_css) m_css = $time - t_sync_fall;
        if ($time - t_sdin < m_su) m_su = $time - t_sdin;
        t_fall = $time; t_prev_fall = $time;
        sh = {sh[30:0], sdin};
        nbits++;
        if (nbits == 32 && !ldacmode && dsdo) begin
            done32 = 1; execute(sh, "edge32");
        end
        if (rd_frame && fsdo) begin
            automatic logic b = out_sr[31];
            out_sr = {out_sr[30:0], 1'b0};
            fork begin #(T_SDODLY) if (in_frame) sdo_r = b; end join_none
        end
    end endtask

    // edges only between 0 and 1: a line that the bus switch connects or opens (Z) is no edge
    logic sclk_prev = 1'bz;
    always @(sclk) begin
        if (sclk_prev === 1'b0 && sclk === 1'b1) on_rise();
        else if (sclk_prev === 1'b1 && sclk === 1'b0) on_fall();
        sclk_prev = sclk;
    end

    always @(sdin) if (in_frame) begin
        if ($time - t_fall < 8000 && nbits > 0 && $time != t_fall) err($sformatf("SDI hold %0t < 8 ns", $time - t_fall));
        if (nbits > 0 && $time - t_fall < m_ho) m_ho = $time - t_fall;
        t_sdin = $time;
    end

    // testbench back door: the state the library leaves (CONFIG1 written, a code set)
    task automatic preset(input logic [19:0] code, input logic [23:0] cfg1);
        data = code; config1 = cfg1;
    endtask
endmodule


// 8:1 bus switch model (SN74CBTLV3251 per signal, S0-S2 common) as on the RF board:
// selected output follows the FPGA side; a deselected output is open, except SYNC (and CLR),
// which have 10 k pull-ups on the DAC side [schematic sheet 4].  SDO is returned from the
// selected DAC.  Reports S changing while SYNC is low at the FPGA side.
module bias_mux8 (
    input  wire       sclk, sdin, syncn,
    input  wire [2:0] sel,
    output wire [7:0] sclk_o, sdin_o, syncn_o,
    input  wire [7:0] sdo_i,
    output wire       sdo
);
    int n_err = 0, n_simul = 0;
    time t_sync_fall = 0;
    genvar i;
    for (i = 0; i < 8; i++) begin : g
        assign sclk_o[i]  = (sel === i) ? sclk  : 1'bz;
        assign sdin_o[i]  = (sel === i) ? sdin  : 1'bz;
        assign syncn_o[i] = (sel === i) ? syncn : 1'b1;      // pull-up
    end
    assign sdo = sdo_i[sel];
    always @(negedge syncn) t_sync_fall = $time;
    always @(sel) begin
        #0;
        if (syncn === 1'b0) begin
            if (t_sync_fall < $time) begin
                n_err++; $display("MUXERR %0t S changed to %0d while SYNC low", $time, sel);
            end else n_simul++;   // S and SYNC changed in the same instant (the stock path does this)
        end
    end
endmodule

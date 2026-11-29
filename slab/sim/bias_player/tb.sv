// Testbench: qick2_bias_player + eight DAC11001A models behind the 8:1 bus switch (NB = 1,
// today's box) or one bus per DAC (NB = 8).  Stimulus from script.txt (written by cases.py);
// everything observed is printed for cases.py to check against qick.qick2.bias_emu.
//
// script lines ("clock kind args", clock = value of the time input when the input is driven):
//   I dac code cfg1      preset a DAC model (as the library leaves it), at time 0
//   U addr data          user-port write             S addr data   supervisor write
//   C op time            timed command (1 start, 2 stop)
//   T                    trigger pulse               P             stop pulse
//   L sel word half n    mock Linux transfer (stock AXI SPI behaviour), n bits
//   W                    print the bus-edge count so far
//   D dac                that DAC model returns to its power-on state (a brown-out)
//   Q addr               print a user register
//   E                    read the registers, print, finish
`timescale 1ps/1ps

module tb;
    parameter int NB = 1;
    localparam int ND = 8;
    localparam int SW = (ND / NB > 1) ? $clog2(ND / NB) : 1;
    localparam time P = 2326;                   // 429.9 MHz (the lab clock is 430.08 MHz)

    logic clk = 0;
    always #(P / 2) clk = ~clk;
    logic [47:0] tcount = 0;
    always @(posedge clk) tcount <= tcount + 1;

    logic rst = 1;
    logic u_we = 0, s_we = 0, cmd_valid = 0, trig = 0, stop_in = 0;
    logic [11:0] u_addr = 0, u_raddr = 0;
    logic [31:0] u_wdata = 0, s_wdata = 0, u_rdata;
    logic [7:0]  s_addr = 0;
    logic [1:0]  cmd_op = 0;
    logic [47:0] cmd_time = 0;
    logic lx_sclk = 0, lx_mosi = 0, lx_miso;
    logic [3:0] lx_ss = 4'hF;
    wire [NB-1:0] bus_sclk, bus_sdin, bus_syncn, bus_sdo;
    wire [NB*SW-1:0] bus_sel;
    wire owner_player, running;

    // NB = 8: a slot of 56 SCLK periods (2.08 us) keeps each DAC below its default 0.5 MHz update rate
    qick2_bias_player #(.N_DAC(ND), .N_BUS(NB), .SLOT_T(NB == 1 ? 36 : 56), .LEAD(NB == 1 ? 24 : 56), .RB_EN(NB == 1 ? 1 : 0)) dut (
        .clk, .rst, .t_now(tcount),
        .u_we, .u_addr, .u_wdata, .u_raddr, .u_rdata,
        .s_we, .s_addr, .s_wdata,
        .cmd_valid, .cmd_op, .cmd_time, .trig, .stop_in,
        .lx_sclk, .lx_mosi, .lx_ss, .lx_miso,
        .bus_sclk, .bus_sdin, .bus_syncn, .bus_sel, .bus_sdo,
        .owner_player, .running_o(running));

    // board: bus switch (one bus) or direct wiring (one bus per DAC)
    wire [7:0] d_sclk, d_sdin, d_sync, d_sdo;
    time sdo_path = 3000;                       // FPGA pin to DAC and back, ps (assumed)
    wire [NB-1:0] sdo_dly;
    int mux_err = 0, mux_simul = 0;
    generate
        if (NB == 1) begin : g1
            wire sdo_m;
            bias_mux8 mux (.sclk(bus_sclk[0]), .sdin(bus_sdin[0]), .syncn(bus_syncn[0]), .sel(bus_sel[2:0]),
                           .sclk_o(d_sclk), .sdin_o(d_sdin), .syncn_o(d_sync), .sdo_i(d_sdo), .sdo(sdo_m));
            assign #(sdo_path) sdo_dly[0] = sdo_m;
            always @(mux.n_err or mux.n_simul) begin mux_err = mux.n_err; mux_simul = mux.n_simul; end
        end else begin : g8
            assign d_sclk = bus_sclk; assign d_sdin = bus_sdin; assign d_sync = bus_syncn;
            assign #(sdo_path) sdo_dly = d_sdo;
        end
    endgenerate
    assign bus_sdo = sdo_dly;
    genvar gi;
    for (gi = 0; gi < 8; gi++) begin : dacs
        dac11001a_model #(.ID(gi)) m (.sclk(d_sclk[gi]), .sdin(d_sdin[gi]), .syncn(d_sync[gi]), .sdo(d_sdo[gi]));
    end

    // reset applied, ownership changes
    logic rsti_q = 1;
    always @(posedge clk) begin
        if (dut.rst_i && !rsti_q) $display("RSTI %0d", tcount);
        rsti_q <= dut.rst_i;
        if (!dut.rst_i && dut.sw_now) $display("OWNER %0d %0d", tcount, dut.owner_want);
    end

    // shortest SYNC-high at the FPGA pin (between frames of consecutive slots)
    time pin_sync_rise = 0, pin_sync_min = 1e9;
    always @(posedge bus_syncn[0]) pin_sync_rise = $time;
    always @(negedge bus_syncn[0]) if (!rst && pin_sync_rise > 0 && $time - pin_sync_rise < pin_sync_min) pin_sync_min = $time - pin_sync_rise;

    // bus activity at the FPGA pins (after the Linux/player multiplexer)
    int edges = 0;
    always @(bus_sclk or bus_sdin or bus_syncn or bus_sel) if (!rst) edges++;

    // mock Linux writer: the stock axi_quad_spi with manual slave select (SSR = ch, then the
    // word, then SSR = 0xff), SPI mode 1, half period `half` clocks, n bits before SSR returns
    task automatic lx_xfer(input int sel, input logic [31:0] w, input int half, input int n);
        lx_ss = {1'b0, sel[2:0]};
        for (int i = 0; i < n; i++) begin
            repeat (half) @(posedge clk); #100; lx_sclk = 1; lx_mosi = w[31 - i];
            repeat (half) @(posedge clk); #100; lx_sclk = 0;
        end
        repeat (half) @(posedge clk); #100;
        lx_ss = 4'hF; lx_mosi = 0;
    endtask

    task automatic rd_all();
        int addrs[$] = '{12'h080, 12'h081, 12'h082, 12'h083, 12'h084, 12'h085, 12'h086, 12'h087, 12'h088,
                         12'h089, 12'h08B, 12'h08C};
        for (int i = 0; i < 8; i++) begin
            addrs.push_back(12'h090 + i); addrs.push_back(12'h0A0 + i); addrs.push_back(12'h0B0 + i);
            addrs.push_back(12'h0C0 + i); addrs.push_back(12'h0D0 + i); addrs.push_back(12'h0E0 + i);
        end
        foreach (addrs[i]) begin
            u_raddr = addrs[i]; #1;
            $display("REG %0d %0d", addrs[i], u_rdata);
        end
    endtask

    int fd, n, clkv;
    string kind;
    int a1, a2, a3, a4;
    longint la;
    initial begin
        string fn;
        if (!$value$plusargs("SCRIPT=%s", fn)) fn = "script.txt";
        fd = $fopen(fn, "r");
        if (fd == 0) $fatal(1, "no script");
        // presets first
        while (!$feof(fd)) begin
            n = $fscanf(fd, "%d %s", clkv, kind);
            if (n != 2) break;
            case (kind)
            "I": begin
                n = $fscanf(fd, "%d %d %d", a1, a2, a3);
                case (a1)
                0: dacs[0].m.preset(a2, a3); 1: dacs[1].m.preset(a2, a3); 2: dacs[2].m.preset(a2, a3);
                3: dacs[3].m.preset(a2, a3); 4: dacs[4].m.preset(a2, a3); 5: dacs[5].m.preset(a2, a3);
                6: dacs[6].m.preset(a2, a3); 7: dacs[7].m.preset(a2, a3);
                endcase
            end
            default: begin
                // other kinds: wait for their clock, drive for one clock
                if (tcount > clkv) $fatal(1, "script line at clock %0d is in the past (%0d)", clkv, tcount);
                while (tcount < clkv) begin @(posedge clk); #100; end
                case (kind)
                "U": begin n = $fscanf(fd, "%d %d", a1, a2); u_we = 1; u_addr = a1; u_wdata = a2; end
                "S": begin n = $fscanf(fd, "%d %d", a1, a2); s_we = 1; s_addr = a1; s_wdata = a2; end
                "C": begin n = $fscanf(fd, "%d %d", a1, la); cmd_valid = 1; cmd_op = a1; cmd_time = la; end
                "T": trig = 1;
                "P": stop_in = 1;
                "R": begin n = $fscanf(fd, "%d", a1); rst = a1; end
                "L": begin
                    n = $fscanf(fd, "%d %d %d %d", a1, a2, a3, a4);
                    fork begin automatic int s1 = a1, s3 = a3, s4 = a4; automatic logic [31:0] w = a2;
                         lx_xfer(s1, w, s3, s4); end join_none
                end
                "W": $display("EDG %0d %0d", clkv, edges);
                "D": begin   // a DAC resets behind the player's back (brown-out): power-on state
                    n = $fscanf(fd, "%d", a1);
                    case (a1)
                    0: dacs[0].m.preset(0, 24'h004C80); 1: dacs[1].m.preset(0, 24'h004C80);
                    2: dacs[2].m.preset(0, 24'h004C80); 3: dacs[3].m.preset(0, 24'h004C80);
                    4: dacs[4].m.preset(0, 24'h004C80); 5: dacs[5].m.preset(0, 24'h004C80);
                    6: dacs[6].m.preset(0, 24'h004C80); 7: dacs[7].m.preset(0, 24'h004C80);
                    endcase
                end
                "Q": begin n = $fscanf(fd, "%d", a1); u_raddr = a1; #1; $display("Q %0d %0d %0d", clkv, a1, u_rdata); end
                "E": begin
                    rd_all();
                    $display("EDGES %0d", edges);
                    $display("PINSYNC %0d", pin_sync_min);
                    $display("DACSTAT %0d %0d %0d %0d %0d %0d %0d %0d",
                             dacs[0].m.n_err + dacs[1].m.n_err + dacs[2].m.n_err + dacs[3].m.n_err +
                             dacs[4].m.n_err + dacs[5].m.n_err + dacs[6].m.n_err + dacs[7].m.n_err,
                             dacs[0].m.n_upd + dacs[1].m.n_upd + dacs[2].m.n_upd + dacs[3].m.n_upd +
                             dacs[4].m.n_upd + dacs[5].m.n_upd + dacs[6].m.n_upd + dacs[7].m.n_upd,
                             dacs[0].m.n_undoc + dacs[1].m.n_undoc + dacs[2].m.n_undoc + dacs[3].m.n_undoc +
                             dacs[4].m.n_undoc + dacs[5].m.n_undoc + dacs[6].m.n_undoc + dacs[7].m.n_undoc,
                             dacs[0].m.n_frames + dacs[1].m.n_frames + dacs[2].m.n_frames + dacs[3].m.n_frames +
                             dacs[4].m.n_frames + dacs[5].m.n_frames + dacs[6].m.n_frames + dacs[7].m.n_frames,
                             mux_err, mux_simul, 0, 0);
                    dacs[0].m.report(); dacs[1].m.report(); dacs[2].m.report(); dacs[3].m.report();
                    dacs[4].m.report(); dacs[5].m.report(); dacs[6].m.report(); dacs[7].m.report();
                    $display("DONE");
                    $finish;
                end
                default: $fatal(1, "bad script line %s", kind);
                endcase
                @(posedge clk); #100;
                u_we = 0; s_we = 0; cmd_valid = 0; trig = 0; stop_in = 0;
            end
            endcase
        end
        $display("SCRIPT ENDED WITHOUT E");
        $finish;
    end
endmodule

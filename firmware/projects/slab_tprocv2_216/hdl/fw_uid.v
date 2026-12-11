// Lab ZCU216 firmware: the firmware UID, read through fw_uid_gpio.
//
// USR_ACCESSE2 outputs the 32-bit USR_ACCESS word stored in the bitstream.
// The build sets it at write_bitstream time
//     set_property BITSTREAM.CONFIG.USR_ACCESS 0x<uid> [current_design]
// so the UID is chosen after routing and changes no logic. The value and the
// rest of the build's description are in build.json next to the .bit/.hwh.
// DATAVALID is high once DATA holds the word from the bitstream (from the end
// of configuration on).
module fw_uid (
    output wire [31:0] uid,
    output wire [0:0]  valid
);

USR_ACCESSE2 ua (.CFGCLK(), .DATA(uid), .DATAVALID(valid));

endmodule

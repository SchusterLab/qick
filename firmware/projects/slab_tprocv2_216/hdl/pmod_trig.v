// Lab: tProc triggers 0..4 on the ZCU216 PMOD0 header, as in the eval design
// (qick_tprocv2_216_standard: trig_n -> PMOD0_n_LS), OR-ed with the software
// GPIO that the RF-board design already drives there (pmod_led_gpio through
// qick_vec2bit_led). Not gated by rfb_gate: PMOD0 is on the ZCU216 itself.
// pmod_led_gpio resets to 0, so the triggers appear by default.
//
// Combinational at the pad, like the eval design's direct connection: the
// triggers come from the tProc time clock, the GPIO bits are static.
//
//   PMOD0_n (port)   pin   output
//   PMOD0_0 (LED1)   G15   led_gpio bit 1 | trig_0
//   PMOD0_1 (LED3)   G16   led_gpio bit 3 | trig_1
//   PMOD0_2 (LED5)   H14   led_gpio bit 5 | trig_2
//   PMOD0_3 (LED7)   H15   led_gpio bit 7 | trig_3
//   PMOD0_4 (LED0)   G13   led_gpio bit 0 | trig_4
//   PMOD0_5..7 (LED2, LED4, LED6): GPIO only, not through this module.
module pmod_trig (
    input  wire gpio_0, input wire gpio_1, input wire gpio_2, input wire gpio_3, input wire gpio_4,
    input  wire trig_0, input wire trig_1, input wire trig_2, input wire trig_3, input wire trig_4,
    output wire pmod0_0, output wire pmod0_1, output wire pmod0_2, output wire pmod0_3, output wire pmod0_4
);
    assign pmod0_0 = gpio_0 | trig_0;
    assign pmod0_1 = gpio_1 | trig_1;
    assign pmod0_2 = gpio_2 | trig_2;
    assign pmod0_3 = gpio_3 | trig_3;
    assign pmod0_4 = gpio_4 | trig_4;
endmodule

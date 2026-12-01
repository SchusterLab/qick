/* Start-up shared by every core. RISC-Q and PicoRV32 start at 0x80000000, Ibex at
   boot address + 0x80, so both places jump to _start. */
  .section .text.init, "ax"
  .globl _reset
_reset:
  j _start
  .org 0x80
  j _start
_start:
  la sp, _stack_top
  call main
  li t0, 0x10000000
  sw zero, 0x1c(t0)     /* DONE */
1:j 1b

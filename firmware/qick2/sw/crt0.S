/* QICK II conductor start-up: RISC-Q starts at 0x80000000. */
  .section .text.init, "ax"
  .globl _reset
_reset:
  la sp, _stack_top
  call main
  li t0, 0x10000000
  sw zero, 0x1c(t0)     /* DONE */
1:j 1b

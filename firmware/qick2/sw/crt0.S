/* QICK II conductor start-up: RISC-Q starts at 0x80000000. */
  .section .text.init, "ax"
  .globl _reset
_reset:
  la sp, _stack_top
  la t0, _bss           /* the loader writes the program only: what an earlier one left is still in the RAM */
  la t1, _end
2:bgeu t0, t1, 3f
  sw zero, 0(t0)
  addi t0, t0, 4
  j 2b
3:
  call main
  li t0, 0x10000000
  sw zero, 0x1c(t0)     /* DONE */
1:j 1b

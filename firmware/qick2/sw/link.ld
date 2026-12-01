/* QICK II conductor RAM at 0x80000000; its size (q2_cond AW) comes from build.sh. */
OUTPUT_ARCH(riscv)
ENTRY(_reset)
MEMORY { RAM (rwx) : ORIGIN = 0x80000000, LENGTH = 64K }
SECTIONS {
  .text : { *(.text.init) *(.text .text.*) } > RAM
  .rodata : { *(.rodata .rodata.* .srodata .srodata.*) } > RAM
  .data : { *(.data .data.* .sdata .sdata.*) } > RAM
  .bss : { *(.bss .bss.* .sbss .sbss.* COMMON) } > RAM
  _end = .;
  _stack_top = ORIGIN(RAM) + __ram_size - 16;
  ASSERT(_end <= _stack_top - 1024, "program too large for the conductor RAM (memory_kb)")
}

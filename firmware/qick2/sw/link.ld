/* QICK II conductor RAM at 0x80000000; its size (q2_cond AW) comes from build.sh. */
OUTPUT_ARCH(riscv)
ENTRY(_reset)
MEMORY { RAM (rwx) : ORIGIN = 0x80000000, LENGTH = 64K }
SECTIONS {
  .text : { *(.text.init) *(.text .text.*) } > RAM
  .rodata : { *(.rodata .rodata.* .srodata .srodata.*) } > RAM
  .data : { *(.data .data.* .sdata .sdata.*) } > RAM
  .bss : { . = ALIGN(4); _bss = .; *(.bss .bss.* .sbss .sbss.* COMMON) . = ALIGN(4); } > RAM
  _end = .;
  _stack_top = ORIGIN(RAM) + __ram_size - 16;
  ASSERT(_end <= ORIGIN(RAM) + __ram_size - 2048, "program too large for the conductor RAM (memory_kb; the top 2 KB hold the parameter block and the stack)")
}

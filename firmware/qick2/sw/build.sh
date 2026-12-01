#!/usr/bin/env bash
# Build a conductor program with the standard RISC-V GCC (xPack riscv-none-elf-gcc):
#   build.sh OUT_PREFIX SOURCE.c [RAM_KB] [CFLAGS...]
# Writes OUT_PREFIX.elf, .dis (disassembly) and .hex (one 32-bit word per line, from
# 0x80000000: what the loader writes). RV32IM + Zicond (the core rq_np_zicond_mulreg).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT=$1; SRC=$2; KB=${3:-16}; shift; shift; [ $# -gt 0 ] && shift
GCC_BIN=${GCC_BIN:-$HOME/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin}
$GCC_BIN/riscv-none-elf-gcc -O2 -march=rv32im_zicond -mabi=ilp32 -ffreestanding -fno-builtin -nostdlib \
  -I$HERE -T$HERE/link.ld -Wl,--defsym=__ram_size=$((KB * 1024)) "$@" -o $OUT.elf $HERE/crt0.S $SRC -lgcc
$GCC_BIN/riscv-none-elf-objdump -d $OUT.elf > $OUT.dis
$GCC_BIN/riscv-none-elf-objcopy -O binary $OUT.elf $OUT.bin
python3 -I -c "
import sys,struct
b=open(sys.argv[1],'rb').read(); b+=b'\0'*(-len(b)%4)
open(sys.argv[2],'w').write(''.join('%08x\n'%w for w in struct.unpack('<%dI'%(len(b)//4),b)))" $OUT.bin $OUT.hex

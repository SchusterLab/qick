#!/usr/bin/env bash
# Build one program: build.sh OUT_PREFIX gcc|clang MARCH SOURCE [CFLAGS...]
# Writes OUT_PREFIX.elf, .dis (disassembly) and .hex (32-bit words for $readmemh).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT=$1; CC=$2; MARCH=$3; SRC=$4; shift 4
GCC_BIN=${GCC_BIN:-$HOME/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin}
LLVM_BIN=${LLVM_BIN:-$HOME/.local/opt/riscq-tools/bin}
CF="-O2 -march=$MARCH -mabi=ilp32 -ffreestanding -fno-builtin -nostdlib -I$HERE -T$HERE/link.ld"
case $CC in
  gcc)   $GCC_BIN/riscv-none-elf-gcc $CF "$@" -o $OUT.elf $HERE/crt0.S $SRC -lgcc ;;
  # clang: no riscv32 compiler-rt here, so it links GCC's libgcc for the multilib of MARCH
  clang) LIBGCC=$($GCC_BIN/riscv-none-elf-gcc -march=$MARCH -mabi=ilp32 -print-libgcc-file-name)
         $LLVM_BIN/clang --target=riscv32-unknown-elf -fuse-ld=lld $CF -mno-relax "$@" -o $OUT.elf \
           $HERE/crt0.S $SRC $LIBGCC ;;
  *) echo "compiler?"; exit 1 ;;
esac
$LLVM_BIN/llvm-objdump -d --no-show-raw-insn -M no-aliases $OUT.elf > $OUT.dis
$LLVM_BIN/llvm-objcopy -O binary $OUT.elf $OUT.bin
python3 -I -c "
import sys,struct
b=open(sys.argv[1],'rb').read(); b+=b'\0'*(-len(b)%4)
open(sys.argv[2],'w').write(''.join('%08x\n'%w for w in struct.unpack('<%dI'%(len(b)//4),b)))" $OUT.bin $OUT.hex

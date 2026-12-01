#!/usr/bin/env bash
# riscv-arch-test (3.10.0 sources) on one core configuration of the conductor bench,
# against Spike's signatures. Usage: run.sh SIMDIR CONFIG ISA SUITE... (SUITE: I, M
# with only the mul tests for Zmmul, ...). ARCH: riscv-arch-test checkout; SPIKE: binary.
# TESTS: optional regex on test names. Writes WORK/<config>/<test>.{elf,sig,ref}
# and prints the pass count and the failing tests.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SIM=$1; CFG=$2; ISA=$3; shift 3
ARCH=${ARCH:?riscv-arch-test checkout}; SPIKE=${SPIKE:?spike binary}; WORK=${WORK:?work dir}
G=${GCC_BIN:-$HOME/.local/opt/xpack/xpack-riscv-none-elf-gcc-15.2.0-1/bin}
O=$WORK/$CFG; mkdir -p $O
# The 3.10.0 macros switch on compressed code around .align ("option rvc") to pad with
# c.nop; on a core without C that misaligns the code after it. Use a copy without it.
mkdir -p $WORK/env && cp $ARCH/riscv-test-suite/env/*.h $WORK/env/ && sed -i 's/^\( *\)\.option rvc/\1.option norvc/' $WORK/env/arch_test.h
pass=0; fail=0; failed=()
for suite in "$@"; do
  for src in $ARCH/riscv-test-suite/rv32i_m/$suite/src/*.S; do
    t=$(basename $src .S)
    if [ -n "${TESTS:-}" ] && ! [[ $t =~ $TESTS ]]; then continue; fi
    case "$ISA:$suite:$t" in *zmmul*:M:div*|*zmmul*:M:rem*) continue ;; esac
    CF="-march=$ISA -mabi=ilp32 -static -mcmodel=medany -fvisibility=hidden -nostdlib -nostartfiles \
        -T$HERE/link.ld -I$HERE -I$WORK/env -DXLEN=32 -DTEST_CASE_1=True"
    $G/riscv-none-elf-gcc $CF -o $O/$t.elf $src || { failed+=("$t(build)"); fail=$((fail+1)); continue; }
    $G/riscv-none-elf-gcc $CF -DTARGET_SPIKE -o $O/$t.spike.elf $src
    $G/riscv-none-elf-objcopy -O binary $O/$t.elf $O/$t.bin
    python3 -I -c "
import sys,struct
b=open(sys.argv[1],'rb').read(); b+=b'\0'*(-len(b)%4)
open(sys.argv[2],'w').write(''.join('%08x\n'%w for w in struct.unpack('<%dI'%(len(b)//4),b)))" $O/$t.bin $O/$t.hex
    sb=$($G/riscv-none-elf-nm $O/$t.elf | awk '$3=="begin_signature"{print $1}')
    se=$($G/riscv-none-elf-nm $O/$t.elf | awk '$3=="end_signature"{print $1}')
    PATH=${DTC_DIR:+$DTC_DIR:}$PATH timeout 600 $SPIKE --isa=${SPIKE_ISA:-${ISA/_zicsr/}_zicsr} -m0x80000000:0x400000 +signature=$O/$t.ref +signature-granularity=4 $O/$t.spike.elf > /dev/null 2>&1
    ( cd $WORK && $SIM/$CFG/tb +img=$O/$t.hex +log=$O/$t.log +sig=$O/$t.sig +sig_begin=$sb +sig_end=$se +maxcyc=3000000 > /dev/null )
    if [ -s $O/$t.ref ] && cmp -s $O/$t.sig $O/$t.ref; then pass=$((pass+1)); else fail=$((fail+1)); failed+=("$t"); fi
  done
done
echo "$CFG $ISA: $pass passed, $fail failed ${failed[*]:-}"

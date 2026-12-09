"""read_input() and the tProc input's "new data" flag.

Usage: python demo.py <path of a qick checkout>

Offline, no hardware, nothing stubbed. Reads, from the checkout:
- the RTL of the tProc input register (firmware/ip/qick_processor/src/qproc_inport_reg.sv) and
  qick_processor.sv, to find what sets and clears PORT_DT_NEW;
- the read_input() docstring of the library in that checkout;
- the two statements in docs/source/tprocv2_trm.rst about how the flag is cleared.
A documentation change cannot be shown on hardware; this checks that the documentation agrees with the RTL.
"""
import sys, re

q = sys.argv[1]
sys.path.insert(0, q + '/qick_lib')
from qick.asm_v2 import QickProgramV2

src = q + '/firmware/ip/qick_processor/src/'
inport = open(src + 'qproc_inport_reg.sv').read()
proc = open(src + 'qick_processor.sv').read()
assigns = re.findall(r'port_dt_new\[ind\]\s*<=\s*([^;]+);', inport)
print("assignments to port_dt_new in qproc_inport_reg.sv:", assigns)
clear_cond = re.search(r'else if \((\w+)\)\s*\n\s*port_dt_new\[ind\]\s*<=\s*0', inport)
print("cleared (outside reset) only when:", clear_cond.group(1) if clear_cond else None)
print("qick_processor.sv drives it with:", re.search(r'\.c_clear\s*\(\s*(\w+)', proc).group(1),
      "=", re.search(r'assign port_clr\s*=\s*([^;]+);', proc).group(1).strip())
rtl_read_clears = 'rd' in (clear_cond.group(1) if clear_cond else '')
print("RTL: a DPORT_RD clears the flag:", rtl_read_clears)

doc = QickProgramV2.read_input.__doc__
print("\nread_input docstring:")
print("\n".join("    " + l.strip() for l in doc.strip().splitlines()[:9]))
doc_ok = ('no indication' in doc) and ('s_status' in doc) and ('does not clear' in doc)

trm = open(q + '/docs/source/tprocv2_trm.rst', newline='').read()
trm_claims_read_clears = ('cleared by read or CLEAR port' in trm) or ('Each read clears the PORT_DT_NEW' in trm)
print("\nreference manual says a read clears PORT_DT_NEW:", trm_claims_read_clears)

if rtl_read_clears:
    print("VERDICT: FAIL - the RTL does clear the flag on read; the premise is wrong")
elif trm_claims_read_clears or not doc_ok:
    print("VERDICT: BUG - the manual contradicts the RTL (a read does not clear the flag) and/or read_input() does not say when a value is stale")
else:
    print("VERDICT: OK - documented: when read_input() can be stale, the new-data flag, and how it is cleared (as in the RTL)")

#!/usr/bin/env bash
# Check a submitted RISC-Q routed checkpoint against a board policy and, only if every check
# passes, write the bitstream (and .hwh) from that same checkpoint. See README.md.
#
#   check_dcp.sh CHECKPOINT CONFIG_JSON OUT_DIR [--policy POLICY.json] [--commit SHA]
#
# Exit 0: every check passed, OUT_DIR/top.bit, top.hwh, SHA256SUMS written.
# Exit 1: a check failed (see OUT_DIR/report.txt); no bitstream.
# Exit 2: usage or tool error.
#
# Environment:
#   VIVADO_SHELL   wrapper that puts Vivado on PATH, called as "$VIVADO_SHELL bash -c CMD";
#                  unset = vivado must already be on PATH. Vivado runs with OUT_DIR as its
#                  working directory and reads only copies staged there.
#   VIVADO_LOCK_DIR  if set, wait for a free flock on one of $VIVADO_LOCK_DIR/vivado*.lock
#   NICE           niceness for Vivado (default 15)
set -uo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
usage() { sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

[ $# -ge 3 ] || usage
dcp=$1; cfg=$2; out=$3; shift 3
policy=$here/bf1-policy.json; commit=
while [ $# -gt 0 ]; do
  case $1 in
    --policy) policy=$2; shift 2 ;;
    --commit) commit=$2; shift 2 ;;
    *) usage ;;
  esac
done
for f in "$dcp" "$cfg" "$policy"; do [ -f "$f" ] || { echo "not a file: $f" >&2; exit 2; }; done

mkdir -p "$out" || exit 2
out=$(cd "$out" && pwd)
rm -rf "$out/work" "$out/reports" "$out/input"
rm -f "$out"/top.bit "$out"/top.hwh "$out"/SHA256SUMS "$out"/report.json "$out"/report.txt "$out"/vivado.log
mkdir -p "$out/work" "$out/input" "$out/reports"

# stage copies: Vivado sees only OUT_DIR, and the files checked are the files hashed
cp --reflink=auto "$dcp" "$out/input/checkpoint.dcp" || exit 2
cp "$cfg" "$out/input/config.json" || exit 2
cp "$policy" "$out/work/policy.json" || exit 2
cp "$here/check_dcp.tcl" "$out/work/check_dcp.tcl" || exit 2

py() { python3 -I "$here/checklib.py" "$@"; }
python3 -I - "$out" "$dcp" "$cfg" "$policy" "$commit" <<'EOF' || exit 2
import hashlib, json, os, sys
out, dcp, cfg, pol, commit = sys.argv[1:]
def h(p):
    s = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): s.update(b)
    return s.hexdigest()
meta = {"inputs": {
          "checkpoint": {"name": os.path.basename(dcp), "staged": "checkpoint.dcp", "sha256": h(f"{out}/input/checkpoint.dcp")},
          "config": {"name": os.path.basename(cfg), "staged": "config.json", "sha256": h(f"{out}/input/config.json")}},
        "policy_name": os.path.basename(pol), "policy_sha256": h(f"{out}/work/policy.json"),
        "commit": commit or None}
json.dump(meta, open(f"{out}/work/meta.json", "w"), indent=1)
EOF
py prep "$out" "$out/work/policy.json" || exit 2

run_vivado() {
  local cmd="cd '$out' && vivado -nojournal -mode batch -log '$out/vivado.log' -source '$out/work/check_dcp.tcl' -tclargs '$out'"
  if [ -n "${VIVADO_SHELL:-}" ]; then
    (cd "$out" && nice -n "${NICE:-15}" "$VIVADO_SHELL" bash -c "$cmd")
  else
    (cd "$out" && nice -n "${NICE:-15}" bash -c "$cmd")
  fi
}

t0=$(date +%s)
if [ -n "${VIVADO_LOCK_DIR:-}" ]; then
  got=
  while [ -z "$got" ]; do
    for l in "$VIVADO_LOCK_DIR"/vivado*.lock; do
      exec 9>"$l"
      if flock -n 9; then got=$l; break; fi
      exec 9>&-
    done
    [ -n "$got" ] || { echo "waiting for a Vivado lock in $VIVADO_LOCK_DIR" >&2; sleep 30; }
  done
  echo "lock $(basename "$got")" >&2
  t0=$(date +%s)
  run_vivado > "$out/work/vivado.stdout" 2>&1; rc=$?
  exec 9>&-
else
  run_vivado > "$out/work/vivado.stdout" 2>&1; rc=$?
fi
wall=$(( $(date +%s) - t0 ))
echo "vivado exit $rc, wall ${wall}s" >&2
python3 -I - "$out" "$wall" <<'EOF'
import json, sys
p = f"{sys.argv[1]}/work/meta.json"; m = json.load(open(p)); m["vivado_wall_s"] = int(sys.argv[2])
json.dump(m, open(p, "w"), indent=1)
EOF

py finalize "$out"; rc=$?
[ $rc -le 1 ] || exit 2
exit $rc

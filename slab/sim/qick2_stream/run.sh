#!/usr/bin/env bash
# run.sh WORKDIR [short|full]: the streaming benches (bench.py), 6 at once. full: as in the note
# (slab/notes/qick2-stream-rtl.md), about an hour; short: a few minutes. Needs Vivado's simulator.
cd "$(dirname "$0")"; W=$1; mkdir -p "$W"; PY=${PYTHON:-python3}
if [ "${2:-short}" = full ]; then
S=("rb --n=1 --gates=100000" "rb --n=1 --gates=100000 --stall=2 --seed=2" "rb --n=16 --gates=100000"
   "mixed --cases=40 --seed=11" "mixed --cases=40 --seed=12 --stall=2" "mixed --n=3 --cases=16 --seed=13 --stall=2" "mixed --n=16 --cases=4 --seed=14"
   "branch --cases=24 --seed=21" "branch --cases=12 --seed=22 --stall=2" "branch --n=2 --cases=12 --seed=23" "branch --n=16 --cases=6 --seed=24"
   "starve --cases=24 --seed=31" "starve --n=3 --cases=9 --seed=32" "bad --cases=24 --seed=41" "bad --n=2 --cases=12 --seed=42 --stall=2" "mixed --cases=20 --seed=15 --stall=0"
   "stop --cases=24 --seed=61" "stop --n=3 --cases=8 --seed=62 --stall=2" "reopen --cases=24 --seed=51" "reopen --n=3 --cases=8 --seed=52 --stall=2")
else S=("rb --gates=5000" "mixed --cases=6" "branch --cases=6" "starve --cases=4" "bad --cases=4" "mixed --n=3 --cases=2" "reopen --cases=4" "stop --cases=4"); fi
printf '%s\n' "${S[@]}" | xargs -P 6 -I{} bash -c 't=$(echo {} | tr -d "=-" | tr " " _); '"$PY"' bench.py '"$W"'/$t {} > '"$W"'/$t.txt 2>&1; tail -n 7 '"$W"'/$t.txt | cut -c1-600'

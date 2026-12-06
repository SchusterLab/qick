#!/bin/bash
# Wait for a vivado_job.sh job and exit as soon as something needs attention.
#
#   wait_job.sh JOBDIR [STALL_MIN=45] [QUEUED_MAX_MIN=30]
#
# Exit 0: the job ended (prints job.state). Exit 2: started, but no file under JOBDIR has
# changed for STALL_MIN minutes. Exit 3: still waiting for the lock after QUEUED_MAX_MIN
# minutes (prints who holds the lock). Exit 4: no job.state appeared within 5 minutes.
# Running means STARTED in job.state and files changing, not that some vivado process exists.
# A job without job.state (older launchers) counts as started; it has ended when JOBDIR/done exists.
DIR=$(realpath "$1"); STALL=${2:-45}; QMAX=${3:-30}; ST=$DIR/job.state
legacy=0; [ -f "$ST" ] || { [ -f "$DIR/run_build.sh" ] && legacy=1; }
t0=$(date +%s)
while :; do
    now=$(date +%s)
    if [ $legacy = 1 ]; then
        [ -f "$DIR/done" ] && { echo "DONE $(cat "$DIR/status" 2>/dev/null)"; exit 0; }
        state=STARTED
    elif [ -f "$ST" ]; then
        grep -q '^CLEANED' "$ST" && { cat "$ST"; exit 0; }
        state=$(awk '{print $1}' "$ST" | grep -E '^(QUEUED|STARTED|ENDED)$' | tail -1)
    else
        [ $((now - t0)) -gt 300 ] && { echo "NO_STATE $DIR"; exit 4; }
        state=NONE
    fi
    case $state in
    QUEUED)
        q=$(date -d "$(awk '/^QUEUED/{print $2}' "$ST")" +%s)
        if [ $((now - q)) -gt $((QMAX * 60)) ]; then
            lock=$(awk '/^QUEUED/{for(i=1;i<NF;i++) if($i=="lock") print $(i+1)}' "$ST")
            echo "QUEUED for $(((now - q) / 60)) min on $lock; holders:"
            for p in /proc/[0-9]*; do
                ls -l $p/fd 2>/dev/null | grep -q -- "-> $lock\$" &&
                    ps -o pid=,ppid=,etime=,time=,args= -p ${p#/proc/} | cut -c1-200
            done
            exit 3
        fi ;;
    STARTED|ENDED)
        if [ -z "$(find "$DIR" -type f -newermt "-$STALL minutes" -print -quit 2>/dev/null)" ]; then
            echo "STALLED: no file under $DIR changed in $STALL min"; tail -3 "$ST" 2>/dev/null; exit 2
        fi ;;
    esac
    sleep 120
done

#!/bin/bash
# Run one Vivado job under a lock file and leave no process behind when it ends.
#
#   setsid nohup vivado_job.sh LOCK JOBDIR CMD [ARGS...] > JOBDIR/outer.log 2>&1 < /dev/null &
#
# CMD runs niced inside /opt/xilinx/vivado-shell with JOBDIR as working directory.
# JOBDIR/job.state records QUEUED, STARTED, ENDED rc=N and CLEANED N, with times, so a
# job waiting for the lock cannot be mistaken for one that is running (see wait_job.sh).
#
# Why: Vivado's run manager (vrs, ISEWrap, out-of-context synthesis runs) can outlive a
# failed build. Those processes inherited the lock descriptor and held the lock for hours
# while doing nothing. Here CMD never gets the lock descriptor, and when CMD ends every
# leftover process of the job is stopped before the lock is released: the job's session,
# Vivado processes working in JOBDIR, and anything else holding the lock file, except other
# jobs' launchers: a job queued behind this one has the lock file open (its launcher and the
# flock child waiting in it) but does not hold the lock, and is not this job's to stop.
set -u
[ $# -ge 3 ] || { echo "usage: $0 LOCK JOBDIR CMD [ARGS...]" >&2; exit 64; }
LOCK=$(realpath "$1"); DIR=$(realpath "$2"); shift 2
ST=$DIR/job.state
# bash reads a script while running it: run a private copy so edits to this file (a git
# checkout, say) cannot change a job that is already queued or running
if [ -z "${VIVADO_JOB_COPY:-}" ]; then
    cp "$0" "$DIR/.vivado_job.sh" && VIVADO_JOB_COPY=1 exec bash "$DIR/.vivado_job.sh" "$LOCK" "$DIR" "$@"
fi
SID=$(ps -o sid= -p $$ | tr -d ' ')
log() { echo "$1 $(date -Is)${2:+ $2}" >> "$ST"; }

# true if $1 is this script or one of its descendants (the scan's own subshells; CMD has
# ended, so its orphans were reparented away from this script)
mine() {
    local q=$1
    while [ -n "$q" ] && [ "$q" -gt 1 ]; do
        [ "$q" = $$ ] && return 0
        q=$(awk '/^PPid:/{print $2}' /proc/$q/status 2>/dev/null)
    done
    return 1
}

# true if $1 or one of its ancestors is another container's Apptainer runtime parent (not in this
# job's session), or another job's launcher (vivado_job.sh, or its private
# copy, started for a different JOBDIR), or a descendant of another job's launcher still
# waiting for the lock. Launchers are recognised by their command line: "... vivado_job.sh LOCK
# JOBDIR CMD": the third word after the script is the JOBDIR.
other_job() {
    local q=$1 a d
    while [ -n "$q" ] && [ "$q" -gt 1 ]; do
        a=$(tr '\0' '\n' < /proc/$q/cmdline 2>/dev/null)
        # another container's runtime (Apptainer parent, its squashfuse/fuse-overlayfs daemons and
        # everything inside): never ours unless it is in this job's session
        case $a in "Apptainer runtime parent"*)
            [ "$(ps -o sid= -p $q 2>/dev/null | tr -d ' ')" != "$SID" ] && return 0 ;;
        esac
        d=$(echo "$a" | awk 'f==1{n++; if(n==2){print; exit}} /vivado_job\.sh$/{f=1}')
        if [ -n "$d" ]; then
            [ "$(realpath "$d" 2>/dev/null)" != "$DIR" ] && return 0
            return 1
        fi
        q=$(awk '/^PPid:/{print $2}' /proc/$q/status 2>/dev/null)
    done
    return 1
}

leftovers() {
    local p
    for p in $(candidates); do other_job $p || echo $p; done
}

candidates() {
    local p cwd cmd
    for p in /proc/[0-9]*; do
        p=${p#/proc/}
        mine $p && continue
        [ -O /proc/$p ] || continue
        cmd=$(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null) || continue
        [ -n "$cmd" ] || continue
        if [ "$(ps -o sid= -p $p 2>/dev/null | tr -d ' ')" = "$SID" ]; then
            case $cmd in *wait_job.sh*) continue ;; esac
            echo $p; continue
        fi
        cwd=$(readlink /proc/$p/cwd 2>/dev/null)
        case "$cwd/" in "$DIR"/*)
            case $cmd in *[Vv]ivado*|*ISEWrap*|*vrs*|*loader*|*Apptainer*|*hw_server*) echo $p; continue ;; esac ;;
        esac
        ls -l /proc/$p/fd 2>/dev/null | grep -q -- "-> $LOCK\$" && echo $p
    done
}

cleanup() {
    local pids n=0
    pids=$(leftovers | sort -un)
    if [ -n "$pids" ]; then
        n=$(echo $pids | wc -w)
        log LEFTOVER "$n:$(ps -o pid=,etime=,args= -p $(echo $pids | tr ' ' ,) | cut -c1-120 | tr -s ' ' | paste -sd ';')"
        kill -TERM $pids 2>/dev/null; sleep 10
        pids=$(leftovers | sort -un)
        if [ -n "$pids" ]; then
            log LEFTOVER_KILL "$(ps -o pid=,etime=,args= -p $(echo $pids | tr ' ' ,) | cut -c1-120 | tr -s ' ' | paste -sd ';')"
            kill -KILL $pids 2>/dev/null
        fi
        sleep 2
    fi
    log CLEANED "$n"
}

trap 'log KILLED; cleanup; exit 143' TERM INT HUP
[ -f "$ST" ] && mv -f "$ST" "$ST.prev"
log QUEUED "pid $$ sid $SID lock $LOCK cmd $*"
exec 9>>"$LOCK"
flock 9
log STARTED
( cd "$DIR" && exec 9>&- && exec nice -n 10 ${VIVADO_SHELL:-/opt/xilinx/vivado-shell} bash -c 'cd "$1" && shift && exec "$@"' job "$DIR" "$@" ) 9>&-
rc=$?
log ENDED "rc=$rc"
cleanup
exec 9>&-
exit $rc

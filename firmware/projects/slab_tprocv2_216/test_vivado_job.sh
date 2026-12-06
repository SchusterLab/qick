#!/bin/bash
# Stub tests for vivado_job.sh (no Vivado: VIVADO_SHELL is a pass-through). About 40 s on an idle machine (the /proc scans are slower under load).
#   firmware/projects/slab_tprocv2_216/test_vivado_job.sh [WORKDIR]
# 1. leftovers: a job whose CMD leaves a process in its session, one escaped with its cwd in the
#    job dir under a Vivado-like name, and one escaped holding the lock file: all three stopped,
#    CMD never sees the lock descriptor.
# 2. queued behind a cleaning job: job B is queued on the same lock while job A runs and cleans
#    up. B's launcher and its waiting flock have the lock file open; A's cleanup must not stop
#    them, and B must start after A's CLEANED and end normally.
# 3. another container: a process named like an Apptainer runtime parent, in its own session,
#    with its cwd in A's job dir and the lock file open, and a child of it (standing in for its
#    FUSE daemons) also holding the lock: A's cleanup must leave both alone.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); VJ=$HERE/vivado_job.sh
W=${1:-$(mktemp -d)}; mkdir -p "$W"; W=$(realpath "$W")
fail=0; ok() { echo "ok   $1"; }; bad() { echo "FAIL $1"; fail=1; }
printf '#!/bin/bash\nexec "$@"\n' > "$W/shell"; chmod +x "$W/shell"; export VIVADO_SHELL=$W/shell
L=$W/lock; : > "$L"
mkdir -p "$W/a" "$W/b"
cat > "$W/a/run.sh" <<EOS
#!/bin/bash
sleep 1001 &
setsid bash -c 'exec -a fake_vivado_vrs sleep 1002' &
setsid bash -c "exec 9>>$L; exec sleep 1003" &
echo "fd_in_cmd \$(ls -l /proc/\$\$/fd | grep -c -- '-> $L\$')"
sleep 3; exit 1
EOS
printf '#!/bin/bash\necho b ran\nexit 0\n' > "$W/b/run.sh"; chmod +x "$W/a/run.sh" "$W/b/run.sh"
setsid nohup "$VJ" "$L" "$W/a" ./run.sh > "$W/a/outer.log" 2>&1 < /dev/null &
until grep -q STARTED "$W/a/job.state" 2>/dev/null; do sleep 0.2; done
setsid nohup "$VJ" "$L" "$W/b" ./run.sh > "$W/b/outer.log" 2>&1 < /dev/null &
setsid bash -c "cd '$W/a' && exec 9>>'$L' && exec -a 'Apptainer runtime parent: fake.sif' bash -c 'exec -a fake_fuse_overlayfs sleep 1005 & wait'" &
FAKE=$!
sleep 1
for i in $(seq 1200); do grep -q "ENDED\|KILLED" "$W/b/job.state" 2>/dev/null && grep -q CLEANED "$W/b/job.state" && break; sleep 0.5; done
grep -q "fd_in_cmd 0" "$W/a/outer.log" && ok "CMD does not get the lock descriptor" || bad "CMD has the lock descriptor"
grep -q "^LEFTOVER .* 3:" "$W/a/job.state" && ok "job A: 3 leftovers stopped" || bad "job A leftovers: $(grep LEFTOVER "$W/a/job.state")"
pgrep -f "sleep 100[123]" > /dev/null && bad "a leftover survived" || ok "no leftover survives"
grep -q "^QUEUED" "$W/b/job.state" && grep -q "^STARTED" "$W/b/job.state" && ok "job B queued and started" || bad "job B: $(tr '\n' '|' < "$W/b/job.state")"
grep -q "^ENDED .* rc=0" "$W/b/job.state" && ok "job B ended rc=0" || bad "job B did not end normally"
grep -q "b ran" "$W/b/outer.log" && ok "job B's command ran" || bad "job B's command did not run"
ta=$(date -d "$(awk '/^CLEANED/{print $2}' "$W/a/job.state")" +%s 2>/dev/null); tb=$(date -d "$(awk '/^STARTED/{print $2}' "$W/b/job.state")" +%s 2>/dev/null)
[ -n "$ta" ] && [ -n "$tb" ] && [ "$tb" -ge "$ta" ] && ok "job B started after job A's CLEANED" || bad "job B started before A was cleaned ($tb < $ta)"
grep -q "$W/b" <(grep LEFTOVER "$W/a/job.state") && bad "job A's cleanup listed job B" || ok "job A's cleanup left job B alone"
alive() { [ -d /proc/$1 ] && ! grep -q '^State:.*Z' /proc/$1/status; }
FCHILD=$(pgrep -P $FAKE | head -1)
alive $FAKE && [ -n "$FCHILD" ] && alive $FCHILD && ok "another container's runtime and daemon left alone" || bad "another container's runtime was stopped"
grep -q "fake.sif\|fake_fuse" "$W/a/job.state" && bad "job A's cleanup listed the other container" || ok "job A's cleanup did not list the other container"
kill $FCHILD $FAKE 2>/dev/null
[ $fail = 0 ] && echo PASS || echo FAIL; exit $fail

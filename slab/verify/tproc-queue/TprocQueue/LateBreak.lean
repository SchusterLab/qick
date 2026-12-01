/-
BREAK (late dispatch): the ways an entry leaves late on the upstream rules,
as found and shrunk by the random search (LateSearch.lean, LateShrink.lean),
kept as kernel-checked examples. Each is also checked on the lab rules: the
late flag is set (or, for the stale push, why it is not).

Programs are decoded by `decodeProg`/`decodeEnv` (LateGen.lean): a push at
instruction j has time 2j + lead + b; on time needs time >= 10 t_clk after
the cycle in which port_we is presented (xsim calibration).
-/
import TprocQueue.LateGen

namespace TprocQueue.Late

set_option maxRecDepth 200000
set_option maxHeartbeats 0

/-- Run on the upstream rules / lab rules. -/
def todayRun (wave : Bool) (f : Feat) (p : List (Bool × Nat)) (e : List Nat) : CSt :=
  crun (todayCfg wave) (decodeProg f p) (decodeEnv f e)
def labRun (wave : Bool) (f : Feat) (p : List (Bool × Nat)) (e : List Nat) : CSt :=
  crun (designCfg wave) (decodeProg f p) (decodeEnv f e)

/-- 0. An on-time program: pushes 4 t_clk apart, 10 ahead. No late dispatch, flag clear. -/
example : allOnTime (todayRun false {} [(true,0),(false,0),(true,0),(false,0),(true,0)] []).r = true ∧
          (labRun false {} [(true,0),(false,0),(true,0),(false,0),(true,0)] []).r.flag = false := by decide

/-- 1. Pushed too close to its time (shrunk: one push at time 0, lead 0).
Any entry whose time is less than 10 t_clk after its port_we is late. -/
example : allOnTime (todayRun false {lead := 0} [(true, 0)] []).r = false ∧
          (labRun false {lead := 0} [(true, 0)] []).r.flag = true := by decide
-- the boundary: lead 9 late, lead 10 on time
example : allOnTime (todayRun false {lead := 9} [(true, 0)] []).r = false ∧
          allOnTime (todayRun false {lead := 10} [(true, 0)] []).r = true := by decide

/-- 2. Two entries on one port closer than the pop rate (shrunk: consecutive
pushes, times 10 and 12). A port pops at most once per 3 t_clk. -/
example : allOnTime (todayRun false {} [(true, 0), (true, 0)] []).r = false ∧
          (labRun false {} [(true, 0), (true, 0)] []).r.flag = true := by decide
-- 3 apart is fine
example : allOnTime (todayRun false {lead := 10} [(true, 0), (true, 1)] []).r = true := by decide

/-- 3. Queued behind a later entry (times 20 then 12): the FIFO is in push
order, so the second waits for the first. -/
example : allOnTime (todayRun false {} [(true, 10), (true, 0)] []).r = false ∧
          (labRun false {} [(true, 10), (true, 0)] []).r.flag = true := by decide

/-- 4. After a pause (shrunk: another queue pauses the core in its first
cycle). The instruction runs one c_clk later and its entry arrives late. -/
example : allOnTime (todayRun false {xp := true} [(true, 0), (false, 0)] [5]).r = false ∧
          (labRun false {xp := true} [(true, 0), (false, 0)] [5]).r.flag = true := by decide

/-- 5. Time stopped when the entry is due (shrunk: time_en low in t_clk
cycles 12-13). -/
example : allOnTime (todayRun false {stop := true} [(true, 0), (false, 0)] [0,0,0,0,0,0,1]).r = false ∧
          (labRun false {stop := true} [(true, 0), (false, 0)] [0,0,0,0,0,0,1]).r.flag = true := by decide

/-- 6. Time jumps over the entry's time (shrunk: +2 at the start). -/
example : allOnTime (todayRun false {jump := true} [(true, 0), (false, 0)] [12]).r = false ∧
          (labRun false {jump := true} [(true, 0), (false, 0)] [12]).r.flag = true := by decide

/-- 7. Wave port held off by tready when the entry is due (shrunk). -/
example : allOnTime (todayRun true {rdy := true} [(true, 0), (false, 0)] [0,0,0,0,0,0,3]).r = false ∧
          (labRun true {rdy := true} [(true, 0), (false, 0)] [0,0,0,0,0,0,3]).r.flag = true := by decide

/-- 8. Stale push across a core reset (shrunk: reset at the end of the first
c_clk cycle). The old program's entry is dispatched in the new program. Its
time (10) is ahead of the restarted clock, so it leaves "on time" and the
late flag does not see it: the late flag cannot replace a fix of push_r. -/
example : noStaleDispatch (todayRun false {rst := true} [(true, 0), (false, 0)] [4]) = false ∧
          noStaleDispatch (labRun false {rst := true} [(true, 0), (false, 0)] [4]) = false ∧
          (labRun false {rst := true} [(true, 0), (false, 0)] [4]).r.flag = false := by decide

/-- 9. Double dispatch (upstream trigger/data ports): time_en falls in the
cycle after a pop, the FIFO read enable (`time_en_r`) is then low, the entry
stays at the head and is popped again when time runs. Reproduced in xsim
(sim/run_disp.sh, UPSTREAM_RDEN=1). The lab read enable removes it. -/
def envDup : List Env :=
  List.replicate 13 Env.run ++ List.replicate 4 ⟨false, 0, true, false, false⟩ ++ List.replicate 20 Env.run

example : noDup (crun (todayCfg) [some 10] envDup).r = false ∧
          noDup (crun (designCfg) [some 10] envDup).r = true := by decide

end TprocQueue.Late

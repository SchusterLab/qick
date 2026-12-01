# Source files and defines per core configuration (sourced by mksim.sh and the
# synthesis queue). Sets CORE_FILES (list), CORE_DEFS (list of NAME or NAME=VALUE),
# CORE_INC (include dirs). EXT is the directory holding the clones (ext/ of the worktree).
core_setup() {
  local cfg=$1 rr=0
  CORE_FILES=(); CORE_DEFS=(); CORE_INC=()
  # suffix _rr: the harness registers every data request before decoding it (COND_REQ_REG);
  # _rrr: and registers the read data after its mux too (COND_RSP_REG)
  if [[ $cfg == *_rrr ]]; then cfg=${cfg%_rrr}; rr=2;
  elif [[ $cfg == *_rr ]]; then cfg=${cfg%_rr}; rr=1; fi
  local H="$HERE/rtl"
  case $cfg in
    helper)
      CORE_FILES=("$H/q2_helper.sv") ;;
    rq_*)
      CORE_FILES=("$EXT/riscq/conductor_rtl/$cfg.v" "$H/wrap_riscq.sv"); CORE_DEFS=("RQ_MOD=$cfg")
      if [ $cfg = rq_np_short ]; then CORE_DEFS+=(RQ_SHORT); fi ;;
    ibex_*)
      local I=$EXT/ibex P=$EXT/ibex/vendor/lowrisc_ip/ip/prim/rtl G=$EXT/ibex/vendor/lowrisc_ip/ip/prim_generic/rtl
      CORE_FILES=($I/rtl/ibex_pkg.sv $I/rtl/ibex_cheriot_pkg.sv $P/prim_util_pkg.sv $P/prim_mubi_pkg.sv
        $P/prim_secded_pkg.sv $P/prim_count_pkg.sv $P/prim_cipher_pkg.sv $G/prim_ram_1p_pkg.sv
        $(ls $I/rtl/*.sv | grep -v -E 'pkg|tracer|tracing')
        $G/prim_buf.sv $G/prim_flop.sv $G/prim_clock_gating.sv $G/prim_clock_mux2.sv $G/prim_ram_1p.sv
        $G/prim_and2.sv $G/prim_flop_en.sv $P/prim_lfsr.sv $P/prim_count.sv $P/prim_mubi4_sender.sv
        $P/prim_mubi4_sync.sv $P/prim_secded_inv_*.sv $P/prim_ram_1p_scr.sv $P/prim_fifo_sync.sv
        $P/prim_fifo_sync_cnt.sv $P/prim_prince.sv $P/prim_subst_perm.sv $P/prim_ram_1p_adv.sv
        $P/prim_onehot_check.sv $P/prim_sec_anchor_buf.sv $P/prim_sec_anchor_flop.sv "$H/wrap_ibex.sv")
      CORE_INC=($I/rtl $P $EXT/ibex/vendor/lowrisc_ip/dv/sv/dv_utils)
      case $cfg in
        ibex_small) ;;
        ibex_maxperf) CORE_DEFS=(IBEX_MAXPERF) ;;
        ibex_small_zbb) CORE_DEFS=(IBEX_ZBB) ;;
        *) echo "unknown $cfg"; return 1 ;;
      esac ;;
    pico_*)
      CORE_FILES=("$EXT/picorv32/picorv32.v" "$H/wrap_picorv32.sv")
      case $cfg in
        pico_barrel) CORE_DEFS=(PICO_BARREL) ;;
        pico_2cyc)   CORE_DEFS=(PICO_BARREL PICO_2CYC) ;;
        pico_small)  CORE_DEFS=() ;;
        *) echo "unknown $cfg"; return 1 ;;
      esac ;;
    *) echo "unknown $cfg"; return 1 ;;
  esac
  if [ $rr -ge 1 ]; then CORE_DEFS+=(COND_REQ_REG); fi
  if [ $rr = 2 ]; then CORE_DEFS+=(COND_RSP_REG); fi
}

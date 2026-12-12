package riscq.riscv.test

import spinal.core._
import spinal.lib.misc.pipeline.Payload
import spinal.lib.misc.plugin.FiberPlugin
import riscq.riscv.{Global, Riscq, RiscqParam}
import riscq.riscv.misc.PipelinePlugin
import riscq.riscv.decode.Decode
import riscq.riscv.fetch.Fetch
import riscq.riscv.execute.{Execute, LsuPlugin}
import riscq.riscv.csr.CsrPlugin
import riscq.riscv.regfile.RegFilePlugin

/** RVFI (RISC-V Formal Interface) outputs for riscv-formal. Lab addition (SchusterLab fork).
 *
 *  Observation only: the plugin reads existing pipeline payloads and plugin signals and adds
 *  pipeline registers for its own payloads; it drives nothing the core uses.
 *
 *  Retirement point: `regWriteAt` (= jumpAt), on `down.isFiring`. Every instruction that fires
 *  at executeAt reaches regWriteAt (nothing flushes or halts regWriteAt), and regWriteAt is where
 *  the register file is written, so `rd_wdata` is the value actually written (with
 *  lateWriteback, RD_DATA is only formed there).
 *
 *  `rd_addr`/`rd_wdata` follow the register file's write enable. A taken branch/jump to a
 *  misaligned target traps at regWriteAt (patch 0006, `Execute.LATE_TRAP`): trap = 1, pc_wdata =
 *  mtvec, no rd write.
 *
 *  Values captured at executeAt (on the cycle the instruction fires) and carried to regWriteAt:
 *   - rs1/rs2: the operands registered into executeAt (`Execute.RS1_DATA`/`RS2_DATA`, after the
 *     forward at regReadAt), reported only for instructions that read that register;
 *   - memory: the core's own data-bus word address, byte masks, store data and the load word;
 *   - trap and the next PC: trap/mret -> the CSR redirect target; otherwise TAKE ? target : pc+4.
 *  Memory interface convention: RISCV_FORMAL_ALIGNED_MEM (word address + byte masks); a load
 *  reports rmask 1111 because the core reads the whole word.
 */
object RvfiPlugin extends AreaObject {
  val R_RS1_ADDR  = Payload(UInt(5 bits))
  val R_RS2_ADDR  = Payload(UInt(5 bits))
  val R_RS1_RDATA = Payload(Bits(32 bits))
  val R_RS2_RDATA = Payload(Bits(32 bits))
  val R_TRAP      = Payload(Bool())
  val R_PC_WDATA  = Payload(Bits(32 bits))
  val R_MEM_ADDR  = Payload(Bits(32 bits))
  val R_MEM_RMASK = Payload(Bits(4 bits))
  val R_MEM_WMASK = Payload(Bits(4 bits))
  val R_MEM_RDATA = Payload(Bits(32 bits))
  val R_MEM_WDATA = Payload(Bits(32 bits))
}

case class RvfiBundle() extends Bundle {
  val valid     = Bool()
  val order     = UInt(64 bits)
  val insn      = Bits(32 bits)
  val trap      = Bool()
  val halt      = Bool()
  val intr      = Bool()
  val mode      = Bits(2 bits)
  val ixl       = Bits(2 bits)
  val rs1_addr  = UInt(5 bits)
  val rs2_addr  = UInt(5 bits)
  val rs1_rdata = Bits(32 bits)
  val rs2_rdata = Bits(32 bits)
  val rd_addr   = UInt(5 bits)
  val rd_wdata  = Bits(32 bits)
  val pc_rdata  = Bits(32 bits)
  val pc_wdata  = Bits(32 bits)
  val mem_addr  = Bits(32 bits)
  val mem_rmask = Bits(4 bits)
  val mem_wmask = Bits(4 bits)
  val mem_rdata = Bits(32 bits)
  val mem_wdata = Bits(32 bits)
}

class RvfiPlugin(p: RiscqParam) extends FiberPlugin {
  import RvfiPlugin._

  val logic = during setup new Area {
    val pp   = host[PipelinePlugin]
    val lock = retains(pp.elaborationLock)
    awaitBuild()
    require(p.xlen == 32 && p.fetchPcWidth.isEmpty, "RvfiPlugin: RV32, full-width PC only")

    val lsu = host[LsuPlugin].logic.get.lsu
    val dBus = host[LsuPlugin].logic.get.dBus
    val csr = host[CsrPlugin].logic.get.csr
    val csrRedirect = host[CsrPlugin].logic.get.redirect
    val csrMtvec = host[CsrPlugin].logic.get.mtvecTarget
    val rfWrite = host[RegFilePlugin].logic.get.write

    val ce = pp.ctrl(p.executeAt)
    val cw = pp.ctrl(p.regWriteAt)

    val atExec = new ce.Area {
      val word   = apply(Fetch.WORD)
      val opcode = word(6 downto 0)
      val f3     = word(14 downto 12)
      val isSystem = opcode === B"1110011"
      // Instructions that read rs1 / rs2 (RV32I + Zmmul + Zicond, Zicsr register forms).
      val usesRs1 = opcode === B"1100111" || opcode === B"1100011" || opcode === B"0000011" ||
        opcode === B"0100011" || opcode === B"0010011" || opcode === B"0110011" ||
        (isSystem && !f3(2) && f3 =/= 0)
      val usesRs2 = opcode === B"1100011" || opcode === B"0100011" || opcode === B"0110011"
      val legal = apply(Decode.LEGAL)
      R_RS1_ADDR  := (legal && usesRs1) ? apply(Decode.RS1) | U(0, 5 bits)
      R_RS2_ADDR  := (legal && usesRs2) ? apply(Decode.RS2) | U(0, 5 bits)
      R_RS1_RDATA := (legal && usesRs1 && apply(Decode.RS1) =/= 0) ? apply(Execute.RS1_DATA) | B(0, 32 bits)
      R_RS2_RDATA := (legal && usesRs2 && apply(Decode.RS2) =/= 0) ? apply(Execute.RS2_DATA) | B(0, 32 bits)

      // Trap: the CSR plugin's exception (ecall/ebreak/illegal); it includes down.isFiring.
      R_TRAP := csr.exception
      R_PC_WDATA := (csrRedirect.valid ? csrRedirect.payload |
        (apply(Execute.TAKE) ? apply(Execute.TARGET_ALIGNED) | apply(Execute.LINK_PC))).asBits

      val isLoad  = apply(LsuPlugin.IS_LOAD)
      val isStore = apply(LsuPlugin.IS_STORE)
      val mem     = lsu.active
      R_MEM_ADDR  := mem ? (lsu.addr & ~U(3, 32 bits)).asBits | B(0, 32 bits)
      R_MEM_RMASK := (mem && isLoad) ? B"1111" | B"0000"
      R_MEM_WMASK := (mem && isStore) ? dBus.cmd.mask | B"0000"
      R_MEM_RDATA := (mem && isLoad) ? lsu.word | B(0, 32 bits)
      R_MEM_WDATA := (mem && isStore) ? lsu.storeData | B(0, 32 bits)
    }

    val rvfi = out(RvfiBundle())
    val atWrite = new cw.Area {
      val order = Reg(UInt(64 bits)) init 0
      val fire  = down.isFiring
      when(fire) { order := order + 1 }
      // The register file's own write enable (includes the misaligned-target suppression).
      val doWrite = rfWrite.doWrite
      val lateTrap = apply(Execute.LATE_TRAP)
      rvfi.valid     := fire
      rvfi.order     := order
      rvfi.insn      := apply(Fetch.WORD)
      rvfi.trap      := apply(R_TRAP) || lateTrap
      rvfi.halt      := False
      rvfi.intr      := False
      rvfi.mode      := B"11"
      rvfi.ixl       := B"01"
      rvfi.rs1_addr  := apply(R_RS1_ADDR)
      rvfi.rs2_addr  := apply(R_RS2_ADDR)
      rvfi.rs1_rdata := apply(R_RS1_RDATA)
      rvfi.rs2_rdata := apply(R_RS2_RDATA)
      rvfi.rd_addr   := doWrite ? apply(Decode.RD) | U(0, 5 bits)
      rvfi.rd_wdata  := doWrite ? apply(Execute.RD_DATA) | B(0, 32 bits)
      rvfi.pc_rdata  := apply(Global.PC).asBits
      rvfi.pc_wdata  := lateTrap ? csrMtvec.asBits | apply(R_PC_WDATA)
      rvfi.mem_addr  := apply(R_MEM_ADDR)
      rvfi.mem_rmask := apply(R_MEM_RMASK)
      rvfi.mem_wmask := apply(R_MEM_WMASK)
      rvfi.mem_rdata := apply(R_MEM_RDATA)
      rvfi.mem_wdata := apply(R_MEM_WDATA)
    }

    lock.release()
  }
}

/** Emit the conductor configuration (no predictors, Zmmul with registered operands, Zicond) with
 *  RVFI outputs: `CONDUCTOR_OUT=dir mill runMain riscq.riscv.test.RvfiGen`. */
object RvfiGen extends App {
  val out = sys.env.getOrElse("CONDUCTOR_OUT", "conductor_rtl")
  val p = RiscqParam(withZicond = true, mulRegOperands = true)
  SpinalConfig(targetDirectory = out).generateVerilog {
    val r = Riscq(p.pluginsNoPredict() :+ new RvfiPlugin(p))
    r.setDefinitionName("rq_np_zicond_mulreg_rvfi")
    r
  }
}

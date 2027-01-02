# A lab board system image in place of PYNQ (A37, draft)

Status: first plan, nothing built. The lab head (2026-12-20): "I actually think we should make our own
[PYNQ]-like system image". Companion to qick-serve (A36), the board server that replaces Pyro.

## What the boards get from PYNQ today

| need | PYNQ piece | used by |
|---|---|---|
| Linux, device tree, boot files for each board (ZCU216, ZCU208, RFSoC 4x2) | the PYNQ SD image (Ubuntu root) | everything |
| loading a bitstream and its hardware description at run time | `pynq.Overlay` (FPGA manager, hwh parsing, IP dictionary) | `QickSoc`, QICK II `Qick2Soc`, RISC-Q driver |
| register access | `pynq.MMIO` (via `/dev/mem` or UIO) | all drivers |
| DMA buffers | `pynq.allocate` on the CMA pool | readout buffers, RISC-Q host window |
| RF data converter control | `xrfdc` (Python binding over the Xilinx RFdc C driver and libmetal) | Nyquist zones, NCOs, DAC current, ADC DSA, MTS |
| reference clocks | `xrfclk` (LMK/LMX programming over I2C/SPI) | clock set-up at load |
| board sensors, DAC_AVTT, fans | i2c, lm-sensors, GPIO expander | `qick.board_utils` |
| Python with numpy | the PYNQ venv | the library, the servers |
| remote access | Jupyter, Pyro (ours) | being replaced by qick-serve |

## What hurts

- Two generations in the lab at once: PYNQ 2.7 boards run Python 3.8 (BF1, BFG1, metlab), PYNQ 3.x
  boards a newer one. Library and server code must stay 3.8-compatible, and fixes differ by image.
- A fixed 128 MB CMA pool. On BF1, RISC-Q could not start until its host window was cut to 16 MB.
- PYNQ (2.7 to 4.1.0) never frees a DMA buffer while the process lives. With the 128 MB pool, a server that had loaded about
  40 images could load no more (BFG1, 2 January 2027). `qick/dma.py` works around it; an image of ours would carry the fixed
  PYNQ and a larger pool, and restart the server by itself when it dies.
- Device numbering that depends on the image (the DAC_AVTT expander's `/dev/gpiochipN`, B27 in
  UPSTREAM-LOG).
- A large Ubuntu root with Jupyter and desktop parts we do not use. Slow boots, and every board
  drifts as people install things.
- Services started from notebooks or by hand: `BOARD` missing in a plain root shell (11-26), the
  bfg1 engine keeping its first configuration, servers that do not come back after a reboot.

## What a lab image would be

The goal (lab head, 12-20): "set up to work out of the box with qick having the bit files, drivers,
qickserve etc". A board flashed with it comes up serving QICK with no manual steps:

- the lab's firmware images for that board type already in qick-serve's registry (stock tProc, lab
  line 2, and the QICK II / RISC-Q images as they are delivered), each with its manifest and sha256,
  and a default image loaded at boot;
- the drivers (RFdc, clocks, the RF board, sensors) and the QICK library installed and matched to
  those images;
- qick-serve running at boot. A first-boot step sets the hostname, takes the board's token by the
  lab's claim-link convention, and announces the board (type, image version, firmware list) to the
  lab platform, which then lists it as available.


- One image per board type, built reproducibly from a recipe in this repository, versioned, with a
  manifest (kernel, device tree, Python, numpy, xrfdc/libmetal, QICK library commit) that qick-serve
  reports in its `welcome`.
- A current Python with numpy, the QICK library at a pinned lab version, qick-serve as a systemd
  service started at boot with its configuration, tokens and image registry in fixed places.
- CMA sized for the lab's use (QICK buffers plus RISC-Q host windows), set in the device tree or
  kernel command line.
- Stable device names (udev rules for the GPIO expander, I2C buses).
- No Jupyter or desktop. Notebooks run on the PC and talk to qick-serve.
- A read-mostly root with board state (tokens, registry, logs, calibration files) on a separate
  partition, so an update replaces the system without touching the state.
- An update scheme that works on a board inside a closed setup without anyone touching the SD card:
  two root partitions (A/B), boot the new one once, fall back to the old one if qick-serve does not
  come up.

## Set-up partition and configurator (lab head, 12-20)

"a configurator that runs from a separate partition on the [SD] card image that writes a config
file to set up the networking etc so that the setup process is easier."

- The image has a small FAT partition (`QICKSETUP`) that any PC can open when the card is
  plugged in, as a camera card would be. It holds `qick-setup.toml` and the configurator.
- The configurator is one self-contained HTML page on that partition that runs offline in a
  browser on Windows, macOS or Linux. It asks for hostname, network (DHCP, or static address,
  gateway, DNS; Wi-Fi where the board has it), time server, the board's role (bench or which
  setup), a one-time claim link for the qick-serve token, the default firmware image, and
  optionally an SSH public key. It checks the values and writes `qick-setup.toml` back to the
  partition. A plain text editor works too, and the file is commented.
- On boot, a first-boot service on the board reads the file, applies it (network, hostname, NTP,
  token claim, default image), records what it applied and any errors to
  `QICKSETUP/qick-setup-result.txt`, so the person can read the outcome on a PC if the board
  never appears on the network. Secrets (claim link, keys) are removed from the file once used.
- Re-running set-up is editing the file and rebooting. A board's identity (serial, MAC
  addresses, board type) is written to the partition on first boot so the configurator shows
  which board the card belongs to.

## Ways to build it, by risk

1. **PYNQ's own build flow (sdbuild) with our changes**: same kernel, device trees and xrfdc as now,
   with a newer Ubuntu root, a lab package set, qick-serve, CMA and udev changes. Lowest risk: the
   board support parts are the ones already working in the lab. It stays tied to PYNQ's release
   cadence and its Ubuntu base.
2. **A Debian/Ubuntu root on the Xilinx kernel and device trees, without the PYNQ framework**: our
   own small layer for overlay loading (FPGA manager + hwh parsing), MMIO and CMA buffers, and the
   RFdc driver binding taken from PYNQ's xrfdc or the Xilinx embeddedsw sources. Medium risk: the
   RFdc binding and MTS have to be carried over and checked against today's behaviour, board by board.
3. **A minimal Yocto/PetaLinux image**: smallest and fully reproducible, read-only root by design.
   Highest risk and the most to build and keep up (cross-built Python and numpy, every driver).

**Found 12-20:** PYNQ 4.0 ("Verona") already moved its build to AMD's Yocto-based Embedded
Development Framework 2025.2, with an Ubuntu 24.04 root and Python 3.12, and no PetaLinux. The
build runs in Docker and needs Vivado and Vitis 2025.2 on the host, with about 100 GB of disk.
A board needs `<BOARD>.spec` and `edf.env`, and its device tree is generated from an XSA. ZCU216
and ZCU208 are not official 4.0 boards. A third-party ZCU216 port of 4.0 (Seguar/ZCU216-PYNQ)
reports booting on a ZCU216 with CLK104 and passing RF tile and multi-tile-sync checks
(not verified by us; its licence still to read before using anything from it). So option 1 on
4.0 gives most of option 3 (a Yocto-built kernel and boot) with PYNQ's board support kept.

Recommendation: start with 1 to get the reproducible image, the service, CMA, stable names and the
A/B update in place on one idle board. Move to 2 only if PYNQ's layer itself gets in the way. The
QICK library's dependence on `pynq` (Overlay, MMIO, allocate, xrfdc) should go behind one small
interface either way, so option 2 stays open and the fakes in the tests use the same seam.

## Checks before any board moves

- The board's own test set passes on the new image as on the old one: converter PLL lock, tone out,
  readout, MTS where used, DAC_AVTT unchanged, sensors read.
- Each lab image (stock tProc, lab, QICK II, RISC-Q) loads, and identity checks pass.
- A board can go back to its previous SD image or A/B slot remotely.

## Choices for the lab head

Asked for again on 2 January 2027, "low priority", "to make it really easy to install", and to be maintained. Unless told otherwise:
PYNQ's build flow first, the ZCU216 first, A/B updates from the start. Needed from a person: a spare ZCU216 and its SD card.

- Base: PYNQ's build flow first (recommended), or skip straight to our own layer?
- Boards: which board types and which board first (an idle ZCU216 on the bench, not a fridge setup)?
- Remote updates (A/B with fallback) from the start, or SD-card swaps at first?

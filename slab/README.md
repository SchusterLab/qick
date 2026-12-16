# Schuster Lab fork of QICK

This is `SchusterLab/qick`, the lab's fork of
[openquantumhardware/qick](https://github.com/openquantumhardware/qick).
Everything in this `slab/` directory, and `CLAUDE.md` at the root, exists only
in the fork. Everything else is upstream code plus whatever lab changes are
listed in [CHANGES.md](CHANGES.md).

## Installing the lab version

    pip install git+https://github.com/SchusterLab/qick

To pin an experiment to an exact version, use a commit hash:

    pip install git+https://github.com/SchusterLab/qick@<commit>

## Versions

`qick.__version__` is upstream's number with the lab release number appended:
`0.2.450.1` is the first lab release on upstream 0.2.450. The lab number is
in `qick_lib/qick/LAB_VERSION`; upstream's `VERSION` is never edited.

- `<upstream>.0` means upstream plus lab changes not yet released.
  `slab/sync-upstream.sh` resets the counter to 0 whenever a merge changes
  upstream's number.
- Between releases, `main` reports the last release's number although it may
  have newer lab commits; pin by tag or commit hash when it matters.
- Each release ships its notes and the matching firmware builds inside the
  package: `qick/LAB_RELEASE.md` and `qick/lab_firmware.json`, read with
  `qick.lab_release.notes()`, `.firmware()`, and `.identify(bitfile)` (which
  finds a build by the sha256 of its `.bit` or `.hwh`).

To make a release:
1. Increase `qick_lib/qick/LAB_VERSION` by one.
2. Add a section `## <version> (<date>)` to `qick_lib/qick/LAB_RELEASE.md`:
   what changed for users, and which firmware goes with it.
3. Add each new firmware build to `qick_lib/qick/lab_firmware.json` with its
   sha256s and whether it has run on a board.
4. Run `slab/tests/`, commit, tag `slab-<version>` (annotated), and push
   `main` and the tag.

The library on the board and the library on the PC have to match. If you
install this fork on a PC, install the same commit on the board.
Installing a release on a board and a PC, loading its firmware, and going
back: [DEPLOY.md](DEPLOY.md).

## Branches

| Branch | What it is | Rule |
|---|---|---|
| `main` | Upstream `main` plus lab changes. This is what the lab installs. | Upstream comes in by merge. Never rewritten or force-pushed. |
| `feat/<topic>` | A change meant to go back upstream. | Branch from `upstream/main`, not from `main`, so the pull request carries only that change. |
| `lab/<topic>` | A change the lab wants that upstream may not. | Branch from `main`, merge back into `main`. |
| `variant/<name>` | A customised lab version kept for a person or group (different code, defaults or firmware sources). | Branch from `main`; merge `main` into it regularly, never the reverse. A fix that everyone needs goes to `main` on a `lab/` branch first. |

### Variants

Most customisation needs no branch:
- **Firmware:** a variant is a named preset in the lab design generator
  (`firmware/projects/slab_tprocv2_216/make_bd.py --variant <name>`): buffer
  type and sizes, program memory, and so on. Adding one is adding one entry
  there; every build records its variant.
- **Library:** behaviour that differs between setups belongs in options or
  configuration, not in a fork of the code.

A `variant/<name>` branch is for changes that cannot be expressed that way.
It carries a file `qick_lib/qick/LAB_VARIANT` holding its name, so its
version reads e.g. `0.2.450.1+weighted` (a PEP 440 local version: pip treats
it as `0.2.450.1` plus a label). It is kept current by merging `main` into
it; its release notes list what it changes relative to `main`.

A change that is useful to everyone goes on a `feat/` branch, is opened as a
pull request against `openquantumhardware/qick`, and is merged into `main` here
in the meantime if the lab needs it before upstream takes it. When upstream
merges it, the next sync absorbs it.

Lab-only files live under `slab/` so that syncs do not conflict. Avoid editing
`qick_lib/qick/VERSION`: upstream rewrites it on every pull request.

## Keeping up with upstream

    slab/sync-upstream.sh          # fetch upstream and merge it into main
    slab/sync-upstream.sh --push   # the same, then push main to the fork

The script stops without changing anything if the working tree is dirty or you
are not on `main`, and it aborts the merge if there are conflicts.

Remotes in a working checkout:

    origin    git@github.com:SchusterLab/qick.git
    upstream  https://github.com/openquantumhardware/qick

## Working on it

    python3 -m venv .venv && .venv/bin/pip install -e .

The library imports without `pynq`, so programs can be built and compiled on
any machine from a saved board configuration (`QickConfig("config.json")`).
Anything that touches the FPGA needs a board.

## Building firmware

The lab machine has Vivado 2024.1 (the newest its licence allows); upstream's
projects are written for 2023.1. The lab has one ZCU216 firmware, built from
the QICK-box (RF board v2) design and used on boxes and bare ZCU216 boards
alike. Its project `firmware/projects/slab_tprocv2_216` is set up for 2024.1.
Variants (buffer type, memory sizes, ...) are named presets in `make_bd.py`
(`python3 make_bd.py --list`); `standard` is the lab image.
On every variant the tProc triggers 0-4 also come out, ungated, on the
ZCU216 PMOD0 header at the eval design's pins (trig_n on PMOD0_n, OR-ed with
the `pmod_led_gpio` bits that the RF-board design puts there), and on the
gated SPARE0-4 lines of the RF board. `standard-intclk` is the same image on
the integer clock plan (`clocks = "integer"`, see `slab/notes/clock-plan.md`
on `lab/clock-plan`); it is experimental until it has run on a board.
`--sg-b` (any variant) puts the candidate-B generator `axis_sg_b_v1` on
generator channel 0 (`lab/qick2-generator`); the one full image built with it
misses timing on the generator clock (NOTEBOOK 2026-11-29).

    cd firmware/projects/slab_tprocv2_216
    python3 make_bd.py --variant standard --info <out>/build.json
    vivado -mode batch -source build.tcl -tclargs standard 0x<uid from build.json>
    vivado -mode batch -source polish.tcl -tclargs <routed.dcp> <outdir> 0x<uid>   # if short on timing
    vivado -mode batch -source fix_casc.tcl -tclargs <routed.dcp> <outdir> 0x<uid> # if write_bitstream stops on DRC CASC-31
    python3 finish_build.py <out> --bit ... --hwh ... --timing ... --util ...

`make_bd.py` must run in the git checkout (it records the commit); commit
first so the build description names a clean commit. Machine load has
crashed Vivado runs here ("library is corrupt", segfaults); reopen the
project and relaunch the failed run. One failure was a single flipped bit in a
generated IP source (NOTEBOOK 2026-11-29): if an out-of-context run fails on
an encrypted file it cannot decrypt, compare that file with the Vivado
install before relaunching. On the lab machine Vivado runs in a container that cannot
see `/home/projects`, so copy `firmware/` (without the other projects) to a
directory under `/tmp` or `/home/slab` and run
`/opt/xilinx/vivado-shell vivado ...` there.

The licence covers the ZCU216 part only, not the ZCU111 or RFSoC4x2.

[NOTEBOOK.md](NOTEBOOK.md) is the running log of what was tried and found.
[IDEAS.md](IDEAS.md) tracks the lab head's ideas, requests and open decisions, with where each stands.
[UPSTREAM-LOG.md](UPSTREAM-LOG.md) is the summary kept for the QICK maintainers: bugs and fixes in the
existing firmware and library, tools, and new designs with their reasoning. Add an entry whenever a finding
would matter to upstream.

## RISC-Q checkpoint checker

`slab/riscq-check/check_dcp.sh CHECKPOINT CONFIG_JSON OUT_DIR [--policy bf1-policy.json]` checks
a routed RISC-Q checkpoint submitted for BF1: timing, forbidden DACs tied to zero at the converter,
RF-board pins never driven, RFDC configuration, and the config's DAC/ADC map. Only if every check
passes does it write `top.bit` and `top.hwh` from that checkpoint. Details and test results: `slab/riscq-check/README.md`.


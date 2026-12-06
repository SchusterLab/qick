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

## Three firmware lines

Each line is a firmware family with its own matching library (decided 12-06, `IDEAS.md` F11). In the lab
head's words: "We should make sure we verify everything makes sense with 1. before submitting things to
maintainers, we should use 2 as our default until we are ready to try out 3."

| | Line 1: stock + fixes | Line 2: lab (default) | Line 3: QICK II |
|---|---|---|---|
| What | Upstream's design and library plus only the bug fixes on the upstream list (`UPSTREAM-LOG.md`) | Stock plus fixes plus lab improvements (weighted buffers, late flag, time-sync grid, RF-board gate, firmware UID, library checks); no architectural overhaul | The experimental new design |
| Source branch | `lab/line1`: `upstream/main` with the `feat/` fix branches merged, one merge per branch, plus build tooling in `slab/line1/` | `main` (and `lab/` branches on their way to it) | `lab/qick2-*` |
| Firmware | `qick_tprocv2_216_rfbv2_standard` as committed, Vivado 2024.1 (`slab/line1/prep.py`) | `firmware/projects/slab_tprocv2_216`, `make_bd.py --variant <v>` | `lab/qick2-top` configurator |
| Library | the `lab/line1` checkout | `main` (`0.2.450.N`) | `lab/qick2-top` |
| Image directory | `line1_tprocv2_216rfb_<date>[-<n>]` | `slab_tprocv2_216rfb_<date>_<variant>` (as before) | `qick2_<date>_<config>` |
| Manifest | `lab_firmware.json`, `"line": 1` | `"line": 2` (entries without the field are line 2) | `"line": 3` |
| Release notes | `LAB_RELEASE.md`, section "Line 1" | the numbered releases | QICK II notes on its branch |
| Defaults | upstream's; every new feature off (the dither stage is opt-in) | lab defaults, all explicit (`prog.describe()`): DAC dither on for known RF outputs; phase reference 'free' unless a program asks for 't0' | its own |

Current images: line 1 has none yet (the first, from `lab/line1`, is being built). Line 2's default is
`slab_tprocv2_216rfb_2026-11-29_standard-r31` (v6 generators, weighted buffers, the three tProc fixes,
late flag) until its successor passes a board run.

The successor is `slab_tprocv2_216rfb_2026-12-05_standard-zc`, harness alias `l2zc`. It is r31 plus the
crossing fix (B29) and the dither stage. It goes with the 12-06 library: dither on for known RF outputs at
initialization, phase reference 'free' unless written, weighted-buffer scale, dispatch checks, and
`lab_settings()`/`describe()`.

The `-sgb` images are line 2 with a line-3 generator, for comparison only.

Rules:
- A fix enters line 1 only as a `feat/` branch from `upstream/main`, so each one maps to one possible pull
  request; `lab/line1` is rebuilt by merging them, never by editing it directly (except `slab/line1/`).
- A fix is offered upstream only after a board run on a line-1 image that contains it.
- Line 2 takes the same `feat/` branches (by merge into `main`) plus lab changes; QICK II pieces stay in line 3
  (an sg_b image is a line-2 image with a line-3 part, built for comparison, not a default).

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

Run long builds through `vivado_job.sh`, one job per lock file, and watch them with `wait_job.sh`:

    setsid nohup vivado_job.sh <lock> <jobdir> ./run_build.sh > <jobdir>/outer.log 2>&1 < /dev/null &
    wait_job.sh <jobdir>    # exit 0 ended, 2 no file changed for 45 min, 3 still waiting for the lock

`<jobdir>/job.state` records when the job was queued, started and ended. A job waiting for the
lock therefore cannot pass for a running one; a running vivado process proves nothing. The
launcher keeps the lock descriptor away from Vivado. When the job ends, it stops every process
the job left behind before releasing the lock. Leftover run-manager trees from a failed
synthesis once held the lock for nine hours (NOTEBOOK 2026-12-06).

The licence covers the ZCU216 part only, not the ZCU111 or RFSoC4x2.

[NOTEBOOK.md](NOTEBOOK.md) is the running log of what was tried and found.
[IDEAS.md](IDEAS.md) tracks the lab head's ideas, requests and open decisions, with where each stands.
[UPSTREAM-LOG.md](UPSTREAM-LOG.md) is the summary kept for the QICK maintainers: bugs and fixes in the
existing firmware and library, tools, and new designs with their reasoning. Add an entry whenever a finding
would matter to upstream.

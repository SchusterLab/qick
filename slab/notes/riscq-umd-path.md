# RISC-Q on lab boards: a path for the UMD group to try and change their firmware

Status: agreed by Dave 2026-12-16, with their builds kept off the lab build machine. Nothing here is switched on yet. The first lab test of RISC-Q on
BF1 is waiting on one clock register file (see `slab/IDEAS.md` S12).

## Goal

The RISC-Q authors should be able to run their own experiments on a lab ZCU216 + RF board and
change their firmware, without a lab person in the loop for each step, and without being able to
hurt the setup or other people's experiments.

## What can go wrong on a lab box

These are the hazards that shape the design:

1. **Outputs on the wrong lines.** BF1's DAC ports 4-7 are a DC card feeding fast-flux lines.
   An image that plays on them can heat or kick the sample. Other ports carry live qubit lines.
2. **RF-board control pins.** A foreign bitstream that leaves these pins to Vivado's defaults can
   assert the bias DAC's clear and chip selects, or toggle the attenuator latch. Our BF1 profile
   holds them with pulls.
3. **Clocks.** RISC-Q reprograms the board's clock chip (LMK04828 at 500.25 MHz). QICK must
   re-initialise the clocks when it comes back.
4. **Leaving the box broken** for the next user: wrong image loaded, a server not running, the
   name server touched.

## Proposed path

### 1. They own the source and build it; the lab checks the routed design and writes the bitstream

Dave (12-16) does not want their full builds to occupy the lab's build machine. So the lab does
not compile their firmware; it checks it.

- The authors keep working in their own repository with their normal flow, on their own machines.
- We give them a **BF1 board profile** in their repo's format: a SoC config (`bf1-*.json`, with
  the allowed DAC/ADC map), the RF-board pin constraints (`constraints-bf1-rfb.xdc`,
  `rfb_safe.v`), `board.json` (clock settings, `"mts": null` for PYNQ 2.7), the LMK register file,
  and the two small PYNQ 2.7 / Python 3.8 fixes. Best offered to them as a pull request so it
  stays in step with their code. That is contacting them, so it is Dave's call.
- To get a new image on BF1, they submit the **routed checkpoint** (`.dcp`) of their build, plus
  the config and commit it came from, built with the same Vivado version (2024.1).
- A lab check opens the checkpoint and verifies: timing met (setup and hold); every forbidden DAC's
  data tied to zero in the routed netlist; every RF-board pin at its site with its pull and never
  driven; the config's `dac_map` allowed. Then it **writes the bitstream from that checkpoint
  itself** and publishes the bundle as a labdev firmware image with the check report attached.
  That takes minutes of Vivado, not hours.
- They don't hand us bitstreams: a bitstream can't be checked for these properties, a routed
  checkpoint can, and a bitstream we write from it is exactly what was checked.
- Fallback if their Vivado version differs or a checkpoint can't be opened: build from their
  commit on an idle fleet machine (or a short-lived cloud instance), never on the lab's main build
  machine.

### 2. Measurements as labdev jobs inside reservations

- Their measurement code runs as **labdev jobs from their own git repository** (repo, commit,
  entry point), as the lab's own measurement agents already do. The job says which firmware image
  it needs; the engine switches only when the loaded image differs (the switcher on
  `lab/riscq-switch`, plus `images.KINDS` on the engine side).
- Jobs get a handle to the RISC-Q board object on `ctx`, with limits from the setup description.
  Nothing on the lab network is exposed to the outside: their code runs next to the board.
- Board time goes through **labdev reservations**, so they never collide with lab users, and a
  reservation can end with "restore the QICK image" so the box always idles as QICK.
- For interactive work, a labdev live notebook inside their reservation, using the same handle.

### 3. Access

- People: labdev's own list of people (anyone on it can add a colleague, logged). Sign-in through
  Cloudflare Access, which `dave/maestro-admin` would extend to their addresses.
- Agents: if they work through their own agents, labdev agent tokens owned by them.
- Their results stay in labdev runs, readable by them; the lab's own data stays as private as
  today.

### 4. Which box

BF1 for the first tests, as now. If use grows, a dedicated ZCU216 + RF board looped back or on a
test sample would let them work without reservations against the lab's measurement queue. victor
already runs RISC-Q and may be the natural candidate.

## Ownership

| Part | Owner |
|---|---|
| BF1 board profile, checkpoint checker, bundle publishing, board-side switcher | slab-qick |
| labdev firmware images, reservations ending in a restore, `ctx` handle, setup limits | labdev, qubit-measurement |
| board operation during the first tests | bf1-measurement |
| sign-in for outside addresses | maestro-admin |
| contacting the UMD group, who gets access, which box | Dave |

## Order

1. First lab test on BF1 by us (waiting on the clock file).
2. The checkpoint checker, run first on our own BF1 builds.
3. Engine side: firmware kind `riscq`, `ctx` handle, restore at reservation end.
4. Offer the board profile to the authors; set up their access; first job of theirs in a reserved
   slot with bf1-measurement watching.

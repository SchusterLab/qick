# RISC-Q on lab boards: a path for the UMD group to try and change their firmware

Status: proposal (2026-12-16). Nothing here is switched on yet. The first lab test of RISC-Q on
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

### 1. They own the source; the lab owns the BF1 build

- The authors keep working in their own repository with their normal flow.
- We give them a **BF1 board profile** in their repo's format: a SoC config (`bf1-*.json`, with
  the allowed DAC/ADC map), the RF-board pin constraints (`constraints-bf1-rfb.xdc`,
  `rfb_safe.v`), `board.json` (clock settings, `"mts": null` for PYNQ 2.7), the LMK register file,
  and the two small PYNQ 2.7 / Python 3.8 fixes. Best offered to them as a pull request so it
  stays in step with their code. That is contacting them, so it is Dave's call.
- To get a new image on BF1, they name **a commit and a config**. A lab build host builds it with
  the BF1 profile forced on. The build script refuses a config whose `dac_map` touches a
  forbidden port, checks timing (setup and hold met after routing), checks in the routed design
  that forbidden DACs are tied to zero and that every RF-board pin has its pull, and only then
  publishes the bundle as a labdev firmware image with its checks attached.
- They don't hand us bitstreams. A bitstream can't be checked for these properties after the
  fact; a build from their source with our profile can. Builds take 1.5-3 h, which is fine for
  firmware changes.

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
| BF1 board profile, build service, bundle checks, board-side switcher | slab-qick |
| labdev firmware images, reservations ending in a restore, `ctx` handle, setup limits | labdev, qubit-measurement |
| board operation during the first tests | bf1-measurement |
| sign-in for outside addresses | maestro-admin |
| contacting the UMD group, who gets access, which box | Dave |

## Order

1. First lab test on BF1 by us (waiting on the clock file).
2. The build service with the checks above, run on our own BF1 profile first.
3. Engine side: firmware kind `riscq`, `ctx` handle, restore at reservation end.
4. Offer the board profile to the authors; set up their access; first job of theirs in a reserved
   slot with bf1-measurement watching.

# Readout windows from a player: an experiment

Question: a readout window is "a pulse in reverse", so should it be scheduled by the same player as a pulse? Measured in simulation and in
out-of-context builds; no board, and nothing of it is in any image.

**Answer: it works, down to windows on every even G cycle, and it frees the conductor. It costs a whole player per readout, which more
than triples the readout's LUTs. Not worth it as the default. It would be worth it for an experiment that needs more than
16 windows closer than about 240 G cycles, or windows that depend on a result inside a block. The one
known case of the first is traces, which have a cheaper way (below).**

## What was built

`slab/sim/qick2_ro_player/ro_play.sv` turns a slim player's wave records into `q2_ro` windows: template from the envelope field, tag from
the gain (so it can be a slot), first sample from two bits of the frequency. The start time is the record's own time. The player runs a fixed
number of G cycles ahead (`LEAD`), because the readout wants its windows early. Two ways into the readout:

- **command port**: the port the conductor uses, unchanged `q2_ro`, a 16-deep queue in front;
- **second port**: a register pair straight into the readout's word register, and a small change to `q2_ro` (made by `run.py` in a copy).

## Does it work

Every window was compared with the plan (start, tag, no late, overlap or dropped flag). The sums of zero-gap chains were compared with one long window
of a second readout over the same samples.

| | command port | second port |
|---|---|---|
| isolated windows | right | right |
| 16 windows without a gap, each 1, 2, 3, 4, 8 or 16 R clocks | right | right |
| 40 to 200 windows without a gap, 8 or 16 R clocks each | right, sums equal | right, sums equal |
| the same, 3 or 4 R clocks each | depends on lead and queue (below) | right, sums equal |
| the same, 1 or 2 R clocks each | **windows lost**: the port takes one per 8 to 10 G | right, sums equal |
| lead needed | 54 G isolated, 144 G for 16 one-clock windows | 54 G (52 is late) |

A longer lead is not free: windows wait in the readout's own queue for the length of the lead. With a queue of 16 and a lead of 90 G, 40 of 200 windows
on every even G cycle were lost at the second port; with a lead of 54 G, or a queue of 64, none. For the command port, 4-clock
windows were right with a lead of 144 G and lost with 200 G; with a queue of 64 and 200 G, 3 and 4 clocks were right. Every loss set a flag
(the player's "wave lost", or the readout's "dropped" or "late").

So windows on every even G cycle and zero-gap chains work, but only with the second port. (1 R clock = 2 G cycles = 8 ADC samples. An even
start is a rule of the readout's clock; the two sub-sample bits give the finer start.)

## Conductor time

- Today every window is a command of about 240 G cycles (0.43 us at N = 36; measured on hardware earlier). The readout's queue holds 16, so 16 windows may be closer than
  that, and a longer series may not.
- With a player a block of any number of windows is one start command. If that costs the same 240 G, a block of n windows saves about 240 (n - 1)
  G: 3600 G (6.5 us) for 16 windows, nothing for one. The start command's cost was not measured separately.
- One window per shot, the usual case, gains nothing.

## Cost per readout

Placed and routed, G 553 MHz, R 276.5 MHz, 1024 weights, queue of 16. All timing met.

| | LUT | FF | RAMB36 | DSP | slack in G |
|---|---|---|---|---|---|
| readout alone | 1852 | 3850 | 12.5 | 59 | +0.685 ns |
| with player, command port | 6099 | 12136 | 24 | 71 | +0.084 ns |
| with player, second port | 6092 | 12244 | 24 | 71 | +0.098 ns |
| with stripped player, second port | 5947 | 12062 | 23 | 71 | +0.137 ns |
| the same with small tables | 5814 | 11861 | 19 | 71 | +0.143 ns |

- The player alone is 4245 LUT, 8089 FF, 11.5 RAMB36, 12 DSP; the adapter 100 LUT and 197 FF (command port) or 6 LUT and 172 FF (second port).
- **Stripping hardly helps.** Without the envelope address beyond the template, frequency, phase, frames and variable duration the player is
  4117 LUT, 3 % less. With 64 pulses, 1024 schedule entries and 64 blocks as well it is 3985 LUT and 6.5 RAMB36. In a slim player, synthesis already drops
  what a generator would have used. What is left is the sequencer: blocks, loops, slots, start commands, branches, faults. That is what one would
  want from it.
- The stripped player passed the same simulation. The one with small tables was only built, not simulated.
- Critical path: in the player each time (block table and loop accumulators), as in every image. The readout itself is not the limit.

## What gets worse

- Another player per readout to load, start and check for flags.
- A decision that selects the windows must be made 54 G (98 ns) earlier than one that selects pulses, because of the lead.
- The conductor must know which results to expect without having asked for each window itself.
- A tag is fixed in the pulse table, or one slot per block; the conductor today gives each window any tag.
- With the command port, player and conductor share the way in; the conductor waits while the player's queue has records.

## Recommendation

Keep the conductor's windows. If long series of windows are needed (traces are the known case: 16 bins per shot today), a repeat count
and a pitch in the window command would give them to the readout itself, with a counter and an adder instead of a player. That is a proposal: it was not built or
measured. An averager in the image does the same job for traces already.

If windows that branch on results inside a block become necessary, use the second port and the ordinary slim player; a special
small player is not worth its upkeep.

## Repeat it

    python3 slab/sim/qick2_ro_player/run.py WORKDIR 1 54 16            # second port, lead 54 (0: command port)
    python3 slab/sim/qick2_ro_player/run.py WORKDIR 1 54 16 stripped
    python3 slab/sim/qick2_ro_player/run.py ooc WORKDIR MODE           # 0 to 4: the rows of the table

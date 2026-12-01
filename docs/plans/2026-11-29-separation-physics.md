# Plan: separation is a real problem, not a column you buy

Status: M1-M6 built 2026-11-29 (user approved all six). Differences from the proposal:

- M6 close boilers are a per-run property (45% of runs), not yet a Part B lever, and are handled by the existing excess-ratio search. Reactors in series in the solver are not built.
- The guarantee is a purity cap to a backstop kit (see DESIGN.md), not reactors in series.
- The flash drum is in the parts bin; the decanter is store-only.
- A Part B 'CLOSE BOILERS' lever and the per-contract 'how was it met' report are still open.

Comes before Part B of `2026-11-29-menu-and-escalation.md`, whose levers (purity grades, impurity caps) only mean something once separation can be hard.

## The problem

A column today is a magic sorter:

- `top[species]` is rolled per species, independently. Any species can be sent either way, 95-99.9% clean, whatever the chemistry.
- Two or three columns in series purify anything.
- The store guarantees the exact column a contract needs (NEEDED), and the starting hand includes one built for reaction 1.
- Running a column costs nothing.

So the game is "buy the right column". Without one you lose fast, or you build very complex loops. With one the contract is easy. Plant design (conversion, excess reactant, recycles, purges) barely matters.

## The goal

How hard a separation is should come from the run's chemistry. Some splits are easy, some need a big expensive column, some can't be done by distillation at all and need another trick. Separation should cost money to run, so over-separating and huge recycles have a price. And there should be more than one way past a hard split, so the player designs around it instead of shopping for it.

## Mechanics

### M1. Physical properties per run (the core)

Each run rolls a property for every species, alongside its chemistry:

- **Volatility ladder.** Every species gets a place in a boiling order, lightest to heaviest, waste W included. Each pair of neighbours has a relative volatility α, rolled from:

  | α | Feel | Weight |
  |---|---|---|
  | 3.0 | trivial | 2 |
  | 2.0 | easy | 3 |
  | 1.5 | moderate | 3 |
  | 1.25 | hard | 2 |
  | 1.1 | very hard | 1 |
  | 1.03 | close boilers: "always together" | rare, a later lever (M6) |

- **Phase.** Each species is AQUEOUS or ORGANIC (used by the decanter, M5).
- **Legend.** A new VOLATILITY strip next to the reaction legend shows the ladder as coloured chips. The gap between chips is drawn wider for an easy split and tight for a hard one, with α printed in the gap. Phase is shown as a small water-drop or oil-drop mark.

This is where "A and B boil close together" comes from: it is a property of the run, visible from the start, and it shapes the whole plant.

### M2. Columns obey the ladder

A column no longer has random lights. It has:

- **Stages N.** This is what a column is: dealt, upgradable.
- **Rated flow.** As now.
- **A CUT the player sets on the faceplate:** between which two neighbours of the ladder it splits. Arrow keys or wheel move it. The column draws the two key species on its symbol.

The split per species comes from its distance to the cut on the ln-volatility scale (Fenske-style):

  top share of species i = 1 / (1 + exp(-N_eff * (v_i - cut)))

- Species far from the cut separate almost perfectly.
- The two key species split according to α^N:
  - α 2.0 at 12 stages: about 98.4% clean.
  - α 1.25 at 12 stages: about 79%.
  - α 1.25 at 40 stages: about 99%.
  - α 1.1 at 40 stages: about 87%.

`Separator.top` stays the representation, recomputed when the cut, the reflux or an upgrade changes. So `Network`, the outlets and most of the solver keep working.

Column types become trade-offs between stages, capacity and price, not "which species":

| Type | Stages | Capacity | Notes |
|---|---|---|---|
| Flash drum (parts bin, cheap) | 2 | huge | only for very easy splits |
| Tray column (standard) | 10-16 | normal | |
| Packed column | 18-24 | low | sharper, small |
| Superfractionator (rare, expensive) | 35-60 | low | big footprint |

Upgrades:
- **Re-tray** becomes +stages.
- **Debottleneck** stays as is.

### M3. Reflux

Faceplate slider R from 1 to 4. Higher reflux means a sharper split but less capacity, so pushing a hard split costs throughput:

- N_eff = N * (0.55 + 0.15 * R)
- rated flow divides by (0.5 + 0.5 * R)

### M4. Energy is money

Each column charges a STEAM fee: $ per 1,000 gal processed, times (1 + R). It runs live in the header next to OFF-SPEC and SPILL, and is deducted at payout like the spill fee. Big recycles through columns, four-column trains and maximum reflux all cost money. The decanter and reactors are free to run.

### M5. Decanter (new, cheap unit)

- **What it does:** a settling drum that splits by phase. Aqueous species go to the bottom and organic to the top, about 99% clean. No energy cost, no stages, cheap; it takes 2 inlets.
- **When it works:** only if both phases are present. If everything in the stream is one phase, it passes the stream straight to the outlet for that phase.
- **What it's for:** a second axis of separation. A close-boiling pair in different phases is easy in a decanter, so the plan becomes "decant first, then distil".

### M6. "Always together" (close boilers), a later lever

Some runs roll a pair at α 1.03: distillation can't usefully separate them. The contract generator only allows this when a way exists:

1. **They differ in phase:** decanter.
2. **The impurity is a reactant of the product's reaction:** react it away. Run the co-reactant in excess (the mixing ratio the solver already searches), use reactors in series, or recycle the unreacted pair and purge.
3. **The pair's mixture is good enough for the order:** e.g. the order is a TECH 75% grade.

This becomes a Part B lever ("CLOSE BOILERS", 2 points), so it is rare early and common late.

### M7. Heat-sensitive products (optional, later)

A product loses a few % to W per column pass, so long column trains have a cost besides steam. Not in the first build.

## What changes for the store and the guarantee

- No more "column built for reaction X". Since the player sets the cut, any column can do any split; the difference is stages and capacity. Owning two good columns is flexible.
- The NEEDED guarantee becomes: the solver finds the cheapest addition that makes the contract beatable. That can be more stages (a taller column, or a Re-tray upgrade), a decanter, or a second reactor for the reaction to drive conversion up. So the guarantee is no longer always a column.
- The starting hand gets a tray column whose stages are enough for contract 1 at the order's purity, not a hand-built perfect column.

## Solver and beatability

- **Columns:** the solver tries each column at every cut (at most 8 per column) and at reflux 1 and 4. Steam cost goes into the plan's economics.
- **Decanter:** a separator with fixed fractions; the solver adds it as a candidate in trains.
- **M6:** needs reactors in series and excess designs in the solver. That is the riskiest piece, so it comes last.
- **Checks:** `tools/beatability.py --runs 300` must stay at 100% after every step.
- **New report column:** for each contract, how the solver met it (tray only / tall or reflux / decanter / reaction trick). Tune the α weights until roughly a third of product separations are easy, a third need stages or reflux, and a third need a trick.
- **Economy:** `tools/economy_sim.py` gets the steam fee; re-tune BASE_PAY so failure before contract 6 stays in the 10-30% band.

## Saves

Columns change meaning (a cut instead of rolled lights), so this bumps `SAVE_VERSION`. Older runs show INCOMPATIBLE (OLDER VERSION) on the load screen instead of loading with nonsense columns.

## Order of work

1. **M1:** properties in `sim/chemistry.py` (ladder, α, phase), rolled from the run seed; legend strip. Tests: determinism, ladder covers all species.
2. **M2:**
   - `Separator` gets `stages`, `cut`, `reflux` and `ladder` (a reference to the run's properties); `top` is computed from them.
   - Faceplate CUT control, and key species drawn on the column.
   - Archetypes and pricing by stages.
   - Re-tray becomes +stages.
   - Tests: Fenske numbers, cut moves, far species clean.
3. **Solver:** cut and reflux search; NEEDED by cheapest fix; starting hand sized to contract 1. Beatability 300/300.
4. **M3 + M4:** reflux slider, steam fee in the header and payout, economy_sim and BASE_PAY re-tune.
5. **M5:** decanter unit (sim, drawing, store, parts bin, solver candidate).
6. **Balance pass:** α weights; a report of how contracts were met.
7. **M6:** close boilers as a Part B lever, with solver support for reactors in series and excess designs. Then Part B proper.

## Decisions (recommended defaults; say if you want otherwise)

- **Cut:** the player sets it on the faceplate (recommended). The alternative, fixed per dealt column, keeps the store lottery that this plan is trying to remove.
- **Steam fee:** yes, so separation has a running cost.
- **Old saves:** marked incompatible rather than migrated.
- **Ordering:** before Part B; the purity grades in Part B are tuned on top of this.

# Beatability

Every contract the game deals must be beatable with the equipment the run has, if the player buys
what the store flags as NEEDED. This is checked, not hoped for: the level solver designs a plant,
builds it in the real simulation and runs the whole contract through it.

```
.venv\Scripts\python tools\beatability.py --runs 500          # report over 500 runs x 8 contracts (all CPU cores)
.venv\Scripts\python tools\beatability.py --seed 343          # replay one run, contract by contract
.venv\Scripts\python -m pytest tests\test_beatability.py      # the cornerstone test (16 runs x 6 contracts)
set GOOP_BEAT_RUNS=300 & .venv\Scripts\python -m pytest tests\test_beatability.py   # the full check
```

Run the report after any change to chemistry, contracts, equipment, archetypes, upgrades, the
store or the reactor model.

## What "on rails" means

A run on rails starts with the dealt hand. At every store it buys **only** the offers flagged
NEEDED (with unlimited money: money is the economy sim's job, see BALANCE.md) and receives the
free reactor. Before each contract:

1. `solver.solve` designs a plant from the reactors and columns the run owns.
2. `solver.build` turns it into a real `Network`: one parts-bin pump on the feed, pairs of 5%
   splitters plus a mixer wherever a stream is shared (any ratio down to 0.25%), mixers in front
   of two-source reactors, the chosen columns in series, and rejects mixed into WASTE.
3. `solver.tune` sets every splitter in 5% steps: every order on spec first, then the least feed.
4. `solver.run` pushes the contract's whole feed through `Network.step` (real holdup, real
   per-stream grading at the outlets). The contract is beaten only if every order is delivered.

The solver's plant is deliberately plain: no recycles, no tanks, at most 3 separators
per product, and at most one crystalliser, always last.
It is a lower bound. A player can always do at least this well.

## How the game keeps its side of the deal

- **Store (NEEDED).** While the solver can't reach every order's purity with owned + free
  reactor + fixes so far, the next store slot is a fixing column. It is built against what is
  actually left in that product's stream: reactants, species carried over from upstream, waste.
  It is the cheapest that makes the solver succeed, commons first.
- **Either of two.** A fix can come with a second card that does the same job another way. Each is
  checked on its own, the feed is sized for both plants, and the runs below buy one or the other in
  turn (`(seed + level) % 2`).
- **Traits.** The solver plays by them: a column in its designs cooks heat-sensitive species and can't
  part a product from its boiling partner past 85%. `tests/test_tricky_products.py` checks its quick
  version of every unit against the real one.
- **Robust designs only.** A design's purity is its worst with the mixing ratio one splitter step
  (5%) off either way, and it must clear the spec by 2 points. Nothing depends on a ratio a person
  can't set.
- **Contract 1.** The starting column rejects every feed species and W. A dealt hand that still
  can't make contract 1 gets a free fixing column (no store comes before it).
- **Feed.** When a store is stocked, and after a reroll, `RunState.ensure_feed` runs the
  solver's plant in the real simulation until every order is met (in a background thread, so the
  store opens instantly; once delivery has settled the rest is extrapolated). It then sets the contract's
  feed to that measured need +15%, up to 10x the rolled feed. If even 10x isn't enough, the
  orders shrink (to a minimum of 20 gal); pay doesn't depend on quantity. That includes a
  feed already at 10x that the confirming measurement still finds short (2026-11-30: seed
  160's contract 8 needed about 20,600 gal of X against an 11,700 cap and used to be
  accepted as it was).
- **Specs only a wasteful design reaches** (2026-12-28). Near its limit a purity can need a design whose
  reactors take more feed to fill than the 10x cap allows, however small the orders are. The orders
  then keep their size and every purity drops 4 points, up to three times, until the feed fits.
- **Crystals with room to spare** (2026-12-28). The first 300-run check with crystallisers had four
  runs stuck. Their designs fed a crystalliser barely over 60%, where a hair's change in the feed
  stops the crystals or a few gallons cost thousands. A design now only counts on crystals from a
  stream 5 points richer than that (`purify.RICH_MARGIN`).
- **A second early backstop** (2026-12-28). If the one backstop before contracts 2 and 3 leaves an
  order under 55%, the store may lean on two (`store.POOR_PURITY`). Purities are never capped below 25%.
- **Chemistry.** A two-species feed is shipped near reaction 1's stoichiometric ratio, and both
  species react, so nothing in the feed is inert or in big excess.

## Results

500 runs (seeds 0-499), 8 contracts each:

| contract | beaten | NEEDED bought before it (mean, max) | feed topped up (share, max) |
|---|---|---|---|
| 1 | 99.8% | 0, 0 | 0%, 1.0x |
| 2 | 100% | 0.90, 2 | 14%, 1.8x |
| 3 | 100% | 0.96, 2 | 57%, 4.0x |
| 4 | 100% | 0.99, 3 | 81%, 5.9x |
| 5 | 100% | 0.74, 3 | 91%, 6.0x |
| 6 | 100% | 0.57, 2 | 89%, 6.0x |
| 7 | 100% | 0.48, 3 | 91%, 5.9x |
| 8 | 100% | 0.48, 3 | 91%, 5.8x |

499/500 runs beat every contract. The one failure (seed 343, contract 1, a design 1.2 points
over spec that the 10 s check step pushed just under) led to the 2-point margin; it now passes.

Revalidated on 300 fresh runs (seeds 500-799) with the 2-point margin: 298/300. The two misses
were deep-chain contracts already shrunk to 20-gal orders that still needed about 6.3x the feed
(reactor fill dominates at that size), which led to the 10x ceiling; both now pass with full
100-gal orders at 9-10x.

After feed sizing moved to the background and started extrapolating once delivery settles: 300/300
runs (seeds 0-299) beat all 8 contracts.

After weaker columns, connected reactions, by-products and blended feeds (2026-12-03): 300/300 runs
(seeds 300-599) beat all 8 contracts, with 0.5-1.1 NEEDED buys per store. The first report (seeds
0-299) had one miss, seed 200's contract 3: two near-equal designs drew A and B in different ratios,
and every sizing round preferred the other one. `ensure_feed` now never gives back feed between rounds.

After product traits, crystallisers and membranes (2026-12-28): 300/300 runs (seeds 0-299) beat all 8
contracts, buying one card of a pair or the other in turn.

## What the first run found

Before any of the fixes above, **100 of 100 runs got stuck by contract 4** with the old
capability estimate saying the plant was fine. In order of discovery:

1. A two-species feed shipped far off stoichiometry. For example, 70/30 A:B into A + 2B -> C
   leaves most of the A unreacted and swamps C.
2. The starting column could send W or a feed species out with product 1.
3. The NEEDED estimate ignored species carried over from upstream, excess reactants and waste. It
   offered no fix while plants were stuck.
4. **Reactor kinetics depended on the time step:** big steps converted more, so 16x speed
   converted more than 1x. `Reactor.run` now uses the exact per-step stirred-tank fraction.
5. Two-reactant and side-reaction reactors settle below their listed conversion: the reactions
   act on the vessel content, not the inflow. `Reactor.steady_out` models it exactly.
6. Knife-edge designs: contracts that could only be met at a mixing ratio a 5% splitter can't hit.
7. Deep chain products cost a lot of feed. Conversions compound, and reactors hold product while
   they fill. Some late orders needed 30x the feed.

## Open

- Late products are expensive: about 90% of contracts from #5 on get a feed top-up, many at
  6-10x, and a few orders shrink. That's fine at 16x speed, but it says the
  chain's conversions compound harshly. Options: higher-conversion reactors later in the run,
  smaller reactor volumes for deep reactions, or contracts sized from the solver's yield.
- The check uses a 10 s step for speed; the game uses at most 2 s. They agree within about 0.6%
  of purity; the 2-point margin covers it.

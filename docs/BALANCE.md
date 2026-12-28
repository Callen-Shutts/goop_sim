# Economy balance

How the money is tuned, with the simulator that tuned it. Rerun it whenever prices, pay,
contracts, the store or the archetypes change.

```
.venv\Scripts\python tools\economy_sim.py --runs 1500          # report for the current constants
.venv\Scripts\python tools\economy_sim.py --set BASE_PAY=600   # try an override
.venv\Scripts\python tools\tune_economy.py --runs 150          # grid search (edit GRID / loss in the file)
```

## Goals

From playtesting (2026-11-26): too much equipment, too much money ("you can almost always buy
everything in the shop"), no downside to bad shop choices. Targets:

- **10-30% of runs run out of money** (fail) before contract 6; careful players rarely, careless
  shoppers often. Running dry should feel like a consequence, not bad luck.
- You can **rarely afford the whole store**.
- Cash **doesn't snowball**; fewer units cluttering the plant.

## What changed in the rules (so money can matter)

- **Free grant = the new reaction's reactor only.** The free purifying column is gone.
- **Starting hand = just enough for contract 1** (reactor, purifying column, 2 pumps, tank,
  splitter); no random extras.
- **NEEDED guarantee.** If the plant you'll have (owned units + the free reactor) can't reach an
  order's purity, the store's first slot (and the next, if one column isn't enough) is a column
  that fixes it, flagged **NEEDED** in red, with a warning on the next-contract panel. It's the
  cheapest column that works (commons first), so the must-buy is fair; affording it is the run's
  main money pressure. Rerolls keep the guarantee.
- **Parts bin** during play: splitter $60, mixer $40, pump (20-200 GPM) $150, tank (2,000 gal)
  $120, plus SELL mode (inventory units for 50%). Basic plumbing never blocks you; selling junk
  can rescue a tight spot.
- **Prices rise 35% per contract** after the first store; rarer units cost more
  (x1.0 / 1.4 / 1.8); upgrades cost 1.8x their old table.
- **Pay:** base $675 + $25 per contract (x1.35 per extra order), purity bonus x0.5 (a perfect run
  earns +50%, was +150%). Start with $325.

## The simulator (`tools/economy_sim.py`)

Each simulated run is a real `RunState`: real chemistry, contracts, store stock and NEEDED
guarantee, prices, rerolls, sell-back, parts bin and payouts. Only the plant is abstract:

- **Can the plant meet a contract?** `content/capability.py` estimates the best purity the owned
  units can reach for each order: the best reactor for its reaction sets the leftover reactants;
  a column counts if it sends the product one way and all reactants the other; two columns in
  series multiply their leaks; each order needs its own columns. If any order is out of reach at
  the start of a contract, the run fails ("can't meet spec": the fix wasn't bought, nearly always
  because it couldn't be afforded).
- **Delivered purity** = that estimate (now the level solver's design purity) minus a skill-based shortfall (good players up to 4 pts,
  average up to 8). **Off-spec** 2-15% / 5-30% of the gallons, **spills** 0-5% / 0-12%.
- **Parts** are needed as the plant grows: a mixer for a two-reactant reaction and usually a
  pump for each new reaction, a splitter for a new product outlet, the odd tweak later. Spares in
  the inventory are used first; if cash is short the player sells spares; if still short, the run
  fails ("can't afford parts").
- **Players:**
  - *smart* (good skill): buys NEEDED first (sells spares, rerolls if it helps), keeps $200 for
    parts, then buys only extras whose purity-bonus gain beats ~40% of their price while keeping
    a reserve.
  - *impulsive* (average): notices NEEDED 75% of the time and buys it first; then buys each offer
    with 60% chance, rerolls for fun 30% of the time.
  - *frugal* (average): buys only NEEDED.
  - The headline rate weights them 40 / 30 / 30 (an assumption about players, not measured).

Limits: it doesn't simulate tuning, recycles or flow rates; real play lands below the estimate,
and players learn. Treat the numbers as relative (this config vs that), not exact.

## Results

Final constants, 1,500 runs per player type, 8 contracts each:

| | fail before contract 6 | fail within 8 | avg contracts done |
|---|---|---|---|
| **weighted mix** | **20.7%** | | |
| smart | 6.6% | 7.5% | 7.66 |
| impulsive | 52.5% | 66.7% | 5.23 |
| frugal | 7.9% | 9.2% | 7.61 |

Nearly all failures are "couldn't meet spec" (the NEEDED fix was unaffordable after earlier
spending); parts almost never end a run now that spares can be sold.

Per store visit (all players):

| before contract | cash after shopping (median) | units owned (mean) | could buy all 3 | NEEDED offer present | NEEDED > cash | NEEDED price (mean) |
|---|---|---|---|---|---|---|
| 2 | $696 | 7.9 | 29% | 82% | 0.6% | $502 |
| 3 | $828 | 11.2 | 23% | 83% | 4.0% | $729 |
| 4 | $989 | 14.2 | 23% | 81% | 9.1% | $1,089 |
| 5 | $1,551 | 15.9 | 23% | 62% | 5.1% | $1,264 |
| 6 | $2,216 | 16.7 | 29% | 56% | 4.0% | $1,607 |
| 7 | $2,841 | 17.5 | 36% | 58% | 3.5% | $1,846 |
| 8 | $3,410 | 18.2 | 37% | 58% | 4.7% | $2,155 |

Mean payout: #1 $881, #2 $999, #3 $1,212, #4 $1,425, #5 $1,562, #6 $1,659, #7 $1,725, #8 $1,732.

**Before** (same new store rules, old pay and prices: base $600 + $300/level, bonus x1.5, flat
prices): ~2-8% failures (only impulsive buyers), could buy the whole store 73% of visits at
contract 2 and 100% from contract 4, median cash $780 at contract 2 rising to $25,600 by 8.

## After the level solver (2026-11-26)

The NEEDED guarantee and the simulator's "can the plant meet it?" now use the level solver
(`content/solver.py`, see docs/BEATABILITY.md) instead of the capability estimate, so NEEDED
offers appear whenever a plant really can't make spec (82-89% of visits before contracts 2-4,
was 81-83%). Same constants, 400 runs per player type:

| | fail before contract 6 | fail within 8 |
|---|---|---|
| **weighted mix** | **23.0%** | |
| smart | 7.5% | 8.2% |
| impulsive | 58.0% | 68.5% |
| frugal | 8.8% | 10.0% |

Still inside the 10-30% target; the whole store is affordable on 16-35% of visits, and median
cash by contract 8 is $3.2k. No retune needed. (Feed top-ups don't affect money, so the
simulator skips them; each simulated run now plays the real solver, so the sim runs in parallel.)

## After separation physics (2026-11-29)

Columns now distil by a per-run volatility ladder (stages, a cut you set, reflux), decanters split
by phase, and columns burn steam (`STEAM_FEE` $0.004/gal at reflux 2). The economy sim adds a
rough steam estimate from the solver's design, and its player no longer sells columns or
decanters to raise cash. Same economy constants, 300 runs per player type:

| | fail before #6 | fail before #9 | avg contracts done |
|---|---|---|---|
| **weighted mix** | **20.0%** | | |
| smart | 8.7% | 12.0% | 7.55 |
| impulsive | 43.7% | 52.0% | 5.52 |
| frugal | 11.3% | 15.3% | 7.40 |

The first version (three rare backstops at every store) had careful players failing 17.6%:
hard runs could need three NEEDED buys before contract 2 (one a $1,200 superfractionator). The
store's backstops now scale with the contract (`store.kit_size`: one uncommon before contract 2,
two before contract 3, three rare after), so early hard splits lower a purity instead. NEEDED
offers are cheaper on average than before (#2 $277, #3 $544, #4 $937) but there can be several
per visit; careful play is harder than before (was 1-7% failing) and rarely fatal.

## After feedstocks (2026-11-30)

Each raw material now has its own inlet. Feeds can arrive contaminated, a late raw material
can join, and some contracts offer an intermediate to buy. A two-raw run's starting hand gains a
pump and a mixer, and a late raw material's grant gains a pump. Same economy constants, 300
runs per player type:

| | fail before #6 | fail before #9 | avg contracts done |
|---|---|---|---|
| **weighted mix** | **16.3%** | | |
| smart | 6.3% | 9.0% | 7.64 |
| impulsive | 36.3% | 46.7% | 5.94 |
| frugal | 9.7% | 13.3% | 7.48 |

Slightly easier than before: the extra free pump and mixer save parts-bin money. Still inside
the 10-30% target. NEEDED offers appear on 49-63% of visits before contracts 2-4, at mean
prices #2 $271, #3 $552 and #4 $871. Purity caps stay rare: under 1% of orders on rails
(200-run probe), so contaminated feeds are nearly always cleaned up by the product's columns.

The simulated players never buy the BUY inlet's intermediate. In real play that offer (about 40% of
contracts from #4, never a reactant of the contract's own reaction) is a money sink worth 30-60%
of a contract's base pay, which may tighten late-game cash, the open
item below.

## After the six-card store and the bonus contract (2026-11-30)

The store now deals three equipment cards over three upgrade cards (was one slot each for the
contract, an upgrade and a wildcard), with regular cards marked up by rarity (commons x1.10-1.45,
uncommons x0.95-1.25, rares x0.75-1.05; NEEDED fixes never). Each store also offers a bonus
contract: the last contract harder, paying 80% of its base pay, a forfeit of half that if
failed. The simulator plays it with guessed odds (`BONUS_PLAY`: smart takes it 80% of the time
and wins 75%, impulsive 70% / 45%, frugal 30% / 55%; the careful ones only with twice the
forfeit in hand). Same economy constants, 300 runs per player type:

| | fail before #6 | fail before #9 | avg contracts done |
|---|---|---|---|
| **weighted mix** | **19.7%** | | |
| smart | 4.0% | 6.3% | 7.79 |
| impulsive | 49.7% | 58.7% | 5.18 |
| frugal | 10.7% | 14.0% | 7.45 |

Inside the 10-30% target, and the spread is wider: six tempting cards hurt careless shoppers
(impulsive 36% -> 50%), and the bonus money helps careful ones (smart 6% -> 4%). The whole store
is affordable on 0-20% of visits (was 16-35% for three cards).

Bonus contracts net +$613 per one played for smart players, +$201 impulsive, +$335 frugal, so
median cash after shopping roughly doubles late: $854 / $2,033 / $4,304 / $6,858 before
contracts 2 / 4 / 6 / 8 (was about $3.4k by contract 8). That works against "cash doesn't
snowball". Levers if playtesting agrees: `BONUS_PAY` (0.8), `BONUS_FORFEIT` (0.5), a stricter
bonus (`BONUS_PURITY`, `BONUS_HEADROOM`), or bonuses only every other store. The win rates are
guesses; real ones should come from playtests.

## After weaker columns and connected chemistry (2026-12-03)

Column stages halved, superfractionators rare-only and never NEEDED, fewer must-buys per
store, reactions that join streams and release by-products, dirtier feeds. Same economy
constants, 200 runs per player type:

| | fail before #6 | fail before #9 | avg contracts done |
|---|---|---|---|
| **weighted mix** | **18.1%** | | |
| smart | 2.0% | 2.0% | 7.89 |
| impulsive | 54.0% | 62.0% | 5.07 |
| frugal | 3.5% | 4.0% | 7.84 |

Inside the 10-30% target, but only because of careless shoppers: smaller must-buy stacks made
careful play *safer* with money (smart 6.3% -> 2.0% before #9, frugal 14.0% -> 4.0%). Median cash
after shopping is $6.2k before contract 8. The simulator doesn't model how much harder the plant
is to design. If playtests say money is too loose, lower `BASE_PAY` or `BONUS_PAY` first.

## After tricky products, crystallisers and membranes (2026-12-28)

Product traits that columns can't beat, two new separators, and a choice of two NEEDED cards. Same
economy constants. The player buys the first card of a pair (usually the cheaper). A small sample, 24
runs per player type, because the solver has more designs to try and the simulator is slower:

| | fail before #6 | fail before #9 | avg contracts done |
|---|---|---|---|
| **weighted mix** | **22.5%** | | |
| smart | 0.0% | 0.0% | 8.00 |
| impulsive | 70.8% | 79.2% | 4.17 |
| frugal | 4.2% | 8.3% | 7.83 |

Inside the 10-30% target. Median cash after shopping is $5.0k before contract 8.

## How we got here

1. Baseline with the new rules exposed a bug: the NEEDED guarantee only fixed the strictest
   order, so multi-order contracts stayed impossible (55% "failures" with plenty of money). The
   store now hands out fixes slot by slot until the whole contract is meetable.
2. Fix prices spiked ($1,200-4,200) because the fix rolled a random rarity. It's now the cheapest
   column that works.
3. A grid search over pay, bonus, price growth and start money found no setting that was tight
   early *and* not loose late: money piled up after the reaction chain ends. Raising the price of
   nice-to-haves (rarity premiums, upgrades) separated "buying junk hurts" from "the store is too
   cheap" without making the NEEDED fix (a common) unaffordable.
4. Allowing sell-back mid-contract (the parts bin's SELL mode) turned "can't afford a $40 mixer"
   failures into real overspending failures.
5. Candidates were compared at 400 runs per player type and the pick validated on 1,000+ fresh
   seeds.

## Open

- Late game: careful players still bank ~$3.4k by contract 8 (can buy everything ~37% of
  visits). If runs get an end (e.g. contract 8 = run complete), that's fine; if they stay
  endless, consider stronger price growth past the chain or a late-game money sink.
- The 40/30/30 player mix is a guess; playtest data should replace it.

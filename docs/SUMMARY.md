# goop_sim: work summary (November 2026)

A detailed account of the level solver, the store and its economy, and all the work done in the
sessions of 2026-11-26 to 2026-11-29. Day-by-day logs are in `docs/sessions/`. The design
reference is `docs/DESIGN.md` and the code map is `docs/ARCHITECTURE.md`. Measured results are in
`docs/BEATABILITY.md` and `docs/BALANCE.md`.

## Contents

1. [The game in one paragraph](#1-the-game-in-one-paragraph)
2. [The simulation underneath](#2-the-simulation-underneath)
3. [Chemistry and contracts](#3-chemistry-and-contracts)
4. [The store](#4-the-store)
5. [The economy](#5-the-economy)
6. [The level solver](#6-the-level-solver)
7. [Beatability: proving every level can be won](#7-beatability-proving-every-level-can-be-won)
8. [Plant management and display](#8-plant-management-and-display)
9. [Tools and tests](#9-tools-and-tests)
10. [Everything done, in order](#10-everything-done-in-order)
11. [Open questions](#11-open-questions)

---

## 1. The game in one paragraph

You run a chemical plant in a dark DCS/HMI control-room style. Each run rolls its own chemistry:
a feed (A, or A+B) and a chain of four reactions, each making a new product from what the plant
already has. Each contract asks for one to three products at set purities. You place and pipe
pumps, tanks, reactors, columns, splitters and mixers, tune them live, and get paid on the purity
you deliver. Between contracts a store sells equipment and upgrades. If your plant can't meet the
next contract and you can't afford the fix, the run is over.

---

## 2. The simulation underneath

`sim/` is pure Python with no pygame, and it is unit-tested.

**Flow model (`sim/network.py`).**
- Each step, pumps fed by a Feed or a Tank draw their setpoint.
- Every inline unit (pump, reactor, column, splitter, mixer) is then processed once, upstream
  first, on everything that reached it from all pumps that step. Streams from different pumps
  really mix before they react.
- Pipes that close a loop deliver into the next step, so recycle loops work with or without a
  tank.
- Liquid with nowhere to go spills. Each spill is tracked per open port or unit, with a reason:
  "OUTLET NOT PIPED", "TANK FULL", "PUMP STOPPED" or "LOOP HAS NO EXIT".

**Holdup.**
- Pipes are plug flow, holding about 0.18 gal per pixel of run. Liquid visibly fronts through
  the plant, and start-up takes a few seconds.
- Reactors are stirred tanks (CSTRs) with a volume (200-350 gal). They fill before anything
  overflows.

**Reactor kinetics (fixed this round).** A reactor lists a conversion X at its flow.
- *The bug:* it used a fixed rate constant, so a bigger time step converted more. Running the
  game at 16x gave different conversions than 1x: 0.753 instead of 0.719 at a 10 s step.
- *The fix:* `Reactor.run` now uses the exact per-step stirred-tank fraction. The content keeps
  `r = (1 - X)(V + u) / (u + (1 - X)V)` of its reactant each step, where `u` is the gallons in per
  step. Steady conversion now equals X at any step size.
- `Reactor.steady_out(inflow)` solves the stirred-tank balance on the vessel content in closed
  form. Two-reactant reactions and side reactions act on the content (the outlet composition),
  not on the inflow, so the real conversion can be below the listed one. It matches a long
  dynamic run to within 0.3%.

**Columns** send a fixed share of each species to the top outlet, and smear toward 50/50 above
their rated flow. **Outlets** grade every arriving stream: on spec counts toward the order,
off spec is rejected and charged.

---

## 3. Chemistry and contracts

**Chemistry (`sim/chemistry.py`).**
- **Letters are fixed so they never confuse.** The feed is A, or A+B (40% of runs). Products
  take the next letters in unlock order. Waste is always W.
- **What's random is the stoichiometry.** Coefficients are 1-3. The chain is rolled once per run
  and unlocks one reaction per contract. Each later reaction uses at least one product the plant
  already makes, and no two reactions share a reactant set.
- **Fixed this round:**
  - With an A+B feed, reaction 1 now always uses both species. Before, `2A -> C` could roll with
    an A+B feed, and inert B rode into product C: an unbeatable run, reported in playtesting.
  - The A:B ratio is now near reaction 1's stoichiometry, with one feed 0-30% in excess. A 70/30
    mix into `A + 2B -> C` left most of the A unreacted.

**Contracts (`run/contract.py`).**
- **Orders:** the main order is the contract's new product at 75%. Extra orders ask for earlier
  products at 60-90%, each delivered to its own PRODUCT outlet. There is 1 order at contract 1,
  1-2 at #2, 2 at #3, and 2-3 from #4.
- **Past the end of the chain** (contract 5 on): bigger volumes, higher purity (up to 95%), and
  a feed dirtied with 5-15% W.
- **Pay:** base $675 + $25 per level, x1.35 per extra order. The purity bonus is base x 0.5 x
  how far each order is from spec toward 100%, weighted by order size. Off-spec costs
  $0.08/gal and spills $0.15/gal. Pay never drops below 20% of base. Quantity beyond the order
  earns nothing.
- **Feed** starts at 15,000 gal + 1,000 per contract. It is topped up (see 6.6) when the solver
  shows more is needed. Running dry allows 2 restarts per contract.

---

## 4. The store

Between contracts. Code: `content/store.py`, `content/archetypes.py`, `content/upgrades.py`,
`content/parts.py`, screen `scenes/store.py`.

### 4.1 Three slots, each with a job

| Slot | What it holds |
|---|---|
| **For next contract** | If your plant can't meet the next contract: a column that fixes it, flagged **NEEDED** in red. Otherwise a column, reactor, pump or upgrade suited to the contract. |
| **Plant upgrade** | An upgrade for a unit you already own. |
| **Wildcard** | Anything, at least uncommon. |

- One offer per visit is **on sale (-30%)**.
- You can **lock** one offer, so a reroll keeps it.
- A **reroll** costs $50, plus $25 for each further reroll in the same store.
- Inventory units **sell back** for 50%.
- The next-contract panel shows what's coming and the free reactor. It warns
  "YOUR PLANT CAN'T MEET THIS YET: BUY THE NEEDED OFFER ($X)", and adds "YOU'RE SHORT" if you
  can't afford it.

### 4.2 Archetypes and rarity

Every store unit is an **archetype**: a kind of unit with one plain-English trait. Rarity sets
how good its stats are within that archetype, not what it is. A rare Booster is a bigger
booster.

| Kind | Archetypes (common / uncommon / rare stats) |
|---|---|
| Pump | **Metering** (fine control at low flow), **Booster** (big, can't go slow), **Variable-speed** (wide range; uncommon+) |
| Tank | **Surge drum** (small, cheap; for recycles), **Storage** (8,000-20,000 gal) |
| Reactor | **Catalyst bed** (high conversion 80-92%, low throughput), **High-throughput** (big flows, 48-63%), **Selective** (never makes waste) |
| Column | **Sharp-cut** (clean split, low capacity), **High-capacity** (fast, sloppy), **Polisher** (tiny and nearly perfect; uncommon+) |
| Splitter / mixer | **Precision splitter** (1% steps; uncommon+), **Manifold** (3 inlets, 4 if rare; uncommon+) |

Rarity odds rise with level. Rare goes 4% → 25%; common goes 72% → 35%, never lower.

### 4.3 Upgrades

Upgrades improve a unit you already own, whether on the plant or in the inventory. Each has a
rarity strength and a before → after preview. Upgraded units carry a gold **+N** badge and
outline.

| Upgrade | Effect (common / uncommon / rare) |
|---|---|
| Catalyst refresh | reactor conversion +6 / +10 / +15 pts (max 97%) |
| Side-reaction suppressor | removes a reactor's side reaction (uncommon+) |
| Re-tray | column leaks x0.6 / x0.45 / x0.3 |
| Bigger impeller | pump top speed x1.25 / x1.4 / x1.6 |
| Debottleneck | reactor or column rated flow x1.3 / x1.5 / x1.8 |
| Tank extension | tank capacity x1.5 / x2 / x2.5 |

### 4.4 Prices

- **Stats set the price:**
  - column = 100 + 600 x sharpness⁴ + 0.7 x rated flow
  - reactor = 150 + 600 x conversion + 1.1 x rated flow, minus 130 with a side reaction
  - and similar formulas for the other kinds.
- **Multipliers:**
  - rarity: x1.0 / 1.4 / 1.8
  - upgrades: x1.8 on their table price
  - every store price: +35% per contract after the first store.

### 4.5 Parts bin

The parts bin is open during play, so basic plumbing never blocks you:
- splitter $60
- mixer $40
- pump (20-200 GPM) $150
- tank (2,000 gal) $120

SELL mode sells inventory units at 50%.

### 4.6 What you're given

| When | What |
|---|---|
| Start of run | A lean hand: one reactor for reaction 1, a column that separates product 1 from everything in the feed (feed species and W), two pumps, a tank and a splitter. If that still can't make contract 1, a free fixing column is added. |
| Each new reaction | Its reactor, free. Nothing else: columns come from the store. |

### 4.7 The NEEDED guarantee

Before each store, the level solver (section 6) checks whether the plant can reach every order's
purity. The plant counts as owned units + the free reactor + fixes offered so far.
- **While it can't,** the next slot gets a fixing column.
- **The fix targets the real stream.** The column separates the product from what the solver's
  best design actually leaves in that product's stream: leftover reactants, species carried over
  from upstream, and waste. The old estimate only looked at the reaction's own reactants.
- **The fix is the cheapest that works.** It's the cheapest of several candidates that makes the
  solver succeed, commons tried first, so the must-buy price is fair rather than luck.
- **Locked units count.** A reroll keeps the guarantee, and a locked unit counts as something
  you'll have.

On rails, contracts 2-8 needed an average of 0.5-1.0 NEEDED offers per store visit, at most 3.

---

## 5. The economy

### 5.1 Goals (from playtesting)

The original problems were too much equipment, too much money ("you can almost always buy
everything in the shop") and no downside to bad shop choices. The targets became:
- **10-30% of runs run out of money before contract 6.** Careful players should rarely fail and
  careless shoppers often.
- You should rarely be able to afford the whole store, and cash shouldn't snowball.

### 5.2 The simulator (`tools/economy_sim.py`)

Each simulated run is a real `RunState` with real chemistry, contracts, store stock, the NEEDED
guarantee, prices, rerolls, sell-back, parts bin and payouts. Only the plant is abstract:
- **Can the plant meet a contract?** The level solver answers. It was the capability estimate
  until this round.
- **Delivered purity** is the solver design's purity minus a skill-based shortfall.
- **Off-spec and spills** are random by skill.
- **Parts** are bought as the plant grows.

Three player policies, weighted 40/30/30 (an assumption, not measured):
- **Smart:** buys NEEDED first and keeps $200 for parts. It buys extras only when the purity
  bonus they add beats about 40% of their price.
- **Impulsive:** notices NEEDED 75% of the time, buys each offer with a 60% chance, and rerolls
  for fun.
- **Frugal:** buys only NEEDED.

It runs in parallel on all cores. Feed top-ups don't affect money, so the simulator skips them
through its own `SimRun` subclass. `tools/tune_economy.py` grid-searches constants against a
loss function.

### 5.3 What changed to make money matter

- The free grant is the new reactor only; the free purifying column is gone.
- The starting hand is lean: just enough for contract 1.
- The NEEDED guarantee is the main money pressure: can you afford the fix?
- Prices grow 35% per contract, rarity costs more, and upgrades cost x1.8.
- Pay is base $675 + $25/level with a purity bonus of x0.5 (it was +$300/level and x1.5). You
  start with $325.
- The parts bin and sell-back mean a $40 mixer never ends a run; overspending does.

### 5.4 Results

Tuned on 4,500 runs, then rechecked after the solver took over the NEEDED guarantee (400 runs per
player type, 8 contracts):

| | fail before contract 6 (tuned) | after the solver |
|---|---|---|
| **weighted mix** | **20.7%** | **23.0%** |
| smart | 6.6% | 7.5% |
| impulsive | 52.5% | 58.0% |
| frugal | 7.9% | 8.8% |

Almost every failure is "couldn't afford the NEEDED fix after earlier spending". After the
solver change:
- The whole store is affordable on 16-35% of visits; before tuning it was 73-100%.
- Median cash after shopping runs from $680 at contract 2 to about $3.2k at contract 8; before
  tuning it reached $25.6k.
- The mean NEEDED price grows from about $480 (contract 2) to $2,050 (contract 8).

Both results are inside the 10-30% target, so no retune was needed after the solver change.

---

## 6. The level solver

`content/solver.py`. It answers: **can this equipment beat this contract?** It does so twice:
first a fast design search, then a real build-and-run in the simulation.

### 6.1 What it may use

Only the **reactors and columns the run owns** are scarce. Pumps, splitters, mixers and tanks are
assumed from the parts bin.

### 6.2 The canonical plant

It's a lower bound on what a player can do: no recycles, no tanks, and at most **3 columns in
series** per product.
- Every reaction the contract needs, including upstream ones, gets one owned reactor.
- The reactor is fed by its sources: the raw feed and/or the purified streams of earlier
  reactions, mixed at a ratio the search picks.
- Its outlet goes through a train of owned columns, keeping the product's side of each. The other
  sides go to WASTE.
- The purified stream is split between its PRODUCT outlet (if ordered) and the reactors that
  consume it.

### 6.3 The design search (`solve`)

- **Depth-first over the needed reactions, upstream first.** Each reaction's designs are worked
  out for the upstream designs already chosen. Every consumer of a product therefore uses the
  same stream, and no column is used twice.
- **Per reaction it tries:**
  - the best 2 reactors by conversion, preferring less side reaction;
  - mixing ratios from 5% to 95% in 5% steps (two-source reactions only);
  - every subset of up to 3 of the 5 most useful free columns, where "useful" means it keeps
    the product and rejects something actually present.
- **Reactors are modelled with `steady_out`,** cached. A column subset reduces to per-species
  keep factors, so each evaluation is a dot product.
- **Pruning:**
  - **Ordered products:** only designs that meet spec go on, the cheapest and the purest.
  - **Intermediates:** the Pareto front of purity vs feed per gallon of product.
  - **Always:** the purest design for each column count. A frugal upstream design that leaves
    columns free downstream is always explored.
- **Best plan:** fewest unmet orders, then closest to spec, then least feed.
- **`first_unmet`** stops at the first design that reaches every purity. This is the store's
  question.

**Robust designs only.** A design counts only if its purity holds with the mixing ratio one
splitter step (5%) off either way, and it must clear spec by **2 points**. Otherwise designs could
depend on a ratio a person can't set with a 5% splitter: purity fell from 0.79 to 0.69 a step
either side of the exact ratio. When no robust design exists, the store offers a cleanup column
instead.

**Speed.** A full solve takes about 30 ms, and a yes/no check about 6 ms.

### 6.4 Building it (`build`)

The plan becomes a real `Network` of fresh copies of the units:
- one parts-bin pump on the feed;
- mixers in front of two-source reactors;
- columns in series;
- rejects mixed into WASTE.

Every shared stream is split with a **pair of 5% splitters and a mixer** (`fine_split`): splitter
a sends a share to splitter b, which sends b of that on. The fine branch gets a·b, so ratios down
to 0.25% are reachable with parts a player can buy. This was needed for a branch that had to
carry about 2% of the feed.

### 6.5 Tuning and verifying (`tune`, `verify`)

**`tune`** sets every splitter in 5% steps: first every order on spec, then the least feed. The
first pass scans every setting; later passes scan only nearby ones. Its score comes from
`_assess`:
- one instant Network step with every reactor at `steady_out` gives each outlet's steady
  composition and rate;
- plus each outlet's fill-and-settle delay from the reactors upstream of it (twice their
  residence time).

**`verify`** solves, builds, tunes, then runs the whole contract through `Network.step`, with
real holdup and real per-stream grading. The contract counts as beaten only if every order is
delivered.

### 6.6 Feed sizing (`measure_feed`, `RunState.ensure_feed`)

Late products are very expensive in feed:
- conversions compound down the chain;
- reactors hold product while they fill;
- some products cost about 1,000 gal of feed per gallon.

The contract-size formula assumes perfect conversion, so the contract's feed is **measured**
instead:
1. Build and tune the solver's plant.
2. Run it in the real Network (20 s steps, which is accurate now that kinetics are exact per
   step) until every order is met, counting the feed drawn.
3. Once every order's delivery rate has settled, extrapolate the rest instead of simulating
   it. A rate still rising is accepted, since it overestimates the feed needed; a falling one
   is not.
4. Set the feed to that need **+15%**, up to **10x** the rolled feed. If even that isn't enough,
   orders shrink (minimum 20 gal). Pay doesn't depend on quantity.

It runs in a **background thread** (`schedule_feed` / `settle_feed`) while you shop, on a copy
of the contract:
- The store applies the result when ready and shows "SIZING FEED..." meanwhile, then the feed
  total if extra was supplied.
- A reroll supersedes the old job.
- Starting the contract waits for it.

Opening the store went from a 0.8 s median (6 s worst) freeze to about 0.05 s.

---

## 7. Beatability: proving every level can be won

`tools/beatability.py` plays runs **on rails**: the dealt hand, plus only the store's NEEDED
offers and the free reactor, with unlimited money (money is the economy's job). Before every
contract, `solver.verify` must beat it in the real simulation. Failures are listed with their
seed; `--seed N` replays one run contract by contract.

**The first run was a shock.** **All 100 runs got stuck by contract 4**, while the old
capability estimate said every plant was fine. Fixed in order of discovery:

1. Feed mixes far off stoichiometry. **Fixed:** near-stoichiometric feed.
2. The starting column could send W or a feed species out with product 1. **Fixed:** it rejects
   them, and a free fix is dealt if needed.
3. The NEEDED estimate ignored carried-over species, excess reactants and waste. **Fixed:** the
   store asks the solver, and fixes target the real stream. `content/capability.py` was removed.
4. **Reactor kinetics depended on the time step**, so 16x converted more than 1x. **Fixed:**
   exact per-step kinetics.
5. Two-reactant and side-reaction reactors settle below their listed conversion. **Fixed:**
   `steady_out`.
6. Knife-edge designs a 5% splitter can't tune. **Fixed:** robust designs and a 2-point margin.
7. Deep products needing up to about 30x the feed. **Fixed:** measured feed top-ups, order
   shrinking, a 10x ceiling.
8. Solver search bugs along the way:
   - consumers of one product disagreed on its design;
   - ordered intermediates were pruned;
   - upstream designs grabbed every column;
   - start-up zeros were mistaken for "settled".

**Results.**

| Run | Beat all 8 contracts |
|---|---|
| First run (old estimate) | 0/100 |
| Seeds 0-499 | 499/500 |
| Fresh seeds 500-799 | 298/300 |
| Seeds 0-299, final | **300/300** |

Each miss led to a fix: the 2-point margin, then the 10x ceiling. `tests/test_beatability.py`
(16 runs x 6 contracts; `GOOP_BEAT_RUNS=300` for the full check) is now the test suite's
cornerstone.

---

## 8. Plant management and display

- **Auto-tidy (T):** lays the plant out left to right in flow order, with outlets last.
  - Recycles route under everything; long pipes get lanes.
  - Readouts and tags don't collide.
  - Over 40 random tangles are tested.
- **Camera:** wheel or +/- to zoom (0.4x-2x), drag or WASD to pan, H to fit the plant.
- **Spill alarms:** a red marker and reason on the unit or port that spills.
- **Native resolution:** the game used to draw 1280x720 and stretch it. That looked soft on your
  1920x1080 screen.
  - It now renders at the display's resolution, and each screen lays itself out for the window.
    The canvas takes everything left of the side panel, and the store centres its cards.
  - **UI scale:** automatic aims at a layout about 864 px tall: 1.25x on 1080p, 1.75x on 1440p,
    2.5x on 4K. Ctrl+Plus, Ctrl+Minus and Ctrl+0 adjust it. The layout never goes below
    1280x720.
  - **Window:** F11 toggles a resizable window.
  - SDL's built-in scaling wasn't usable: resizing a scaled window crashed SDL on Windows.

---

## 9. Tools and tests

| Tool | Purpose |
|---|---|
| `tools/beatability.py --runs 300` | Every dealt contract must stay beatable. Run after changing chemistry, contracts, equipment, the store or the reactor model. |
| `tools/economy_sim.py --runs 1500` | Failure rates, cash, clutter and store affordability per contract; `--set NAME=value` overrides. |
| `tools/tune_economy.py` | Grid search over economy constants. |

**123 tests**, about 1-1.5 minutes:
- network and holdup
- layout and geometry
- store: archetypes, upgrades, slots, lock/reroll/sell, the NEEDED guarantee
- solver pieces: `steady_out` vs dynamics, robust designs, built plant matching plan, 5%
  splitter pairs, measured feed being enough, extrapolation, cancel
- background feed sizing
- display: layout sizes, both screens at five sizes, mouse mapping under scale, scale keys
- economy simulator smoke test
- the beatability cornerstone

---

## 10. Everything done, in order

1. **Auto-tidy** to stop spaghetti layouts.
2. **Low conversion to T:** pushes from different pumps never mixed. The flow model was rebuilt
   around a per-unit inbox.
3. **Visible flow:** plug-flow pipes, reactors with volume, start-up over 2-4 s.
4. **Spill UI** on the spilling unit or port.
5. **Chemistry:** fixed letters, random stoichiometry built up per run, and multi-product
   contracts at varying purities.
6. **Camera** zoom and pan, and a **left-to-right tidy**.
7. **Tankless recycle loops** fixed.
8. **Store rework:** three slots, archetypes with traits, rarity, upgrades, lock, sale, reroll,
   sell-back.
9. **Upgrade marking, a lean hand, reactor-only grants, the parts bin, the NEEDED guarantee and
   the economy simulator.** 4,500 runs tuned to a 20.7% failure rate.
10. **Inert-feed bug** (A+B feed with `2A -> C`) fixed.
11. **Level solver and beatability proof.** 300/300 runs, and the reactor time-step bug fixed.
12. **Store-opening pause** removed: background feed sizing and extrapolation.
13. **Native resolution** with layouts that follow the window and a UI scale. The default was
    later raised to 1.25x on 1080p because native text was too small.

---

## 11. Open questions

- **Deep-chain feed is harsh.** About 90% of contracts from #5 on get a feed top-up, many at
  6-10x. It's fine at 16x speed, but options include higher-conversion reactors later in the run,
  smaller vessels for deep reactions, or contracts sized from the solver's yield.
- **Frame time.** Drawing the plant takes about 24 ms per frame in a headless test, under 60 fps.
  Worth profiling if the game feels sluggish.
- **The economy's player mix (40/30/30) is an assumption.** Playtest data should replace it.
  Careful players still bank about $3k by contract 8; if runs stay endless, they may need a
  late-game money sink.
- **The UI scale isn't saved** between runs of the game.
- **Columns have no holdup,** and reactors don't react with no inflow.

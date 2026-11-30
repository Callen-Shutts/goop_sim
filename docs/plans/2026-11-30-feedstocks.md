# Feedstocks: more inlets, mixtures, make or buy

Status: F1-F3 built (2026-11-30); F4 not built. Differences from the plan:

- F2's "off-ratio feed" was dropped: with separate inlets you set the ratio yourself, and a
  blend is just a raw feed contaminated with another raw material.
- No guard-column support in the solver: contaminants are handled by the product's columns,
  and the beatability report showed that is enough (with the purity caps and NEEDED fixes).
- The economy sim's players never buy an intermediate (it can only cost them money there).
- A BUY offer is never a reactant of the contract's own new reaction (user feedback): only an
  intermediate further upstream, so it shortens the plant but never replaces the level's
  reaction. No offers at contract 2; 75% when there is a candidate.
- A late raw material's contract grant includes a pump; a two-raw run's starting hand has a
  third pump and a mixer.

## Problem

Every run has one FEED inlet. It carries either pure A or a premixed A+B at the first
reaction's ratio, and its composition never changes. The front end of the plant is always the
same: one pump, then the first reactor. Ratio, raw-material quality and sourcing are never
decisions.

## What exists already

- `Network` already handles any number of `Feed` fixtures. Pumps draw from whichever feed they
  are piped to (`network.py`), and tidy places every feed in layer 0.
- The solver gives each reaction up to two sources (`sources_of`). It mixes them on a share grid
  (`_trains_for`) and treats the feed as a single source named "feed" with one composition.
- Contracts past the end of the chain already ship a dirty feed (5-15% W).

## Mechanics

### F1. One inlet per raw material

- Each raw species gets its own fixture (FEED A, FEED B). Nothing is premixed.
- A two-feed first reaction needs two pumps, and you set the ratio yourself.
  - Running B in excess drives A to full conversion. That makes "react it away" (the
    close-pair escape) something you tune.
  - Running off-ratio leaves unreacted feed for the columns to remove.
- A later reaction can bring a **new raw material**. For example, contract 3's reaction is
  C + X -> E, and FEED X arrives with contract 3.
  - X is rolled with the run, so it is on the boiling ladder from the start.
  - The plant grows a second front end partway through the run.
- Every reaction keeps at most two reactants, so the solver's two-source limit holds.

### F2. Feeds change between contracts

The contract card shows each feed's grade, for example `FEED A: 88% A, 12% D`.

- **Contaminated feed.** From contract 2 on, a feed can arrive with 3-15% of another species.
  - The contaminant is W or an existing species, which may be a reactant or product somewhere
    in the chain.
  - It is a problem when it boils next to something you sell, or reacts where you don't want it.
    A guard column or decanter on the feed line (pretreatment) becomes a real design choice.
- **Off-ratio feed.** A premixed supplier blend can drift from the stoichiometric ratio.
- **Escalation.** Contract 1 is always clean, and contamination grows with the contract number.

### F3. Make or buy: bought intermediates

- From contract 2 on, a contract can offer an earlier product as an optional extra inlet.
  - Example: `FEED C (bought): 92% C, $0.30/gal, up to 4,000 gal`.
  - You pay for what you draw. It is settled like steam, as a BOUGHT FEED line.
- Buying C lets you skip or shrink the train that makes it, and free those columns for the new
  product.
- Making C costs nothing per gallon, but takes equipment, steam and room.
- Prices are set so that buying the whole need costs roughly as much as a NEEDED column. That
  makes it a real trade, not an obvious pick.
- It is optional, so the beatability guarantee is proven without it.

### F4. Feed grades (optional money sink)

- A raw feed can come in two grades:
  - **Technical:** free and contaminated (F2).
  - **Pure:** clean, at a price per gallon.
- This gives late-game cash a use. BALANCE.md notes careful players bank about $3-5k by
  contract 8.
- It overlaps with F3, so it is only worth adding if late cash is still a problem afterwards.

## Implementation

**Chemistry** (`sim/chemistry.py`)

- `Chemistry.feeds` becomes a list of raw feedstocks: species, the contract that introduces
  it, and its base grade.
- Generation may add a new raw species to a later reaction (F1).
- The species ordering and letters are updated, and properties are rolled for all species.

**Contract** (`run/contract.py`)

- `Contract.feeds: dict[name, FeedSpec]` replaces the single feed stream.
  - `FeedSpec` holds the stream, an optional price per gallon, and whether the feed is optional.
- Contaminants are rolled per contract (F2), and bought intermediates are offered (F3).
- `Payout.feed_fee` is added.

**Run state** (`run/state.py`)

- `RunState.feeds` holds one `Feed` fixture per inlet. Fixtures are created when their feed
  first appears and kept in place after that.
- Restart restocks all of them.
- `ensure_feed` scales every required feed by the same factor.
- Save version 3, with a migration that turns the old single feed into FEED A, or FEED A plus
  FEED B, unmixed.

**Solver** (`content/solver.py`)

- Sources become named feeds instead of one "feed" source.
- A bought intermediate is an alternative source for a reactant, tried as a branch. The
  guarantee runs with optional feeds removed.
- Contaminants are just composition, which the solver already handles.
- New: a guard column on a feed line. Only add it if the beatability report shows it is
  needed; `cap_purities` and the store's NEEDED fixes may cover it.

**Store**

- No new kinds. The NEEDED fixes already see the contaminated feed through the solver.

**UI**

- Feed fixtures stack down the left edge, each labelled with its species and grade. A bought
  feed shows its price on its tag.
- The header gets a FEED $ total and the result screen a BOUGHT FEED line.
- The contract card and next-contract panel list the feeds.

**Checks**

- Rerun `tools/beatability.py --runs 300` and `tools/economy_sim.py`.
- The economy sim's players need a rule for when to buy an intermediate (smart: when it is
  cheaper than the column it saves).

## Order

Build F1 then F2 (free, deepen the front end), check beatability, then F3. Build F4 only if
late-game cash still piles up.

# Session 2026-12-28: run modes and the collection

Summary log, not a transcript.

## Conversation

1. The user asked to start thinking about run modes, run types and a collectables tab showing how many
   rare cards they have collected. The result was a design doc (Standard, Draft, Daily Plant, Test
   Plant, hazard levels, the collection) with mock-ups.
2. From its options the user chose to build the collection and a win at contract 10 first.

## Built (on 0.2.0a5 plus the 2026-12-27 bug fixes)

- `run/collection.py`, the COLLECTION page, NEW tags in the store, and the win screen with a pick of
  one missing rare. See DESIGN ("Winning", "Collection").
- The rare precision splitter and rare manifold had the same stats as the uncommon ones. The manifold
  now has a fourth inlet when rare. The splitter stops at uncommon (`Archetype.max_rarity`), so there
  are 19 rare cards, not 20.
- Merged with the tricky products branch: the crystalliser and membrane make it 21.
- The new `RunState` fields get defaults when an older save loads. The save version is 4, as in the
  tricky products branch.

## Measured

42 simulated 10-contract runs (`tools/economy_sim.py` policies, buying NEEDED cards and then any
affordable rare): about 8 rares offered and 4 bought a run. Resampling those runs, half the cards take
about 4 runs and all of them about 40, without the card a win gives.

## Open

- Contract 10 is an ordinary contract.
- In a 1280-wide window the store's NEEDED warning overlaps "No new reaction". It did before this
  change too.

## Merged with the new equipment

- The win screen waits for the store to be stocked, as GO TO STORE does (`RunState.dealing`), because
  MAIN MENU there saves the run.
- With the crystalliser and the membrane there are 21 rare cards.

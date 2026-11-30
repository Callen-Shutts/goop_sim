# Plan: landing screen + saves, and contract escalation

Status (2026-11-29): approved. **Part A is built** (branch `saves-and-title`, see docs/sessions/2026-11-29.md). Part B has not been started. Manual slots stay after RUN OVER (save-scumming allowed), and blend orders come last.

Decisions already made with the user:
- Saves: **autosave + 3 manual slots**. CONTINUE loads the newest save, LOAD picks one.
- Difficulty: a new reaction should not be the only way a contract gets harder. Explore and add other ways, such as more product streams at once (A, B *and* C, not just A and C) and higher purity.
- Run length: **finite, then endless**. A win screen at contract 10, then an option to keep going.

The two features don't depend on each other. Part A comes first because it is smaller, and because the save format has to exist before Part B changes what a run contains.

---

## Part A: Landing screen and saves

### A1. What the player sees

**Title screen** (`scenes/title.py`, new `TitleScene`), drawn in the same HMI style: the black background, a big cyan GOOP SIM tag and a softkey-style vertical menu.

| Button | Behaviour |
|---|---|
| CONTINUE | Loads the newest save (autosave or slot). Greyed out if there are none. Shows "CONTRACT 4 · $1,240 · 2h ago" under the label. |
| NEW GAME | Starts a run. A small optional SEED field is filled at random and can be edited, so a run can be replayed. If an autosave run is in progress, it asks "Abandon current run?" first. |
| LOAD | Opens the slot list: AUTOSAVE, SLOT 1-3. Each row shows the contract, money, seed, the screen it was saved on (PLANT / STORE), the date and a LOAD button. Empty slots show EMPTY. A save from an older game version shows INCOMPATIBLE and can't be loaded, but can be deleted. |
| QUIT | Closes the game. |

**Pause menu**: Esc, when Esc has nothing else to cancel (a pending pipe or drag cancels first, as now), or a new MENU softkey. It works in the plant screen and the store. Options: RESUME, SAVE TO SLOT (pick 1-3, two-click overwrite), LOAD, MAIN MENU (autosaves first), QUIT TO DESKTOP (autosaves first). The sim pauses while the menu is open.

**Game start** goes to the title screen instead of straight into a new run. A `--seed N` / `--new` command-line flag keeps a fast path for development.

**RUN OVER** offers MAIN MENU or NEW RUN instead of jumping straight into a new run. The finished run's autosave is deleted, roguelike style; manual slots are kept.

### A2. What a save contains

The whole `RunState` (chemistry, rng state, network with pipe contents and reactor contents, inventory, money, contract, store offers, lock and reroll cost, restarts and fee tallies) plus a small **scene record**: which screen (play or store), and for play the camera, zoom, speed and whether it was running. Loading mid-contract resumes the plant exactly where it was, liquid in the pipes included.

Not saved:
- Undo history. It is cleared on load, the same as at a new contract.
- The background feed-sizing thread. On save, `settle_feed(wait=True)` runs first so the result is in the contract. If the job is still pending at load (it can't be, but to be safe), `schedule_feed()` runs again.

### A3. Format and storage

- **pickle** with a header dict: `{"version": SAVE_VERSION, "meta": {...}, "state": <pickled RunState>}`. `sim/`, `content/` and `run/` are pure Python dataclasses with no pygame, so pickle handles the object graph and keeps identity (a pipe's ports point at the same units as the network). `RunState` gets `__getstate__` / `__setstate__` to drop and rebuild `_feed_job`. JSON was considered and rejected for now: it would mean hand-writing a serializer for every equipment type and the network graph, which costs a lot and breaks every time something new is added.
- `meta` is a separate small pickle read without loading the state, so the LOAD list stays fast. It holds level, money, seed, scene, timestamp and game version.
- `SAVE_VERSION` is an integer that goes up whenever a change to `run/`, `content/` or `sim/` changes the state's shape. A version mismatch means INCOMPATIBLE, never a crash. Loading is wrapped so any unpickling error also shows as a damaged save.
- Location: `%APPDATA%\goop_sim\saves\` (`~/.local/share/goop_sim/saves` on other systems), overridable with `GOOP_SAVE_DIR` so tests use a temp folder. Files: `autosave.sav` and `slot1.sav`-`slot3.sav`.
- Writes are atomic: write `*.tmp`, then `os.replace`. A crash during a save never corrupts the previous one.
- Security: pickle only loads files the game wrote in its own folder. That is fine for a local single-player game, and it will be written down in ARCHITECTURE.

### A4. When it autosaves

- At the start of every contract, after `start_contract`.
- On entering the store, after `complete_contract`, so the payout can't be lost.
- After each store purchase, sale or reroll, so you can't reroll and then quit to get the old stock back.
- On MAIN MENU, QUIT and window close (`pygame.QUIT`, Ctrl+Q).
- Every 60 s of real time while the plant screen is open. This is cheap: the state is a few hundred KB at most, written in under a few ms. It will be measured, and throttled if needed.

### A5. Module layout (follows the layer rules)

- `run/saves.py` (no pygame): `save_dir()`, `write(slot, run, scene_record)`, `read_meta(slot)`, `load(slot)`, `delete(slot)`, `newest()`, `SlotInfo`. Fully unit-tested.
- `scenes/title.py`: `TitleScene` (main menu + load list + new-game seed field).
- `scenes/menu.py`: a pause-menu overlay used by both `PlayScene` and `StoreScene` (one class, drawn on top, gets events first).
- `game.py`: starts on `TitleScene`; `continue_run()`, `load_run(slot)`, `new_run(seed)`, `autosave()`, `to_title()`; a scene can say what to save via `scene_record()`; autosave on quit.
- `PlayScene` / `StoreScene`: `scene_record()` and restoring from one (camera, zoom, speed).
- Small extra: also save the UI scale and fullscreen choice in `%APPDATA%\goop_sim\settings.json`. This answers the "UI scale isn't saved" open question at almost no cost.

### A6. Tests

- Round trip: play a contract partway, save, load, then step the original and the loaded copy N steps and assert identical outlets, money and rng draws (determinism).
- Save in the store with a locked offer and reroll cost raised; load; the offers, lock and reroll cost are identical; buying still works and the upgrade targets resolve to the loaded units (identity kept).
- A version mismatch and a corrupt file both give INCOMPATIBLE / damaged, never an exception. An atomic write leaves the old file if writing fails.
- `newest()` picks the right slot by timestamp; RUN OVER deletes the autosave only.
- UI smoke tests under `SDL_VIDEODRIVER=dummy`: title → NEW GAME → play; Esc → SAVE TO SLOT 2 → MAIN MENU → LOAD slot 2 → back at the same contract and camera; CONTINUE greyed out with no saves.

---

## Part B: Contract escalation (harder without only adding reactions)

### B1. The idea

Today difficulty has one main lever: each contract unlocks the next reaction, and after the 4-reaction chain contracts only get bigger, purer and dirtier. The plan is to make difficulty a **budget spent on several levers**, so contracts alternate:

- **Unlock contracts**: a new reaction (a new product to make).
- **Squeeze contracts**: no new chemistry. The plant you already have must do more at once, purer, or under constraints.

Each contract gets a **difficulty budget** from its level. The contract generator spends it on levers, and every lever has a point cost. Two contracts at the same level then feel different, and the endless mode only has to raise the budget.

### B2. The levers

Each lever needs **level-solver support**. "Every level is provably beatable" is the core rule of the game, so a lever only ships when `solver.solve` / `build` / `verify` understand it and `tools/beatability.py` passes.

| # | Lever | What the player has to do | Cost | Engine work |
|---|---|---|---|---|
| L1 | **New reaction** (as today) | Build a reactor train for a new product | 3 | none |
| L2 | **More product streams** | Deliver *several* species at once, each into its own outlet: the newest product, earlier ones, and with an A+B or dirty feed even a **recovered feed species** ("ship back 90% B"). PRODUCT outlets go up to **5** (today 3). | 1 per extra order | Solver: a "recovery train" with no reactor (feed or a reactor's leftovers → columns). Outlet count, layout room, header space for 5 orders. |
| L3 | **Purity grades** | Orders come in named grades: TECH 75%, INDUSTRIAL 85%, HIGH-PURITY 92%, PHARMA 97%. Raising a grade is a lever; grades show as a badge on orders and outlets. | 1 per grade above TECH | Mostly data. The solver already handles purity; check that the store's NEEDED fix (Polisher / Sharp-cut) can reach 97%. |
| L4 | **Impurity cap** | "C ≥ 85% **and W ≤ 1%**" (or "and no A over 2%"). A stream can be pure enough in C but still fail because one contaminant is too high, which pushes columns aimed at that species. | 1 | `Outlet.spec` becomes a `Spec` (target, min purity, caps). Outlet grading, solver purity check, `fixing_column` built against the capped species, card and header text. |
| L5 | **Blend order** | "Deliver a 60/40 C:D blend (±4%)". Two purified streams mixed at a ratio into one outlet: a splitter-and-mixer tuning puzzle using what you already make. | 2 | `Spec` gains a recipe; grading checks each species' share. The solver already mixes sources at a ratio (`SHARE_GRID`, `fine_split`), so this reuses it for an outlet. Purity bonus = how close to the recipe. |
| L6 | **Dirty feed** | The feed contains 5-15% W (today only past the chain), or later a second contaminant (an inert X) that no reaction uses. Everything downstream has to cope. | 1 (X: 2) | W exists already. X is a new inert species with its own colour; columns' `top` gets an entry for it, and the starting/fix columns account for it. |
| L7 | **Lean feed** | Feed is capped at, say, 1.6x what the solver's plant needs instead of being topped up generously. Sloppy tuning and spills now really can run you dry, so recycles and tanks matter. | 1 | `ensure_feed` with a smaller headroom for that contract; the restart rule is unchanged. |
| L8 | **Strict client** | Off-spec fee x4 and spill fee x3 for this contract, but +25% base pay. A risk/reward contract that punishes "dump it and see". | 1 | Contract fields; `settle` reads them. |

Considered and **left out for now** (open to bringing back):
- *Three-reactant reactions* (A + B + C → F). This changes the chemistry generator and the solver's source search (three sources, two ratios) and needs 3-way mixers dealt reliably. Good for a later "stage 3" update.
- *Rate floor / deadline*. It contradicts the current "time doesn't cost money" rule and fights the 1/4/16x speed control.
- *Equipment failures*. Already decided against (randomness lives in equipment and chemistry).

### B3. Run structure: 10 contracts, then endless

The four chain reactions unlock at contracts **1, 2, 4 and 6**. The others are squeeze contracts. Proposed budgets (points beyond each unlock):

| Contract | Kind | Budget | Example roll |
|---|---|---|---|
| 1 | unlock R1 | 3 | C at TECH |
| 2 | unlock R2 | 3 + 1 | D at TECH + C at TECH |
| 3 | squeeze | 3 | C, D **and recovered B**, or D at HIGH-PURITY + C |
| 4 | unlock R3 | 3 + 2 | E + D at INDUSTRIAL + dirty feed |
| 5 | squeeze | 4 | E with a W ≤ 1% cap + a C:D blend |
| 6 | unlock R4 | 3 + 2 | F + E at INDUSTRIAL + strict client |
| 7 | squeeze | 5 | four streams, one at HIGH-PURITY |
| 8 | squeeze | 6 | lean feed + PHARMA E + inert X in the feed |
| 9 | squeeze | 7 | blend + two caps + four streams |
| **10** | **final contract** | 8, fixed shape | 5 streams: one PHARMA, one blend, one capped, dirty feed. Pays x2. |

The generator rules:
- Every contract still includes its level's main order (the new product on an unlock, the newest product otherwise). Levers fill the rest of the budget at random, weighted towards ones not used in the last two contracts so contracts feel different.
- Each lever has a minimum level (blends from 5, PHARMA from 7, X from 8) and needs the run's chemistry to allow it (recovered B needs an A+B feed or dirty feed; a W cap needs W to exist somewhere).
- Order sizes still scale to the yield cap, so total gallons shrink as orders multiply.
- **Pay scales with points spent**: base × (1 + ~0.2 × points). The exact factor comes from re-tuning with `tools/economy_sim.py`.
- The store's **next-contract panel and the play header list each order with its grade badge, caps, blend recipe and modifier tags**, so you can shop for what's coming. That panel was already designed for this.

**Win screen** after contract 10: RUN COMPLETE, with a run summary (contracts, money earned, the best purity reached, the seed). It then offers **KEEP GOING (ENDLESS)** or **MAIN MENU**. In endless mode the budget goes up by 1 per contract with no cap, lever strengths go up (PHARMA 98-99%, tighter blend tolerance, more contaminants), and the score is the last contract reached plus money earned, shown on the title screen as BEST.

### B4. Engine changes, in order of risk

1. **`Spec` object** (`sim/equipment.py` or a new `sim/spec.py`): `target`, `min_purity`, `caps: dict[species, max_fraction]`, `blend: dict[species, share] | None`, `tolerance`. `accepts(stream)` and `quality(stream)` (for the bonus). `Outlet` grades with it; `Order` carries one. This is plain data with tests, and the only `sim/` change.
2. **Solver**: generalise "purity of a train ≥ order purity" to "the train's composition satisfies the Spec robustly". Add caps (a per-species check on `comp`), recovery trains (no reactor), and blend outlets (two trains mixed at a ratio, robust to ±1 splitter step). `first_unmet` and `fixing_column(against=...)` learn about caps.
3. **Contract generator** (`run/contract.py`): `Lever` table, budget per level, `make_contract` spends it. Contract gets `levers`, `fee_multipliers`, `pay_multiplier`, `final`, `endless`.
4. **Outlets 4-5**: `RunState.start_contract` and the tidy layout already handle any number; check the header and store panel fit at 1280x720.
5. **UI**: grade badges, cap and blend lines on the header progress bars, store next-contract panel, outlet tags; win screen; endless indicator.
6. **Balance**: run `tools/beatability.py --runs 300` until it shows 100%, and `tools/economy_sim.py` + `tune_economy.py` until the money-failure rate is back at 10-30%. Update `docs/BALANCE.md`.

### B5. Tests

- `Spec` grading: purity, caps, blend tolerance, edge cases (empty streams, exact thresholds).
- Generator: over 200 seeds × 10 levels, every contract stays within its budget, respects minimum levels and chemistry prerequisites, contract 10 has the final contract's shape, and endless budgets keep rising.
- Solver: recovery train, cap-driven fixing column, blend outlet robust to ±5%, all with small hand-made plants.
- **Beatability** (`tests/test_beatability.py`): extend `GOOP_BEAT_LEVELS` to 10 by default, plus a couple of endless levels in the long run.
- Saves: a mid-contract save with a blend outlet and caps round-trips. `SAVE_VERSION` goes up when Part B lands.

---

## Order of work

1. **A: saves core** (`run/saves.py` + tests).
2. **A: title screen, pause menu, autosave hooks, settings.json**, then a headless UI smoke test. *Checkpoint: playable with menus, which you can try.*
3. **B: `Spec` + outlet grading + `Order` change** (no gameplay change yet, so every existing test must still pass).
4. **B: solver support** for caps, recovery trains and blends, with tests.
5. **B: lever generator + 10-contract structure + pay scaling**, then the beatability and economy runs. *Checkpoint: playtest contracts 1-10.*
6. **B: UI for badges, caps, blends and modifiers; win screen; endless mode; best score.**
7. Docs: DESIGN (decisions and open questions), ARCHITECTURE (new modules), BALANCE, and a session log.

Each step is committed on its own branch/commits so it can be reviewed and rolled back separately.

## Questions to settle before or during the build

1. Lever costs and the contract 1-10 table above are first guesses; they will be tuned with the beatability and economy tools. Is that schedule the right *shape* (new reactions at 1/2/4/6)?
2. Should manual slots let you "save-scum" (reload a slot after a bad contract)? The plan allows it. The alternative is to tie slots to the run and delete them on RUN OVER as well.
3. Blend orders (L5) are the biggest solver job. If time is short they can come last, as a separate step after everything else is in.

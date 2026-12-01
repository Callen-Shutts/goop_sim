# Contributing to goop_sim

These are the working rules for people and for Claude sessions. The reasoning behind them is in
[docs/plans/2026-11-29-code-quality.md](docs/plans/2026-11-29-code-quality.md). Every check runs on
the development PC: there is no CI service.

## Setup

Install [uv](https://docs.astral.sh/uv/), then, once per clone:

```
uv sync                      # .venv on Python 3.11 with the locked dev tools
uv run pre-commit install    # the commit hook (ruff) and the push hook (the gate)
```

| Task | Command |
|---|---|
| Run the game | `uv run python -m goop_sim` |
| Tests | `uv run pytest -q` |
| Every check, quick feedback on the working tree | `uv run python tools/check.py` |
| Some checks | `uv run python tools/check.py lint tests` |
| The PR gate, as the push hook runs it | `uv run python tools/check.py --gate` |
| Beatability report | `uv run python tools/beatability.py --runs 300` |
| Replay one beatability seed | `uv run python tools/beatability.py --seed N` |
| Add or upgrade a dependency | `uv add PACKAGE` / `uv lock --upgrade-package PACKAGE` |

`.venv\Scripts\python -m ...` works too; `uv run` just makes sure the venv matches `uv.lock` first.

## The gate

Every `git push` runs `tools/check.py --gate`, and a failing step refuses the push. The steps, cheapest
first:

| Step | What it checks |
|---|---|
| lint | `ruff check`, `ruff format --check`, the import-linter contracts, `uv lock --check` |
| types | mypy on the packages listed in `pyproject.toml` (advisory until Phase 2 of the plan) |
| tests | pytest with branch coverage and the floors below, on the newest Python pygame-ce supports (`.venv-newest`, made by the gate), where coverage costs almost nothing |
| diff | at least 80% of the lines the branch changes run in the tests (diff-cover against `main`) |
| floor | the tests again on Python 3.11 (`.venv`), the oldest the game supports |
| e2e | builds the wheel, installs it with the locked dependencies in a fresh venv, launches the game from it |
| rules | `tools/beatability.py --runs 300`, only when the game rules changed since its last pass |

- **It tests the commit.** The gate refuses to run while `src/`, `tests/`, `tools/`, `pyproject.toml`
  or `uv.lock` have uncommitted changes, so what passed is what gets pushed.
- **A tree that passed is not tested again.** Re-pushing, rebasing to the same content or pushing a
  new branch name is instant.
- **Unfinished work:** `git push --no-verify` skips the gate for a backup push. Such a branch can't be
  merged until the gate passes on its last commit.
- **The table for the PR** is printed at the end and saved in `.git/goop-check/last-summary.md`.
  Paste it into the PR description.
- **Rules changes:** a change under `src/goop_sim/sim/`, `src/goop_sim/content/`, `run/contract.py`,
  `run/state.py` or `tools/beatability.py` makes the gate run the 300-run beatability check (about
  10 minutes). Every dealt contract must stay beatable. A failure names the seed to replay.

The nightly run (`tools/nightly.py`, started by the Claude scheduled task `goop-nightly`) runs the
whole gate on a clean checkout of `origin/main` with a fresh venv, then beatability on 300 seeds no
run has tried. Results are in `%LOCALAPPDATA%\goop_sim_ci\latest.md`. When the last nightly failed,
`check.py` says so before anything else.

## Code standards

- `ruff format` decides layout (line length 110). Don't format by hand or discuss style in review.
- **Layers import downward only**: `main` > `game` > `scenes` > `ui` > `run` > `content` > `sim`.
  `sim/`, `content/` and `run/` never import pygame. import-linter enforces both.
- **Names carry units**: `_gal`, `_gpm`, `_s`, `_px`, as in `capacity_gal` and `setpoint_gpm`.
- **All randomness comes from the run's `random.Random`**, so a run replays from its seed. Ruff bans
  the module-level `random.*` functions.
- No `print` in `src/` (tools and tests may print).
- Equipment dataclasses use `eq=False`: units compare by identity.
- Bump `SAVE_VERSION` when what a RunState holds changes.
- New functions stay at complexity 15 or below; split them instead. The functions over the limit
  today are on the debt list below and carry `# noqa: C901` until they are split.
- Comments say *why*, never what the code already says. The comment on `PIPE_GAL` is the model.
- A `# noqa`, `# type: ignore[code]` or `# pragma: no cover` names the rule and gives the reason.

### Complexity debt

Functions over complexity 15, to split when next touched (Phase 3 starts with `handle_event`):

| Function | Complexity |
|---|---|
| `scenes/play.py` `PlayScene.handle_event` | 35 |
| `content/solver.py` `build` | 29 |
| `content/solver.py` `_trains_for` | 25 |
| `ui/layout.py` `tidy` | 24 |
| `ui/widgets.py` `draw_equipment` | 21 |
| `ui/widgets.py` `_details` | 20 |
| `content/solver.py` `solve` | 18 |
| `scenes/store.py` `StoreScene.on_click` | 18 |
| `sim/equipment.py` `Reactor.steady_out` | 17 |
| `sim/network.py` `Network.step` | 17 |
| `sim/network.py` `Network._inline_order` | 17 |
| `ui/widgets.py` `draw_body` | 17 |
| `scenes/store.py` `StoreScene.draw_bonus` | 16 |

## Tests and coverage

Coverage is branch coverage, gated per layer. A floor only ever goes up: when a layer has stayed 3
or more points above its floor for a release, raise it in `tools/check.py`. Never lower one to make
a change pass.

| Layer | Floor |
|---|---|
| `sim/` | 95% |
| `content/` | 92% |
| `run/` | 90% |
| `ui/` | 75% |
| `scenes/`, `game.py`, `prefs.py` | 65% |
| Total | 82% |
| Lines a branch changes | 80% |

Test markers (`--strict-markers` makes a typo an error): `property`, `ui`, `beat`, `e2e`, and `slow`
(nightly only; `pytest` skips it by default). No test opens a window: the tests use the SDL dummy
video driver.

## Branches, commits and PRs

- Branches are short-lived, start from `main` and cover one topic. PRs are squash-merged into a
  protected `main`.
- Keep a PR small enough to review in one sitting; about 400 changed lines of non-test code is a good
  ceiling.
- Commit messages: an imperative summary line, then a body that says why.
- Every PR is reviewed before it merges, even with one developer: read the diff on GitHub and run a
  Claude Code `/code-review` pass. Reviewers check the invariants above, that the tests would fail if
  the change were wrong, and that names carry units.

### Definition of done

1. `tools/check.py --gate` passed on the last commit, and its table is in the PR.
2. New behaviour has tests, and the changed lines meet the diff-coverage floor.
3. If it changes the rules, the gate's 300-run beatability check passed and its numbers are in the PR.
4. If what a RunState holds changed, `SAVE_VERSION` is bumped and a save fixture added.
5. The docs are updated: ARCHITECTURE for structure, DESIGN for decisions, CHANGELOG for players.
6. A UI change has a screenshot in the PR.
7. Claude sessions write their session log in `docs/sessions/`.

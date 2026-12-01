# goop_sim

Roguelike chemical-engineering game with an HMI/SCADA look, in Python + pygame-ce. Read these first:

- `docs/DESIGN.md`: game concept, decisions made, open questions
- `docs/ARCHITECTURE.md`: layers, modules, how to extend
- `docs/sessions/`: one summary log per working session. Add a new file each session, named by date.
- `docs/SUMMARY.md`: detailed summary of the solver, store, economy and all recent work
- `docs/BEATABILITY.md`: how every level is proven beatable (`tools/beatability.py`, `tests/test_beatability.py`)
- `docs/RELEASING.md`: building and staging playtest executables (`tools/release.py`)
- `CONTRIBUTING.md`: code standards, the gate, coverage floors, definition of done. Work is done when `tools/check.py --gate` passes on the last commit.

## Commands

- Setup: `uv sync` (venv from `uv.lock`), then `uv run pre-commit install` once per clone
- Every check: `uv run python tools/check.py` (working tree) or `--gate` (what the push hook runs); `tools/check.py lint tests` for some steps

- Run: `.venv\Scripts\python -m goop_sim`
- Test: `.venv\Scripts\python -m pytest -q` (includes the beatability cornerstone, about a minute)
- Beatability report: `.venv\Scripts\python tools\beatability.py --runs 300` after changing chemistry, contracts, equipment, the store or the reactor model. Every dealt contract must stay beatable.
- Playtest build: `.venv\Scripts\python tools\release.py` (dev) or `--channel alpha|beta|rc|release --tag`; see `docs/RELEASING.md`. Needs `uv sync --extra build` once.
- Headless smoke test of the UI: set `SDL_VIDEODRIVER=dummy` and drive `PlayScene.handle_event` with synthetic pygame events.

## Rules

- `sim/` must not import pygame. Game logic goes there with tests; drawing goes in `ui/`.
- Equipment dataclasses use `eq=False`; keep it.
- Update `docs/DESIGN.md` when a design question is answered, `docs/ARCHITECTURE.md` when structure changes, and add a session log at the end of a session.
- On Windows, create files with the Write tool rather than very large shell heredocs.

# Session 2026-11-30

Summary log, not a transcript. Continues the code-quality planning from 2026-11-29
(docs/plans/2026-11-29-code-quality.md).

## Conversation

1. User asked to start Phase 1 of the code-quality plan and to find out what is taking up the
   PC's memory.

2. **Memory.** At 12:30, with nothing heavy running: 28.2 GB of a 34.7 GB commit limit in use and
   13.8 GB of RAM available (mostly standby cache). The page file is managed by Windows (2 GB now;
   it had grown to about 5 GB during yesterday's beatability run, which is why the limit read 37 GB
   then). Processes hold 20.2 GB, the kernel about 3 GB (non-paged pool 1.1 GB, high after 11 days
   of uptime), shared memory the rest. By app: Firefox 4.6 GB (20 processes), the Claude app and
   three Claude Code sessions 3.8 GB, Spotify 1.6 GB, Steam 1.3 GB, Discord 1.1 GB, Opera 1.0 GB,
   Edge WebView2 0.7 GB, Explorer 0.6 GB, Snipping Tool 0.4 GB. WSL and Docker were stopped, and no
   goop_sim process holds much (a launcher left from last night holds 2 MB). The nightly fits, with
   about 6 GB of headroom before the page file has to grow; `tools/nightly.py` now records the
   commit at the start of each run and flags it under 4 GB free.
   Under load the risk showed up: at 12:58 this session's 300-run check and the other session's
   300-run check ran at once, and the commit reached 34.4 of 34.7 GB. Windows grew the page file
   from 2 to 3 GB and nothing failed. Each beatability worker grows to about 170 MB because
   `content/solver.py` caches `Reactor.steady_out` for up to 200,000 inlets per process
   (`_STEADY_CACHE`, cleared when full). So one 300-run check holds about 3 GB once its 16 workers
   warm up, and two at once nearly fill the commit. (The cache key uses `id(reactor.reaction)`,
   which Python can reuse for a new object once an old one is freed; a wrong hit would also need an
   identical conversion, rating and inlet, so it is unlikely, but worth keying by value in Phase 2.)

3. **Where Phase 1 is built.** `saves-and-title` is still uncommitted and another session ("Goopsim
   launch") was working in the main checkout, so Phase 1 went on a new branch `quality-phase1`
   from `main`, in a worktree at `.claude/worktrees/quality-phase1` (listed in `.git/info/exclude`
   so the main checkout's status stays clean). Files that `saves-and-title` changes were left alone
   where possible; `main.py` is the exception and will conflict trivially.

4. **Phase 1 pieces.** `pyproject.toml` (a uv dependency group, ruff, mypy, import-linter, coverage
   and pytest config), `uv.lock`, `.python-version`, `tools/check.py` (the gate), `tools/nightly.py`,
   `tools/beatability.py` exiting 1 on a stuck run, `main.py --frames`, `tests/test_launch.py`,
   `.pre-commit-config.yaml`, `.gitattributes`, `CONTRIBUTING.md`, the PR template, and pointers in
   CLAUDE.md and ARCHITECTURE.md. The plan's section 10 has a "Phase 1 progress" list: what is done,
   what changed from the plan, and what waits for `saves-and-title` to land on `main`.

5. **Findings while building.**
   - Coverage on Python 3.11 made the suite take 116-190 s (sys.settrace); on 3.15 (sys.monitoring)
     49 s, against 45 s with no coverage. So the gate measures coverage on the newest Python and
     runs the plain tests on 3.11.
   - uv 0.13.9 on Windows reports an error after installing Python 3.15 (its minor-version link)
     although the interpreter works; `check.py` works around it.
   - On `main`'s committed code (without `saves-and-title`): ruff 85 findings (51 fixable), 25 files
     to reformat, mypy 12 errors in `sim/`, coverage 74.7% in total (`sim` 96.6, `content` 95.2,
     `run` 94.0, `ui` 66.5, `scenes` 49.0). The UI floors only hold once the menu and editor tests
     from `saves-and-title` are merged.

6. **The gate on the worktree** (`tools/check.py --keep-going`, then `tools/check.py rules`), with
   another session's 300-run check sharing the CPU: lint FAIL (the old findings, fixed by the
   post-merge mechanical commit), types FAIL (advisory, Phase 2), tests pass but coverage is under
   the UI floors (above), diff PASS, floor PASS on Python 3.11.5, e2e PASS (wheel built, installed
   fresh, 120 frames; 2.7 s idle, 32 s under that load), rules PASS: **300/300 runs beat all 8
   contracts on `main`'s committed code** (1,626 s under load). So the 3 stuck seeds of 2026-11-29
   (162, 183, 298) come from the uncommitted `saves-and-title` changes. After Phase 0, the gate's
   rules step runs on the merged code and will refuse a push until they are fixed.

7. **The nightly, tried end to end** (`tools/nightly.py --quick --ref <snapshot>`; the snapshot is a
   commit object of the worktree that no branch points to, so nothing was committed): clean room
   35 s (worktree in `%LOCALAPPDATA%\goop_sim_ci\work`, `uv sync --locked`), the whole gate in it
   288 s with the same results as on the worktree, 24 new seeds (300-323) 24/24, a summary naming
   the failed steps and the command to reproduce them, the memory flag (32.2 of 35.9 GB at the
   start), exit code 1. The clean-room worktree was removed afterwards, and quick mode wrote no
   `state.json` or `latest.md`. A probe file in `sim/` importing pygame and calling `random.random`
   broke the import-linter contract and tripped F401 and TID251.

## Not done yet (waits for `saves-and-title` on `main`)

See "Phase 1 progress" in the plan's section 10: the rebase, the mechanical ruff commit, the
coverage floors, fixing seeds 162/183/298, `pre-commit install`, the `goop-nightly` scheduled task
and its permission allow list. Nothing is committed: the Phase 1 files are uncommitted on
`quality-phase1` in `.claude/worktrees/quality-phase1`.

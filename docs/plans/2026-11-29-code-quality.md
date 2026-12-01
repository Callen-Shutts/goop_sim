# Plan: code quality standards, tooling and the pipeline

Status (2026-11-29): proposed, nothing built. The baseline numbers in section 1 were measured today
on branch `saves-and-title` (uncommitted work included), with the tools installed in a scratch
folder. The project's `.venv` was not changed.

Revised the same day at the user's request: **everything runs locally on the development PC, with
no GitHub Actions.** The PR checks are a pre-push gate. The scheduled runs are Claude scheduled
tasks, managed in the Claude desktop app, and releases come from a script (section 7).

**Status (2026-11-30): Phase 1 is being built on branch `quality-phase1`** (worktree
`.claude/worktrees/quality-phase1`, from `main`), because `saves-and-title` is still uncommitted
and another session was working in the main checkout. "Phase 1 progress" in section 10 lists what
is done, what waits for Phase 0, and what changed from this plan while building it.

## The recommendation in brief

1. **Turn the rules we already have into checks.** The rules that matter most here exist only as
   prose: "sim/ must not import pygame", layers import downward, `eq=False`, bump `SAVE_VERSION`
   when a RunState changes, run beatability after changing chemistry. Each one becomes a test or a
   lint rule that fails the build.
2. **One toolchain, local first.** uv (locked dependencies), ruff (lint and format), mypy (types,
   added gradually), import-linter (layers), pytest with coverage and diff-cover, pre-commit. One
   command, `uv run python tools/check.py`, is the PR gate, and the nightly run uses the same
   script.
3. **No SonarQube for now.** On a 5k-statement Python project, the tools above find the same
   problems, faster, and before a push. Revisit it if more people contribute or we want a hosted
   trend dashboard (section 4). It is free at our size, so cost is not the reason.
4. **Coverage: branch coverage, gated per layer, plus a gate on changed lines.** A total floor of
   82% now (it is 83% today). The core layers get 90-95%, the UI 65-75%, and 80% of the lines a PR
   changes must be covered. Floors go up as coverage grows and never go down.
5. **Pipeline: everything on this PC, no GitHub Actions.** pre-commit (seconds) on every commit.
   On every push, a **local PR gate** (`tools/check.py`, a pre-push hook) runs lint, types,
   layers, the tests on Python 3.11 and the newest Python, the coverage gates, diff coverage, the
   launch smoke and the playthrough. It
   takes a few minutes. When the push changes the game rules, the gate adds the full 300-run
   beatability check. Results are cached by git tree hash, so an unchanged tree never re-runs.
   Two Claude scheduled tasks, managed in the Claude app, run the rest. Nightly: a clean-room run (fresh checkout and venv, the
   whole gate, 300 new beatability seeds, balance targets, security audit). Weekly: mutation
   testing, the 500-run report and outdated dependencies. `tools/release.py` makes releases.
   GitHub costs nothing.
6. **Docs.** Keep the current set and give each doc one job. Add `CONTRIBUTING.md` (these
   standards), `CHANGELOG.md`, short decision records in `docs/decisions/`, and a test that catches
   ARCHITECTURE.md drifting from the code.
7. **Roll out in four phases**, starting once `saves-and-title` is merged. Phase 1 reformats 30
   files, which would conflict with the open branch.

---

## 1. Where we are

| Area | Today |
|---|---|
| Size | 35 modules, 4,851 statements in `src/`. 10,000 lines with tests and tools |
| Tests | 161 pass: 31 s plain, 53 s with coverage (Ryzen 7 5800X, 16 threads). The beatability cornerstone is 13 s of that |
| Branch coverage | **83% total**. sim 97%, content 95%, run 93%, ui 79%, scenes 70%, game/main/prefs 78%. `main.py` is 0% |
| Lint (ruff, rules from 5.2) | About 120 findings, 74 auto-fixable: 14 unused imports, 2 unused variables (`content/solver.py:309`, `scenes/play.py:881`), 44 stale `noqa` comments, 12 functions over complexity 15 (worst: `PlayScene.handle_event` 35, `layout.tidy` 22, `solver.build` 21, `solver._trains_for` 20) |
| Formatting | No formatter. `ruff format` at 110 columns would change about 1,500 lines in 30 of 53 files |
| Types | Most functions are annotated, but nothing checks them. mypy finds 91 errors in 18 files at default settings. Most are `Optional` values used where an invariant says they are set (e.g. `sim/network.py:240-241`, `sim/equipment.py:245`). None is a confirmed bug, but each one crashes if its invariant ever breaks |
| Architecture | Clean today: the import-linter contracts in 5.4 both pass. Only convention enforces them |
| Beatability, 300 runs | 297/300 beat every contract (seeds 162, 183 and 298 got stuck), in 606 s. Another session was editing `sim/`, `content/` and `run/` while this ran, so the failures may come from that unfinished work. Either way, `tools/beatability.py` **exited 0 with failures**, so nothing automatic could have noticed. Section 7.3 fixes that |
| CI | None. No lock file. The only dev dependency is `pytest` |
| Docs | Strong and candid (DESIGN, ARCHITECTURE, BEATABILITY, BALANCE, sessions, plans), and already drifting: ARCHITECTURE.md says the venv uses Python 3.12, but it is 3.11.9 |

The tests are better than "passes some tests" suggests. The beatability test is a real proof of
the game's central promise. Determinism, mass balance and save round trips are tested, and the
UI is driven headlessly. What is missing is **enforcement and automation**: nothing stops a merge
when a rule is broken, and the slow checks only run when someone remembers them.

## 2. Principles

- **Encode the invariants.** This project's own guarantees come before generic metrics: every
  contract is beatable, a run replays from its seed, a save loads or says INCOMPATIBLE, mass
  balances, and the core runs without pygame.
- **One definition of "passing".** `tools/check.py` is the PR gate, and the pre-push hook runs it,
  so it can't be forgotten. The nightly run calls the same script in a fresh checkout with a fresh
  venv, which catches anything that only works because of your working copy.
- **Ratchet, don't big-bang.** Freeze today's debt in a baseline, block new debt, and pay the old
  debt down in planned steps. Gates only go up.
- **Strictness follows the layer.** `sim/`, `content/` and `run/` are pure, deterministic and
  cheap to test, so they get the highest bar. Drawing code gets smoke tests and a lower floor.
- **Fast feedback.** pre-commit under 5 s. The pre-push gate takes a few minutes, plus the
  beatability check when the rules changed, and nothing at all for a tree that already passed.
  Anything slower runs nightly or weekly.
- **Agent-friendly.** Most code here is written in Claude Code sessions. So the standards live
  in files an agent reads (CLAUDE.md, CONTRIBUTING.md) and in checks it can run. "Done" means
  "check.py passes", not "it looked fine".

## 3. Tools

| Concern | Tool | Gate? | Why this one |
|---|---|---|---|
| Python and dependencies | **uv**, with `uv.lock` committed and dev tools in `[dependency-groups]` | `uv sync --locked` in the gate and the nightly clean room | The nightly's fresh venv installs exactly what the lock says. It is fast, it still creates `.venv` so the existing run and test commands keep working, and it can make a second venv on the newest Python for the gate's second test leg |
| Formatting | **ruff format**, 110 columns | yes | One style and no review comments about style. 110 matches how the code is written today |
| Lint | **ruff check** (rules in 5.2) | yes | Replaces flake8, isort, pyupgrade, bandit and the useful part of pylint, in one fast binary |
| Types | **mypy**, gradual, per package | yes, phase by phase | Catches "None where an invariant promised a value". Per-module strictness suits a gradual rollout |
| Architecture | **import-linter** | yes | Turns the layer diagram in ARCHITECTURE.md and the no-pygame rule into checks |
| Tests | **pytest**, **pytest-cov**, markers per tier | yes | Already in use |
| Property tests | **Hypothesis** | yes (with the unit tests) | The sim is full of invariants (conservation, mass balance, layout rules). Today's tests check them over fixed seed lists. Hypothesis searches wider and shrinks a failure to a minimal case |
| Coverage of new code | **diff-cover** | yes, in the PR gate (against `main`) | The "clean as you code" gate: new and changed lines must be tested, however covered the old code is |
| Mutation testing | **mutmut** (in WSL2) or **cosmic-ray** (native Windows) on `sim/`, weekly | report only | Checks the tests would notice a wrong `<` or a dropped term. Coverage only says the line ran |
| Security | ruff `S` rules, **pip-audit**, a weekly outdated-dependency report | `S` yes, audit nightly | Flags vulnerable dependencies and risky calls. `pickle` is allowed in `run/saves.py` only, with the reason written down |
| Hooks | **pre-commit**, with a `pre-push` stage | locally | Formats and lints each commit, and runs the PR gate before each push, from one config file |
| One command | `tools/check.py` | it *is* the PR gate | Plain Python, no extra dependency. It runs the steps, caches passes by tree hash and prints a pass/fail table with timings. The nightly run uses the same script |
| Scheduled runs | **Claude scheduled tasks** (desktop app) that run `tools/nightly.py` | nightly, weekly | Managed in the same app as the development work. Runs appear in each task's Runs list, and Claude investigates a failure before reporting it. The always-on PC replaces a CI service |

Not adopted: SonarQube (section 4); pylint, black, isort, flake8 (ruff covers them); tox or nox
(uv plus `check.py` is enough, including the second Python version); a generated API docs site (this is
a game, not a library).

## 4. Should we use SonarQube?

**No, not now.** What it would add, and what covers it instead:

| SonarQube gives | Covered here by |
|---|---|
| Bug and code-smell rules for Python | ruff (B, PL, SIM, RUF, ...) and mypy: the same kinds of problem, found locally in seconds |
| Security hotspots | ruff `S` rules, pip-audit |
| Cognitive complexity | ruff C901 at 15, with the 12 current offenders on a debt list |
| Coverage on new code ("Clean as You Code") | diff-cover in every gate run |
| Duplication | Not measured today. Add pylint's `duplicate-code` check to the nightly run if review finds copy-paste |
| A quality gate on PRs | The local pre-push gate, optionally reported to GitHub as a commit status (7.6) |
| A hosted dashboard with history | Nothing hosted, only the nightly's dated run folders on this PC. This is the one real gap |

Why not adopt it anyway:

- It is one more account, config and place to look, for a project with one main developer.
- It analyses after a push. The tools above run before a commit, where fixes are cheapest.
- Its Python rules overlap heavily with ruff and mypy, so it would mostly report the same
  findings twice.
- It can't check what matters most here (beatability, determinism, save compatibility,
  layering). We have to write those checks ourselves either way.

Cost is not the objection. SonarQube Cloud is free for public repositories. Its free plan also
covers private projects up to 50k lines of code and 5 users, and we have about 10k. Self-hosted
SonarQube Server (Java, a database and a server to maintain) would be clear overkill.

**Revisit when** there are more than two regular contributors, we want trend history across
releases, or someone outside the project asks for a quality report. Adding it then is one
step in the nightly script (its scanner runs locally and uploads the results). The free SonarQube for IDE plugin can give a second opinion locally at any
time without changing the repo.

## 5. Code standards

These go into `CONTRIBUTING.md` (the rules, for people and agents) and `pyproject.toml` (the
checks).

### 5.1 General rules

- Python 3.11 is the floor (`requires-python`). The gate also tests the newest Python that
  pygame-ce ships wheels for.
- `ruff format` decides layout. Don't format by hand, and don't discuss style in review.
- **Names carry units:** `_gal`, `_gpm`, `_s`, `_px`, as `capacity_gal` and `setpoint_gpm`
  already do. A bare number in the sim is gallons, GPM or seconds, and its name says which.
- **All randomness comes from the run's `random.Random`.** Lint bans module-level `random.*`
  calls (TID251), so a run always replays from its seed.
- No `print` in `src/` (T20). Tools may print.
- Equipment dataclasses use `eq=False`. A test now checks this (6.4).
- `pickle.load` only in `run/saves.py`, and only on the game's own files (a `noqa` with that
  reason).
- New functions stay at complexity 15 or below. Above that, split them. A module over about 600
  lines is a candidate for splitting the next time it is touched (`scenes/play.py` is 1,042,
  `content/solver.py` 749). That is a guideline, not a gate.
- Comments say *why* and never restate the code. The comment above `PIPE_GAL`, which explains
  the bug that the old value caused, is the model.

### 5.2 Ruff

```toml
[tool.ruff]
line-length = 110
target-version = "py311"

[tool.ruff.lint]
select = [
    "E", "W", "F",   # pycodestyle, pyflakes
    "I",             # import order
    "B",             # likely bugs (bugbear)
    "UP",            # modern syntax for 3.11
    "SIM", "C4",     # simpler equivalents
    "RUF",           # ruff's own checks (stale noqa, ...)
    "C90",           # complexity
    "PL",            # pylint's useful subset
    "S",             # security (bandit)
    "T20",           # no print
    "PT",            # pytest style
    "TID",           # banned APIs
]
ignore = [
    "E501",                           # the formatter owns line length
    "PLR2004",                        # magic numbers: tuning constants are the game
    "PLR0911", "PLR0912", "PLR0915",  # already covered by C901
    "PLR0913", "PLR0917",             # draw functions take many arguments
    "PLC0415",                        # 30 local imports today; review case by case in Phase 2
    "PT018",                          # `assert a and b` reads fine in these tests
    "S311",                           # random.Random is for gameplay, not cryptography
    "B905",                           # zip(strict=...): turned on for sim/ in Phase 2
]

[tool.ruff.lint.mccabe]
max-complexity = 15

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101", "S301", "T20"]
"tools/**" = ["T20"]
"src/goop_sim/scenes/**" = ["PLW0603"]   # relayout() rebinds the module-level layout on resize
"src/goop_sim/run/saves.py" = ["S301"]   # loads only the game's own save files

[tool.ruff.lint.flake8-tidy-imports.banned-api]
"random.random".msg = "Use the run's seeded random.Random so runs replay"
"random.choice".msg = "Use the run's seeded random.Random so runs replay"
# ... the same for randint, randrange, choices, shuffle, sample, uniform, gauss, seed
```

Starting point: after `ruff check --fix` and the formatter, about 46 findings need a person. Each
of the 12 complex functions gets `# noqa: C901` and an entry in the debt list in CONTRIBUTING.md,
so only *new* complex functions fail. B905 (`zip()` without `strict=`) starts off because each of
its 49 call sites needs a decision. It goes on for `sim/` in Phase 2, since a silent length
mismatch in a stream calculation is a real class of bug.

### 5.3 Types

Phase 2 adds mypy in steps:

1. `sim/` with `check_untyped_defs`. Fix what it finds, mostly by narrowing an `Optional` with
   an `assert` or a guard that states the invariant.
2. `content/` and `run/`, the same way.
3. The whole package at that level, `ui/` and `scenes/` included (pygame-ce ships type hints).
4. `disallow_untyped_defs` for `sim/`, `content/` and `run/`, so every function in the core is
   annotated.

```toml
[tool.mypy]
python_version = "3.11"
files = ["src/goop_sim/sim"]   # widened step by step: content, run, then the whole package
check_untyped_defs = true
warn_unused_ignores = true
warn_redundant_casts = true
enable_error_code = ["ignore-without-code", "redundant-expr", "truthy-bool"]

[[tool.mypy.overrides]]        # end of Phase 2
module = ["goop_sim.sim.*", "goop_sim.content.*", "goop_sim.run.*"]
disallow_untyped_defs = true
disallow_incomplete_defs = true
```

A `# type: ignore[code]` must name the error code and give a reason.

### 5.4 Architecture

Both contracts were checked against today's code and pass. They replace the prose rule in
CLAUDE.md with a check.

```toml
[tool.importlinter]
root_package = "goop_sim"
include_external_packages = true

[[tool.importlinter.contracts]]
name = "Layers only import downward"
type = "layers"
layers = [
    "goop_sim.main",
    "goop_sim.game",
    "goop_sim.scenes",
    "goop_sim.ui",
    "goop_sim.run",
    "goop_sim.content",
    "goop_sim.sim",
]

[[tool.importlinter.contracts]]
name = "The game core never imports pygame"
type = "forbidden"
source_modules = ["goop_sim.sim", "goop_sim.content", "goop_sim.run"]
forbidden_modules = ["pygame"]
```

### 5.5 Rules that become checks

| Rule (today it is prose) | Check |
|---|---|
| `sim/`, `content/`, `run/` never import pygame | import-linter forbidden contract |
| Layers import downward | import-linter layers contract |
| Equipment uses `eq=False` | test: every `Equipment` subclass compares by identity and is hashable |
| Bump `SAVE_VERSION` when what a RunState holds changes | save-shape fingerprint test (6.4) |
| Every dealt contract is beatable | the cornerstone sample in every gate run; the full 300-run check in the gate whenever the rules changed; 300 new seeds every night in the clean room; the 500 fixed seeds weekly and at release (section 7) |
| A run replays from its seed | banned `random.*` and a determinism test |
| Mass balance closes | the existing test, widened with Hypothesis |
| The docs describe the code | docs drift test (6.4) |

## 6. Tests and coverage

### 6.1 Coverage targets

All targets are **branch coverage**: a line with an `if` counts only when both ways have run. The
beatability test runs in worker processes, so coverage is collected from those processes too. This
was tested today, and the numbers below include them.

| Scope | Today | Gate from Phase 1 | Target (end of Phase 3) |
|---|---|---|---|
| `sim/` | 97% | 95% | 97% |
| `content/` | 95% | 92% | 95% |
| `run/` | 93% | 90% | 93% |
| `ui/` | 79% | 75% | 80% |
| `scenes/`, `game.py`, `prefs.py` | 70% / 78% | 65% | 75% |
| **Total** | **83%** | **82%** | **88%** |
| Lines changed by a PR (diff-cover) | n/a | 80% | 85% |

Why these numbers:

- **Per layer, not one number.** An 83% total hides that the core is at 95% or more and the
  UI at 70%. With a single global gate, core coverage could slide while easy UI tests hold the
  number up, or the reverse.
- **Gates sit 1-5 points under today.** Normal changes don't break the build. A PR that
  deletes tests or adds a lot of untested code does.
- **Not 100%.** The last few percent of drawing code costs the most and proves the least. A 100%
  rule also breeds `pragma: no cover` and tests that assert nothing.
- **Diff coverage** is the number a PR author controls. Old code doesn't block new work, and new
  code can't go untested.
- **Ratchet.** When a layer has stayed 3 or more points above its gate for a release, raise the
  gate. Never lower a gate to make a PR pass.

Allowed exclusions are `if TYPE_CHECKING:`, `raise NotImplementedError`, `if __name__ == ...` and
`@overload`. Any other `# pragma: no cover` must give its reason in the same comment.

```toml
[tool.coverage.run]
branch = true
source = ["goop_sim"]
concurrency = ["multiprocessing"]   # the beatability workers
parallel = true
omit = ["src/goop_sim/__main__.py"]

[tool.coverage.report]
fail_under = 82
skip_empty = true
show_missing = true
exclude_also = ["if TYPE_CHECKING:", "raise NotImplementedError", "if __name__ == .__main__.:", "@overload"]
```

`tools/check.py` applies the per-layer gates with
`coverage report --include="src/goop_sim/sim/*" --fail-under=95`, and so on for each layer.

### 6.2 Coverage is not the goal

Coverage says a line ran, not that any test would notice it being wrong. Two things fill that gap:

- **Mutation testing** (weekly; mutmut in WSL2 or cosmic-ray natively): first `sim/`, then `content/solver.py`. It makes small
  changes to the code (`<` to `<=`, a dropped term) and checks that some test fails. The target is
  80% of mutants caught in `sim/`. It is a report, not a gate: each mutant no test catches
  becomes a test to write.
- **Property tests** (Hypothesis): `Stream.take`, `scaled` and `add` conserve totals. Every
  generated reaction conserves gallons. Random small plants balance: in = out + holdup + spills.
  `tidy` keeps forward pipes pointing right, outlets last and no overlaps. Several of these exist
  today as loops over fixed seeds (60 chemistries, 40 tangles). Hypothesis replaces those loops,
  searches further and shrinks any failure to the smallest plant that shows it. The gate runs 100
  examples per property with a fixed seed, so it can't flake. Nightly runs 1,000 random ones.

### 6.3 Test tiers

| Tier | Marker | Examples | When it runs |
|---|---|---|---|
| Unit and integration | (none) | streams, reactions, store, contracts, solver build/verify, save round trips | every gate run |
| Property | `property` | conservation, mass balance, layout invariants | every gate run (100 examples), nightly (1,000) |
| UI, headless | `ui` | `test_menus`, `test_play_edit`, `test_display` | every gate run |
| Cornerstone | `beat` | `test_beatability` at 16 runs x 6 contracts | every gate run; 300 runs when the rules changed (7.3); schedules in 7.4 |
| End to end | `e2e` | launch smoke, scripted playthrough, save and load across a restart | every gate run (Windows, the players' platform) |
| Slow | `slow` | balance targets, performance budget | nightly |

`pytest` runs everything except `slow` by default. `--strict-markers` makes a mistyped marker an
error. `tests/conftest.py` sets `SDL_VIDEODRIVER=dummy` once, instead of three test files each
setting it, so no test ever opens a window.

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
addopts = ["--strict-markers", "-m", "not slow"]
markers = [
    "property: Hypothesis property tests",
    "ui: headless scene tests (SDL dummy driver)",
    "beat: the beatability cornerstone",
    "e2e: whole-game tests through the real Game",
    "slow: nightly only",
]
```

### 6.4 New tests to write

1. **Launch smoke.** Add a `--frames N` flag to `main.py` (quit after N frames). The gate runs
   `python -m goop_sim --new --seed 1 --windowed --frames 300` with the dummy video driver and
   expects exit code 0. It runs once from source and once from the built wheel installed in a
   clean venv. This covers what no unit test sees: `main.py` (0% today), packaging and startup.
2. **Scripted playthrough (E2E).** `tests/e2e/test_playthrough.py` drives the real `Game` with
   synthetic events: NEW GAME with a seed, a plant built from the solver's plan, RUN at 16x until
   the contract is met, the store (buy the NEEDED offer), the next contract, save to slot 1, main
   menu, LOAD, and the run must be identical. The first version builds the plant through the run
   API. A later version uses a bot that places units and pipes through the editor itself, proving
   the UI can build what the solver designs.
3. **Save compatibility fixtures.** Commit one save file per `SAVE_VERSION` in
   `tests/fixtures/saves/`. The current one must load and resume deterministically. Older ones
   must show INCOMPATIBLE and never raise.
4. **Save-shape guard.** A test fingerprints what a RunState holds (the classes and attribute
   names through the object graph) and stores the fingerprint per `SAVE_VERSION`. If the shape
   changes without a version bump, the test fails and says to bump it. This turns the bold rule
   in ARCHITECTURE.md into a check.
5. **`eq=False` guard.** Every `Equipment` subclass compares by identity and is hashable.
6. **Determinism.** The same seed and the same actions give the same state hash after N steps, on
   one platform. (Floats can differ in the last bit across platforms, so there is no
   cross-platform comparison.)
7. **Draw every unit in every state.** One headless test draws each equipment type (empty,
   running, spilling, selected, overloaded) at two UI scales. It is cheap, it raises
   `ui/widgets.py` from 61%, and it catches crashes in draw branches players rarely see.
8. **Performance budget** (nightly, a warning at first). Time `Network.step` on a 21-unit plant
   and `PlayScene.draw` at 1920x1080. This PC is faster than most players' machines, so the
   budget is not this PC's own timings. It is a share of a 60 fps frame (16.7 ms) that leaves
   room for a machine several times slower. It becomes a gate once its numbers are stable.
9. **Balance targets** (nightly). Check `tools/economy_sim.py` against the target bands in
   BALANCE.md. If a result is out of band, the nightly run fails and attaches the report.
10. **Docs drift.** Every module in `src/goop_sim/` must be named in ARCHITECTURE.md, and every
    relative link in `docs/` must resolve. It is cheap.

## 7. The pipeline

Everything runs on the development PC: a Ryzen 7 5800X (8 cores, 16 threads) with 32 GB RAM,
running Windows 11, always on and plugged in. **No GitHub Actions**, so nothing is spent on runner
minutes. GitHub hosts the code, the PRs and the releases, nothing else.

```
 edit --> pre-commit ----> pre-push: the PR gate ---------------> PR + review --> merge to main
          (seconds)        tools/check.py, a few minutes                                |
          ruff --fix       lint, format, layers, mypy                                   v
          ruff format      tests + coverage gates (Python 3.11)       Claude scheduled tasks:   
          file hygiene     tests again on the newest Python           03:00 nightly  tools/nightly.py:
                           diff-cover against main                           clean checkout of origin/main,
                           launch smoke, playthrough, wheel smoke            fresh venv from uv.lock, the
                           + beatability 300x8 if the rules changed          whole gate, beat 300x8 on new
                           (instant when this tree already passed)           seeds, balance, property x1000,
                                                                             perf, pip-audit
                                                                      Sunday  + mutation testing, beat 500
                                                                              report, outdated dependencies
                                                                      tools/release.py vX.Y.Z: release
```

### 7.1 Every commit

- Run `pre-commit install` once. It installs both hooks (commit and push) from one config file.
  Each commit gets ruff fix, ruff format and file hygiene checks (trailing whitespace, final
  newline, TOML/YAML syntax, merge-conflict markers, files over 1 MB). Under 5 s.
- Optional: a Claude Code hook that runs `ruff format` and `ruff check --fix` on each Python file
  Claude edits, so agent edits stay clean as they happen.

### 7.2 Every push: the PR gate

The pre-push hook runs `uv run python tools/check.py --gate`. If a step fails, the push is
refused, and the summary table names the step and the command that reproduces it. Cheap steps run
first, so most failures show up within seconds.

| Step | What it runs | Time on this PC |
|---|---|---|
| lint | ruff check, ruff format --check, import-linter, `uv lock --check` | seconds |
| types | mypy (advisory until Phase 2) | seconds |
| tests | pytest with branch coverage on the newest Python pygame-ce supports (`.venv-newest`, made by the gate), then the per-layer gates. The launch smoke and, later, the playthrough are tests marked `e2e` | about 50 s |
| diff | diff-cover against `main`, 80% of changed lines | seconds |
| floor | the tests again, without coverage, on Python 3.11 (`.venv`) | about 45 s |
| e2e | `uv build`, install the wheel with the locked dependencies in a fresh venv, launch it with `--frames` | about 10 s |
| rules | `tools/beatability.py --runs 300`, only when the rules changed (7.3) | about 10 min (606 s measured on 2026-11-29, with another test run sharing the CPU) |

As built (2026-11-30): coverage moved to the newest Python because coverage.py on 3.11 traces
every line through `sys.settrace`, which made the suite take 116-190 s; on 3.15 it uses
`sys.monitoring` and took 49 s, against 45 s with no coverage at all. The numbers agree within half
a point. The plain run then covers 3.11, the floor in `requires-python`.

That is about 3-4 minutes per push, plus the rules step when it runs. Three details keep it from
getting in the way:

- **Pass cache.** When every step passes, `check.py` records the tree hash of the pushed commit
  (`git rev-parse HEAD^{tree}`) under `.git/goop-check/`. Pushing the same tree again (a re-push,
  a rebased branch with the same content, a new branch name) costs nothing.
- **What passes is what is pushed.** As a hook, the gate refuses to run while tracked files under
  `src/`, `tests/`, `tools/`, `pyproject.toml` or `uv.lock` have uncommitted changes. That way it
  never tests a working tree that differs from the commit. Run by hand without `--gate`,
  `check.py` checks the working tree for quick feedback and records nothing.
- **Work-in-progress pushes.** `git push --no-verify` skips the gate when you back up an unfinished
  branch. A branch must not be merged into `main` without a passing gate: `check.py` prints its
  summary table as Markdown for the PR description, and review checks that the table is for the
  PR's last commit.

Claude follows the same rule: its definition of done is a passing gate, and a push it makes runs
the hook like any other. When the last nightly failed, `check.py` prints that first (7.4).

### 7.3 Changing the rules needs the full proof

The gate decides by itself whether the rules changed. It compares the git tree hashes of
`src/goop_sim/sim`, `src/goop_sim/content`, `src/goop_sim/run/contract.py` and
`src/goop_sim/run/state.py` in the pushed commit with the hashes from the last passing rules check.
If any differs, it runs `tools/beatability.py --runs 300` (300 runs x 8 contracts) and fails if any
contract isn't beaten. If none differs, it skips the step. So the check runs once per real change
to chemistry, contracts, equipment, the store or the reactor model. It doesn't run on every push,
and never on a branch that only touched the UI.

This is exactly the report CLAUDE.md already asks for after such changes. It used to depend on
someone remembering; now only `--no-verify` can skip it. Paste the report's per-contract table into
the PR. Phase 1 makes `tools/beatability.py` exit non-zero when a contract fails, because today it
only prints the failure.

### 7.4 Scheduled runs: Claude scheduled tasks

Two scheduled tasks in the Claude desktop app start the runs, so you can see, pause, edit and
re-run them in the app's scheduled-tasks list, next to your conversations. The work itself lives
in `tools/nightly.py`, a plain script. Claude starts it, reads the result, and investigates a
failure before reporting. The script doesn't need Claude, so you can also run it by hand.

| Task | Schedule (cron, local time) | Runs |
|---|---|---|
| `goop-nightly` ("goop_sim nightly") | `0 3 * * 1-6`: 03:00, Monday to Saturday | `uv run --no-project python tools/nightly.py` |
| `goop-weekly` ("goop_sim weekly") | `0 3 * * 0`: 03:00, Sunday | `uv run --no-project python tools/nightly.py --weekly`, the nightly plus the weekly extras |

How these tasks behave, and what that means here:

- **Each run is a new Claude Code session** in the repo folder. It appears in the task's Runs list
  with a one-line summary, and that list is the history you can see in the app. You can also ask
  Claude in any conversation how the last runs went; it can read the Runs list.
- **Tasks run while the Claude app is open.** A run that falls due while the app is closed starts
  at the next launch, so keep the app open on the always-on PC. Recurring tasks start a few minutes
  after the hour, because the app spreads out load.
- **Runs use your Claude usage**, like any session. The script does the work, so a quiet night is
  a short session: start a command, wait, read a summary. A failure costs more, because Claude
  investigates it.
- **Nobody is there at 03:00 to answer a permission prompt.** Phase 1 adds the commands the tasks
  need to the allow list in the project's `.claude/settings.json` (`uv run python
  tools/nightly.py`, `uv run python tools/beatability.py --seed`, `git fetch`, `git log`), so an
  unattended run never stalls waiting for approval.
- **A run reports a failed check as a successful session** whose summary starts with FAIL. "Failed"
  in the Runs list means the session itself broke.

Each run starts with no memory, so a task's prompt has to say everything. The nightly prompt:

```text
Run the goop_sim nightly checks in C:\Users\Callen\goop_sim. You are running unattended: never
edit, commit, push or delete anything in the repository.

1. Run `uv run --no-project python tools/nightly.py` in the background and wait for it to finish (up to about
   30 minutes; don't poll). It prints the path of the run's summary.md.
2. If it reports that origin/main hasn't changed since the last run, end with
   "SKIPPED: main unchanged".
3. Read summary.md. If every step passed, end with "PASS <commit>" and the step times.
4. If a step failed, find out why without changing any code. Read that step's log. For a
   beatability failure, replay the seed with `uv run python tools/beatability.py --seed N`.
   Write diagnosis.md next to summary.md: the failing step, the seed or test, the likely cause
   with file:line, and the command that reproduces it.
5. End with one line: PASS, SKIPPED, or FAIL: <step> (<seed or test>), then the path of
   summary.md.
```

The weekly prompt is the same with `--weekly`, and its summary also lists the outdated
dependencies.

**Nightly**, on days `origin/main` moved (about 20-30 min, at full load on all 16 threads while
nobody is using the PC):

1. **Clean room.** `git fetch`, then a fresh checkout of `origin/main` in a temporary worktree
   outside the repo, with a fresh venv built from `uv.lock` (seconds, from uv's cache). This
   replaces the "clean machine" a CI service would give. Anything that passes only because of your
   working copy fails here: an untracked file, an uncommitted change, a package installed in
   `.venv` but missing from the lock.
2. **The whole gate** in that checkout, every step from 7.2.
3. **Beatability 300x8 on new seeds.** Each night starts where the last one stopped (seed 0 = the
   night's number x 300). Every night tests 300 runs nobody has tried yet, about 9,000 a month, and
   a failure reports the seed to replay with `tools/beatability.py --seed N`.
4. The economy sim against BALANCE.md's targets, Hypothesis with 1,000 random examples, the
   performance budget, and `pip-audit` (known vulnerabilities in the locked dependencies).
5. **Results** go to `%LOCALAPPDATA%\goop_sim_ci\runs\<date>\`: `summary.md`, the logs, the
   coverage HTML and the beatability report. The last 30 runs are kept, and `latest.md` points to
   the newest.
6. **On failure:** the run's summary in the task's Runs list starts with FAIL, and
   `diagnosis.md` sits next to `summary.md`. The next `check.py` run, by you or Claude, also
   starts with "last nightly FAILED on <date>: <step>, seed <N>". An optional Claude Code SessionStart hook shows `latest.md` at the start of every
   session, so a red nightly is the first thing the next session sees.

**Weekly** (the `goop-weekly` task on Sunday, running the same script with `--weekly`), on top of
the nightly:

- **Mutation testing** on `sim/`. mutmut doesn't run on native Windows, so either run it in WSL2
  (Windows 11 Home supports it) or use cosmic-ray, which runs natively. Pick one after a trial in
  Phase 3.
- **The 500-run beatability report** on the fixed seeds 0-499, which is the table in
  BEATABILITY.md, so it stays fresh.
- **Outdated dependencies** (`uv tree --outdated`). This replaces Dependabot: the report lists
  what could be upgraded, and you upgrade in a normal PR with `uv lock --upgrade-package`, behind
  the gate like any other change.

### 7.5 Release

`uv run python tools/release.py X.Y.Z`, run on a clean, up-to-date `main`:

1. Checks that `pyproject.toml` says `X.Y.Z` and that CHANGELOG.md has a section for it (both
   change in the PR before the release).
2. Runs the nightly suite in the clean room, plus the 500-run beatability check.
3. Builds the wheel (and, in Phase 4, a Windows build with PyInstaller), installs it in a fresh venv
   and runs the launch smoke from it.
4. Asks before it tags `vX.Y.Z` and pushes the tag.
5. Creates the GitHub Release with that CHANGELOG section as its notes and the built files
   attached, using the GitHub CLI (`gh release create`) if it is installed. Otherwise it prints
   the steps to do it in the browser.

### 7.6 Merge rules

The repository owner sets these in the GitHub settings:

- `main` is protected: merging needs a PR, merges are squash only, and there are no direct pushes,
  the owner's included.
- No required status checks, because GitHub never sees a check run. The PR description carries
  the gate's summary table instead (7.2).
- Optional, if you want GitHub itself to block a merge without a passing gate: `check.py --report`
  posts a `local-gate` commit status for the pushed commit with `gh api`, and branch protection
  requires `local-gate`. This needs the GitHub CLI and a login on this PC, so it is off by default.

### 7.7 What running everything on one PC gives up

| Lost | Covered by |
|---|---|
| A different machine running the checks | the nightly clean room (7.4): fresh checkout, fresh venv from the lock. It can't catch something only this PC's Windows setup provides, such as a font or a DLL. A friend's PC or a fresh Windows user account is the test for that, before a release |
| Linux and macOS | nothing by default. The game ships for Windows, and `sim/`, `content/` and `run/` are pure Python. Optional: run the nightly tests in WSL2 too, where mutation testing may run anyway |
| Checks while the PC or the Claude app is off | a missed run starts when the app next opens |
| GitHub showing check results on PRs | the gate's table in the PR; optionally the `local-gate` status (7.6) |
| A record of runs off this PC | the run folders exist only here. Back up `%LOCALAPPDATA%\goop_sim_ci` with the rest of the PC if the history matters |

What it gains: no CI configuration or runner minutes at all; results in minutes on 16 threads (a
2-4 core hosted runner takes several times as long); the full 300-run proof on every rules change;
and 300 fresh seeds every night instead of a sample.

Before relying on unattended runs, look at the PC's memory commit. On 2026-11-29, Windows showed
32.1 GB of its 37 GB commit limit in use (RAM plus page file), even though the beatability workers
held only about 2 GB of it. If the limit is reached, a long night run fails with out-of-memory
errors. Task Manager's Details tab, with the "Commit size" column, shows which processes hold the
commitment.

Measured 2026-11-30 at 12:30, with nothing heavy running: 28.2 GB of a 34.7 GB limit, 13.8 GB of RAM
available. The page file is already managed by Windows (2 GB now; it had grown to about 5 GB
during the 2026-11-29 run, which is why the limit read 37 GB then), so Windows grows it when the
commit nears the limit. About 20 GB is ordinary desktop apps, open for 8 days: Firefox 4.6 GB (20
processes), the Claude app and its three Claude Code sessions 3.8 GB, Spotify 1.6 GB, Steam
1.3 GB, Discord 1.1 GB, Opera 1.0 GB, Edge WebView2 0.7 GB, Explorer 0.6 GB, Snipping Tool 0.4 GB.
The kernel holds about 3 GB (1.1 GB of it non-paged pool, high after 11 days of uptime) and shared
memory the rest. WSL and Docker were stopped. A 300-run beatability check adds about 2 GB. So the
nightly fits, but with about 6 GB of headroom before the page file has to grow. `nightly.py`
records the commit at the start of each run and flags it under 4 GB free. Closing the apps that
aren't needed overnight frees about 10 GB, and a restart clears the kernel pool.

The same afternoon two 300-run checks ran at once (the gate's and another session's) and the
commit reached 34.4 of 34.7 GB; Windows grew the page file by 1 GB in time. Each worker's
`_STEADY_CACHE` in `content/solver.py` holds up to 200,000 entries, about 170 MB, so a warmed-up
16-worker check holds about 3 GB. Two at once is the realistic way to hit the limit. A fixed page
file minimum (for example 16 GB, set by the owner in System > About > Advanced system settings >
Performance > Virtual memory) raises the limit to about 48 GB up front instead of growing it under
pressure, at the cost of 16 GB of disk.

### 7.8 Cost

GitHub: nothing. There are no workflows, so no Actions minutes are used, and the repository can
be public or private. The PC: about half an hour of full load per night, more on Sundays. Claude:
one short scheduled session a night, longer when it has a failure to diagnose. If usage gets
tight, the nightly task can be paused in the app, and the script still runs by hand.

Sketch of the hook config (`pre-commit autoupdate` sets the current versions):

```yaml
# .pre-commit-config.yaml
default_install_hook_types: [pre-commit, pre-push]
default_stages: [pre-commit]
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.17.6
    hooks:
      - id: ruff-check
        args: [--fix]
      - id: ruff-format
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v6.0.0
    hooks:
      - id: trailing-whitespace
      - id: end-of-file-fixer
      - id: check-toml
      - id: check-yaml
      - id: check-merge-conflict
      - id: check-added-large-files
        args: [--maxkb=1024]
  - repo: local
    hooks:
      - id: pr-gate
        name: PR gate (tools/check.py)
        entry: uv run python tools/check.py --gate
        language: system
        pass_filenames: false
        always_run: true
        stages: [pre-push]
```

Outline of `tools/nightly.py`:

```python
"""The scheduled runs, on this PC.

    uv run python tools/nightly.py             nightly: skipped if origin/main hasn't moved
    uv run python tools/nightly.py --weekly    nightly + mutation testing, beat 500 report, outdated deps
    uv run python tools/nightly.py --force     run even if nothing changed

Started by the Claude scheduled tasks goop-nightly and goop-weekly (section 7.4); runs fine by hand.
"""

HOME = Path(os.environ["LOCALAPPDATA"]) / "goop_sim_ci"  # runs/<date>/, latest.md, state.json, the worktree
KEEP_RUNS = 30

# 1. git fetch; compare origin/main with state.json's last commit; exit if unchanged (unless --force/--weekly)
# 2. git worktree add --detach HOME/work origin/main; UV_PROJECT_ENVIRONMENT=HOME/work/.venv uv sync --locked
# 3. in HOME/work: check.py --gate --no-cache (every step, the rules step forced on)
# 4. beatability.py --runs 300 --seed0 <night number * 300>; economy_sim vs BALANCE targets;
#    pytest -m "slow or property" with HYPOTHESIS_PROFILE=nightly; pip-audit
# 5. --weekly: mutation testing on sim/; beatability.py --runs 500 --seed0 0; uv tree --outdated
# 6. write runs/<date>/summary.md + logs, update latest.md and state.json, prune to KEEP_RUNS
# 7. print the path of summary.md last; exit non-zero if a step failed; remove the worktree either way
```

## 8. Documentation

### 8.1 One job per document

| Document | Its job | Update it when |
|---|---|---|
| `README.md` | what the game is; install, run, play | a player-visible change lands |
| `CONTRIBUTING.md` (new) | the standards in this plan, the commands, the definition of done, the debt list | a standard changes |
| `CLAUDE.md` | the short entry point for agents: what to read first, the commands, the rules. It points to CONTRIBUTING.md instead of repeating it | a command or rule changes |
| `CHANGELOG.md` (new) | player-visible changes per version, in Keep a Changelog format | a PR changes something players see |
| `docs/README.md` (new) | a one-screen index of everything below | a doc is added |
| `docs/DESIGN.md` | what the game should be and why; open design questions | a design question is answered |
| `docs/ARCHITECTURE.md` | where code lives, the layers, how to extend | the structure changes (the drift test checks it) |
| `docs/decisions/NNNN-title.md` (new) | one technical decision each: context, decision, consequences | never edited once accepted; a new record supersedes it |
| `docs/BEATABILITY.md`, `BALANCE.md`, `MARKET.md` | proofs and tuning reports | the report is re-run (the weekly run refreshes the beatability table) |
| `docs/SUMMARY.md` | a narrative overview of November's work | It overlaps ARCHITECTURE.md and the session logs. Either keep it as a dated snapshot or move its reasoning into decision records |
| `docs/plans/` | proposals, each with a status line (proposed, approved, in progress, done, superseded) | the work moves on |
| `docs/sessions/` | the working journal, one file per session | every session |

### 8.2 Decision records

Each record is short:

```markdown
# 0003. Every placed pipe holds the same volume

Status: accepted (2026-11-29)

## Context
Holdup used to scale with pipe length (0.18 gal/px). Long pipes on slow branches took minutes
to fill, and moving a unit changed what its pipes held, which emptied them.

## Decision
Every placed pipe holds PIPE_GAL = 6 gal, whatever its length.

## Consequences
Layout no longer changes the process. Pipe length no longer means anything physically.
```

Write these first, after the fact. The decisions are already made, and their reasoning is
scattered through the session logs, where it will get lost: pickle for saves; fixed `PIPE_GAL`;
the level solver as the beatability proof; level-controlled tanks; no SDL `SCALED` mode;
volume-conserving stoichiometry; and this quality plan.

### 8.3 Docstrings and comments

- Every module starts with a docstring of one or two sentences: what it is responsible for, and
  what it must not do (for example "no pygame here", as `run/saves.py` already says).
- Public classes and functions in `sim/`, `content/` and `run/` get a docstring that says what
  they do and why, with units. Types go in annotations, not docstrings. Phase 2 enforces this with
  ruff's `D100`-`D103` for those packages only. Use `Args:` and `Returns:` sections only when the
  names alone aren't clear.
- The existing style is good and stays: prose docstrings that explain behaviour, and comments
  that record why a value is what it is.

### 8.4 Docs as code

- Docs change in the same PR as the code they describe (a PR template checkbox).
- The drift test (6.4, item 10) catches modules missing from ARCHITECTURE.md and broken links.
- Session logs stay summaries, not transcripts.

## 9. Process

### 9.1 Branches and commits

- Branches are short-lived, start from `main` and cover one topic. PRs are squash-merged.
- Keep PRs small enough to review in one sitting. About 400 changed lines of non-test code is a
  good ceiling, not a rule. (`saves-and-title` holds several features and 31 changed files.)
- Commit messages stay as they are now: an imperative summary line and a body that says why.

### 9.2 PR template

`.github/pull_request_template.md`:

```markdown
## What and why

## How it was tested

## Gate
<!-- paste the summary table `tools/check.py --gate` printed for the last commit -->

## Checklist
- [ ] The gate passed on the last commit (table above)
- [ ] New behaviour has tests; changed lines are covered
- [ ] Changes chemistry, contracts, equipment, the store or the reactor model: the gate ran the 300-run beatability check (its table is pasted below)
- [ ] Changes what a RunState holds: `SAVE_VERSION` bumped, fixture added
- [ ] Docs updated (ARCHITECTURE for structure, DESIGN for decisions, CHANGELOG for players, a decision record for a big technical choice)
- [ ] UI change: screenshot attached
```

### 9.3 Review

- Every PR is reviewed before merge, even with one developer: self-review the diff on GitHub, and
  run a Claude Code `/code-review` pass for correctness. The gate is the floor, not the review.
- Reviewers check the invariants (does this need beatability, a `SAVE_VERSION` bump, a doc
  update?), that the tests would fail if the change were wrong, that names carry units, and that
  complexity stays in bounds.

### 9.4 Definition of done

1. The local gate (`tools/check.py --gate`) passed on the last commit, and its table is in the PR.
2. New behaviour has tests, and the changed lines meet the diff-coverage gate.
3. If it changes the rules, the gate's 300-run beatability check passed and its numbers are in
   the PR.
4. If what a RunState holds changed, `SAVE_VERSION` is bumped and a fixture is added.
5. The docs are updated: ARCHITECTURE, DESIGN, CHANGELOG, or a decision record, as they apply.
6. A UI change has a screenshot in the PR.
7. The session log is written (Claude sessions).

## 10. Rollout

**Phase 0, before anything else:** merge `saves-and-title`. Phase 1's formatting commit touches
30 files, so it must land on a quiet `main`.

**Phase 1: foundation (one session)**
- `pyproject.toml`: the dev dependency group and the ruff, coverage, pytest-marker and
  import-linter config. Commit `uv.lock`.
- One commit with `ruff check --fix` and `ruff format`, listed in `.git-blame-ignore-revs` so
  blame skips it. Fix the 2 unused variables and the remaining manual findings. Add `noqa: C901`
  and a debt-list entry for each of the 12 complex functions.
- Add `.pre-commit-config.yaml` with the commit hooks and the pre-push gate (run
  `pre-commit autoupdate` for current hook versions), and `.gitattributes` for line endings.
- Add `tools/check.py` with every step in 7.2: the coverage gates at their Phase 1 numbers, the
  `.venv-newest` leg, the pass cache, the clean-tree rule, rules detection, and the Markdown
  summary. Make `tools/beatability.py` exit non-zero when a contract fails.
- Add `main.py --frames` and the launch smoke test. Set the dummy video driver once in conftest.
- Add `tools/nightly.py` with the clean room and the whole gate (steps 1, 2, 5 and 6 of 7.4).
  Create the `goop-nightly` Claude scheduled task with the prompt in 7.4, allow its commands in
  `.claude/settings.json`, and test it once with "Run now".
- Write `CONTRIBUTING.md` (sections 5 and 9) and the PR template, and point CLAUDE.md at both.
- The owner turns on branch protection (PR required, squash only, no direct pushes).
- *Done when* `check.py --gate` passes on `main`, a push that adds an unused import or a pygame
  import in `sim/` is refused, a second push of the same tree is instant, and the first nightly
  is green.

**Phase 1 progress (2026-11-30, branch `quality-phase1`, nothing committed yet)**

Built and run on the worktree:
- `pyproject.toml`: a `[dependency-groups] dev` group (pytest, pytest-cov, ruff, mypy, import-linter,
  diff-cover, pre-commit) replaces the `dev` extra, plus the ruff, mypy (`sim/` only), import-linter,
  coverage and pytest-marker config from sections 5 and 6. `uv.lock` and `.python-version` (3.11).
- `tools/check.py` with every step, the pass cache, the clean-tree rule, a check that the pushed
  commit is the checked-out one, rules detection, the nightly-failure banner and the Markdown table.
- `tools/beatability.py` exits 1 when any run gets stuck.
- `main.py --frames N` and `tests/test_launch.py` (marker `e2e`).
- `tools/nightly.py`: clean room, the whole gate, 300 new seeds, run folders, `latest.md`,
  `state.json`, a lock against two runs at once, and the memory commit at the start.
- `.pre-commit-config.yaml`, `.gitattributes`, `.gitignore` entries, `CONTRIBUTING.md`, the PR
  template, and pointers in CLAUDE.md and ARCHITECTURE.md.
- Tried: every gate step on the worktree, the 300-run rules step (300/300), the nightly end to end
  in `--quick` mode on a snapshot commit, and a probe file proving the pygame contract, F401 and
  the `random.*` ban fire. Results are in docs/sessions/2026-11-30-code-quality.md.

Changed from the plan while building:
- Coverage runs on the newest Python and the plain run on 3.11 (see 7.2), so the `newest` step is now
  `floor`.
- The ruff hooks are local hooks that run the ruff pinned in `uv.lock`, not `ruff-pre-commit`, so
  there is one ruff version for the hooks and the gate.
- The launch smoke runs 120 frames (2 s), not 300. `patch = ["subprocess"]` in the coverage config
  measures the game process the test starts, so `main.py` and the start of `game.py` now count.
- The `e2e` step is the wheel smoke. The launch smoke from source is a test in the `tests` step.
- `--frames` is a small `Game` subclass in `main.py`, so `game.py`, which `saves-and-title`
  rewrites, is untouched.
- The nightly already runs 300 new seeds a night (planned for Phase 2); it was a few lines.
- `nightly.py --quick` runs the whole flow with 24 beatability runs and records nothing (no
  `state.json`, `latest.md`, rules pass or tree pass), for trying changes to the nightly itself.
- `nightly.py` is standard library only and starts with `uv run --no-project`, so it doesn't touch
  the main checkout's `.venv`; it takes a lock so a "Run now" can't overlap the scheduled run.
- uv 0.13.9 on Windows reports an error after installing Python 3.15 (it can't make its
  `cpython-3.15` link) although the interpreter works. `check.py` finds it with `uv python find`
  and passes the path to `uv sync`.

Waits for Phase 0 (`saves-and-title` on `main`):
- Rebase `quality-phase1` onto `main`. `main.py` will conflict, since both branches add argparse:
  keep `--seed`, `--new` and `--windowed`, add `--frames`, and have the smoke tests launch with
  `--new --seed 1 --windowed`. `tests/conftest.py` arrives with `saves-and-title`; set the dummy
  video driver there then.
- The mechanical commit: `ruff check --fix`, `ruff format`, the manual fixes, `# noqa: C901` on the
  debt list (refresh the table in CONTRIBUTING.md), and its hash in `.git-blame-ignore-revs`. On
  `main`'s committed code today: 85 findings (51 fixable), 25 files to reformat.
- The coverage floors. On `main`'s committed code coverage is 75% in total, `ui/` 66.5% and
  `scenes/` 49%, under the floors; the menu and editor tests in `saves-and-title` bring them to
  about 83%, 79% and 70%.
- The 3 stuck seeds (162, 183, 298). The 300-run check passed 300/300 on `main`'s committed code on
  2026-11-30, so they come from `saves-and-title`; the gate's rules step will refuse the first push
  after the rebase until they are fixed.
- `uv run pre-commit install`. Git hooks are shared by every worktree of a clone, so installing them
  before `.pre-commit-config.yaml` and `tools/check.py` are on `main` would block commits and pushes
  on every branch that lacks them.
- Creating the `goop-nightly` scheduled task: the nightly tests `origin/main`, which needs
  `uv.lock` and `tools/check.py` first.
- The permission allow list for the unattended runs. The owner adds it; Claude doesn't change its own
  permission settings.

**Phase 2: types and invariants (1-2 sessions)**
- The mypy steps in 5.3, fixing what each step finds.
- The save fixtures, save-shape guard, `eq=False` guard and determinism test.
- The rest of the nightly: 300 new beatability seeds a night, balance targets, pip-audit, the
  diagnosis step and the `check.py` banner.
- Turn on B905 for `sim/` and `D100`-`D103` for the core.
- The first decision records, `docs/README.md`, `CHANGELOG.md`, and the docs drift test.
- *Done when* mypy passes on the whole package with `check_untyped_defs` and the nightly run has
  been green for a week.

**Phase 3: deeper testing (about 2 sessions)**
- Hypothesis properties for `sim/`, replacing the fixed seed loops.
- The draw-every-unit test and the scripted playthrough.
- The weekly run as the `goop-weekly` scheduled task (mutation testing after a WSL2 / cosmic-ray
  trial, the 500-run report, outdated dependencies), and the nightly performance budget.
- Pay down complexity debt, starting with `PlayScene.handle_event` (35), for example with a
  dispatch table per event type.
- Raise the gates to the Phase 3 targets.

**Phase 4: optional, when wanted**
- `tools/release.py` (7.5), with a Windows build.
- The bot playthrough that builds the plant through the editor.
- Golden-image screenshots of the key screens (Windows only, with a tolerance, since fonts render
  differently on each OS).
- SonarQube Cloud, non-blocking, if the triggers in section 4 come true.
- The `local-gate` commit status (7.6), if GitHub should enforce the gate.

## 11. Decisions needed

Decided 2026-11-29: everything runs locally on the development PC, with no GitHub Actions. The PR
checks are a pre-push gate, and the scheduled runs are Claude scheduled tasks (section 7). Whether
the repository is public or private no longer matters for cost.

1. Mutation testing on Windows: mutmut in WSL2, or cosmic-ray natively? Decide after a trial in
   Phase 3.
2. Line length: 110 (matches the code, about 1,500 lines reformatted) or 100 (more churn)?
3. Is it OK to adopt uv and a lock file? It changes the setup command in README.md and CLAUDE.md,
   but not the run and test commands.
4. Merge `saves-and-title` before Phase 1?
5. Will anyone else contribute soon? That changes how strict the review rules should be, and
   the case for SonarQube.

## Appendix: outline of `tools/check.py`

```python
"""The PR gate and every quality check, in one place.

    uv run python tools/check.py --gate      what the pre-push hook runs: every step below
    uv run python tools/check.py [steps]     chosen steps on the working tree, e.g. `lint types`
    uv run python tools/check.py --report    also post a `local-gate` commit status (optional, needs gh)

tools/nightly.py runs `--gate` from this same file in a clean checkout every night."""

LAYER_GATES = {
    "sim": 95,
    "content": 92,
    "run": 90,
    "ui": 75,
    "scenes": 65,
}  # branch coverage, %; only ever raised
RULES_PATHS = [
    "src/goop_sim/sim",
    "src/goop_sim/content",
    "src/goop_sim/run/contract.py",
    "src/goop_sim/run/state.py",
]
STATE = Path(".git/goop-check")  # pass cache: last passing tree hash, last rules-check hashes

STEPS = {  # cheapest first, so most failures show in seconds
    "lint": [["ruff", "check", "."], ["ruff", "format", "--check", "."], ["lint-imports"]],
    "types": [["mypy"]],
    "tests": [["pytest", "--cov", "--cov-report=xml", "--cov-report=html"]]
    + [
        ["coverage", "report", f"--include=src/goop_sim/{layer}/*", f"--fail-under={gate}"]
        for layer, gate in LAYER_GATES.items()
    ],
    "diff": [["diff-cover", "coverage.xml", "--compare-branch=main", "--fail-under=80"]],
    "newest": [["pytest", "-q"]],  # run inside .venv-newest (UV_PROJECT_ENVIRONMENT), no coverage
    "e2e": [
        ["pytest", "-m", "e2e"],
        [sys.executable, "-m", "goop_sim", "--new", "--seed", "1", "--windowed", "--frames", "300"],
    ],
    # then: uv build, install the wheel into a fresh venv, run the same launch smoke from it
    "rules": [[sys.executable, "tools/beatability.py", "--runs", "300"]],  # only if RULES_PATHS changed
}

# --gate: refuse if tracked files have uncommitted changes; exit 0 at once if HEAD^{tree} already
# passed; run every step, skipping "rules" when the RULES_PATHS tree hashes match the last pass;
# print a pass/fail table with timings, also as Markdown for the PR; record the pass; exit non-zero
# if any step failed.
```

## Sources for the SonarQube pricing

- SonarQube Cloud plans: https://docs.sonarsource.com/sonarqube-cloud/administering-sonarcloud/managing-subscription/subscription-plans
- SonarQube free tier announcement: https://www.sonarsource.com/blog/the-new-sonarqube-free-tier-is-here/

"""The PR gate and every quality check, in one place.

    uv run python tools/check.py --gate        what the pre-push hook runs
    uv run python tools/check.py               every step except "rules", on the working tree
    uv run python tools/check.py lint tests    only these steps
    uv run python tools/check.py --list        the steps and what they run

Steps run cheapest first and stop at the first failure (--keep-going runs them all). Each step's
output goes to a log file; a failure prints the end of that log and the command to run again.

--gate also:
  * refuses to run while src/, tests/, tools/, pyproject.toml, uv.lock or .python-version have
    uncommitted or untracked changes, so what passes is exactly what gets pushed;
  * exits at once if this tree (git rev-parse HEAD^{tree}) already passed: the pass cache;
  * runs "rules", the 300-run beatability check, when the game rules changed since it last passed;
  * records the pass and writes the summary table as Markdown, ready to paste into the PR.

tools/nightly.py runs `--gate --no-cache --keep-going` in a clean checkout every night.
Background: docs/plans/2026-11-29-code-quality.md, section 7.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
WINDOWS = os.name == "nt"

# Branch-coverage floors in %, per layer (plan section 6.1). Only ever raised, never lowered to
# make a change pass. The total floor is fail_under in pyproject.toml.
LAYER_GATES: dict[str, tuple[float, list[str]]] = {
    "sim": (95, ["*/goop_sim/sim/*"]),
    "content": (92, ["*/goop_sim/content/*"]),
    "run": (90, ["*/goop_sim/run/*"]),
    "ui": (75, ["*/goop_sim/ui/*"]),
    "scenes": (65, ["*/goop_sim/scenes/*", "*/goop_sim/game.py", "*/goop_sim/prefs.py"]),
}
DIFF_GATE = 80  # % of the lines a branch changes that the tests run

# What decides whether a contract can be beaten. A change to any of these reruns the 300-run check.
RULES_PATHS = [
    "src/goop_sim/sim",
    "src/goop_sim/content",
    "src/goop_sim/run/contract.py",
    "src/goop_sim/run/state.py",
    "tools/beatability.py",
]
BEAT_RUNS = 300

# The gate refuses to run while these have changes that aren't committed.
CLEAN_PATHS = ["src", "tests", "tools", "pyproject.toml", "uv.lock", ".python-version"]

NEWEST_PYTHON = "3.15"  # the newest Python pygame-ce ships Windows wheels for; raise it when one appears
FLOOR_PYTHON = "3.11"  # requires-python

# Steps that report but don't fail the gate yet. Phase 2 of the plan fixes the mypy errors in
# sim/ and makes "types" a gate.
ADVISORY = {"types"}

SMOKE_ENV = {"SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy", "PYGAME_HIDE_SUPPORT_PROMPT": "1"}
NIGHTLY_STATE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "goop_sim_ci" / "state.json"


# --- running commands ------------------------------------------------------------------------


class StepFailed(Exception):
    def __init__(self, message: str, command: list[str] | None = None):
        super().__init__(message)
        self.command = command


def git(*args: str) -> str:
    out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise StepFailed(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout.strip()


def state_dir() -> Path:
    """Shared by every worktree of the repo, so a tree that passed anywhere is known everywhere."""
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    path = common / "goop-check"
    path.mkdir(parents=True, exist_ok=True)
    return path


def uv() -> str:
    found = shutil.which("uv")
    if not found:
        raise StepFailed("uv is not installed or not on PATH (https://docs.astral.sh/uv/)")
    return found


def tool(name: str) -> str:
    """A console script from the running venv, e.g. lint-imports."""
    found = shutil.which(name, path=str(Path(PY).parent)) or shutil.which(name)
    if not found:
        raise StepFailed(f"{name} is not installed: run `uv sync`")
    return found


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if WINDOWS else "bin/python")


class Runner:
    def __init__(self, log_dir: Path):
        self.log_dir = log_dir
        log_dir.mkdir(parents=True, exist_ok=True)
        self.env = {**os.environ, **SMOKE_ENV}

    def log_path(self, step: str) -> Path:
        return self.log_dir / f"{step}.log"

    def start(self, step: str) -> None:
        self.log_path(step).write_text("", encoding="utf-8")

    def run(
        self,
        step: str,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: Path = ROOT,
        timeout: float | None = None,
    ) -> str:
        """Run a command, append its output to the step's log, and return that output."""
        shown = " ".join(cmd)
        log = self.log_path(step)
        with log.open("ab") as f:
            f.write(f"\n$ {shown}\n".encode())
            f.flush()
            try:
                done = subprocess.run(
                    cmd,
                    cwd=cwd,
                    env=env or self.env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise StepFailed(f"timed out after {timeout:.0f} s", cmd) from exc
            f.write(done.stdout)
        output = done.stdout.decode("utf-8", errors="replace")
        if done.returncode != 0:
            raise StepFailed(f"exit code {done.returncode}", cmd)
        return output


# --- the steps -------------------------------------------------------------------------------


@dataclass
class Context:
    gate: bool
    rules_forced: bool
    beat_seed0: int
    beat_runs: int = BEAT_RUNS  # fewer only for a trial run; then nothing is recorded


def step_lint(r: Runner, ctx: Context) -> str:
    r.run("lint", [PY, "-m", "ruff", "check", "."])
    r.run("lint", [PY, "-m", "ruff", "format", "--check", "."])
    r.run("lint", [tool("lint-imports")])
    r.run("lint", [uv(), "lock", "--check"])
    return "ruff, format, import contracts, lock file"


def step_types(r: Runner, ctx: Context) -> str:
    try:
        out = r.run("types", [PY, "-m", "mypy"])
    except StepFailed as exc:
        last = tail(r.log_path("types"), 1)
        raise StepFailed(last or str(exc), exc.command) from exc
    return out.strip().splitlines()[-1] if out.strip() else ""


def total_floor() -> float:
    with (ROOT / "pyproject.toml").open("rb") as f:
        return float(tomllib.load(f)["tool"]["coverage"]["report"]["fail_under"])


def newest_venv(r: Runner, step: str) -> Path:
    """.venv-newest on NEWEST_PYTHON, synced to uv.lock. Coverage runs here: on Python 3.12+
    coverage.py measures through sys.monitoring, which made the suite four times faster than on
    3.11 (49 s against 190 s on 2026-11-30)."""
    found = subprocess.run(
        [uv(), "python", "find", NEWEST_PYTHON], capture_output=True, text=True, check=False
    )
    if found.returncode != 0:
        # uv 0.13 on Windows can report an error making its minor-version link after installing
        # Python successfully, so trust `uv python find` afterwards rather than the exit code.
        subprocess.run([uv(), "python", "install", NEWEST_PYTHON], capture_output=True, check=False)
        found = subprocess.run(
            [uv(), "python", "find", NEWEST_PYTHON], capture_output=True, text=True, check=False
        )
        if found.returncode != 0:
            raise StepFailed(f"Python {NEWEST_PYTHON} is missing: run `uv python install {NEWEST_PYTHON}`")
    venv = ROOT / ".venv-newest"
    env = {k: v for k, v in r.env.items() if k != "VIRTUAL_ENV"}
    env["UV_PROJECT_ENVIRONMENT"] = str(venv)
    r.run(step, [uv(), "sync", "--locked", "--python", found.stdout.strip(), "--quiet"], env=env)
    return venv_python(venv)


def coverage_total(r: Runner, py: Path, include: list[str] | None = None) -> float:
    cmd = [str(py), "-m", "coverage", "report", "--format=total", "--fail-under=0"]
    if include:
        cmd.append("--include=" + ",".join(include))
    return float(r.run("tests", cmd).strip().splitlines()[-1])


def step_tests(r: Runner, ctx: Context) -> str:
    py = newest_venv(r, "tests")
    r.run("tests", [str(py), "-m", "coverage", "erase"])
    # The floors are checked below, all together, so a failure names every layer that is short.
    r.run(
        "tests",
        [
            str(py),
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--cov",
            "--cov-report=xml",
            "--cov-report=html",
            "--cov-fail-under=0",
        ],
    )
    total = coverage_total(r, py)
    results = [f"total {total:.1f}"]
    low = [f"total {total:.1f}% < {total_floor():g}%"] if total < total_floor() else []
    for layer, (floor, include) in LAYER_GATES.items():
        pct = coverage_total(r, py, include)
        results.append(f"{layer} {pct:.1f}")
        if pct < floor:
            low.append(f"{layer} {pct:.1f}% < {floor}%")
    version = r.run("tests", [str(py), "-c", "import sys; print(sys.version.split()[0])"]).strip()
    if low:
        raise StepFailed(
            "tests pass, coverage under the floor: "
            + ", ".join(low)
            + " (htmlcov/index.html shows the lines)"
        )
    return f"Python {version}, branch coverage " + ", ".join(results)


def compare_branch() -> str:
    has_origin = (
        subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "origin/main"],
            cwd=ROOT,
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )
    return "origin/main" if has_origin else "main"


def step_diff(r: Runner, ctx: Context) -> str:
    if not (ROOT / "coverage.xml").exists():
        raise StepFailed("coverage.xml is missing: run the tests step first")
    base = compare_branch()
    out = r.run(
        "diff", [tool("diff-cover"), "coverage.xml", f"--compare-branch={base}", f"--fail-under={DIFF_GATE}"]
    )
    for line in out.splitlines():
        if line.startswith("Coverage:"):
            return f"changed lines vs {base}: {line.split(':', 1)[1].strip()}"
    return f"no changed Python lines vs {base}"


def step_floor(r: Runner, ctx: Context) -> str:
    """The tests again, without coverage, on the oldest Python the game supports (.venv)."""
    r.run("floor", [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider"])
    return f"tests on Python {sys.version.split()[0]}"


def step_e2e(r: Runner, ctx: Context) -> str:
    """Build the wheel, install it with the locked dependencies in a fresh venv, launch it."""
    with tempfile.TemporaryDirectory(prefix="goop-wheel-") as tmp_name:
        tmp = Path(tmp_name)
        r.run("e2e", [uv(), "build", "--wheel", "--out-dir", str(tmp / "dist"), "--quiet"])
        wheel = next((tmp / "dist").glob("*.whl"))
        reqs = tmp / "requirements.txt"
        r.run(
            "e2e",
            [
                uv(),
                "export",
                "--frozen",
                "--no-dev",
                "--no-emit-project",
                "--no-hashes",
                "--quiet",
                "-o",
                str(reqs),
            ],
        )
        venv = tmp / "venv"
        r.run("e2e", [uv(), "venv", str(venv), "--python", FLOOR_PYTHON, "--quiet"])
        py = venv_python(venv)
        r.run("e2e", [uv(), "pip", "install", "--python", str(py), "-r", str(reqs), str(wheel), "--quiet"])
        script = venv / ("Scripts/goop-sim.exe" if WINDOWS else "bin/goop-sim")
        start = time.monotonic()
        # --smoke-test runs every screen headless with saves in a temp folder (goop_sim/smoke.py).
        r.run("e2e", [str(script), "--smoke-test"], cwd=tmp, timeout=120)
        return f"{wheel.name} installed fresh, smoke test {time.monotonic() - start:.1f} s"


def rules_hashes() -> dict[str, str]:
    return {path: git("rev-parse", f"HEAD:{path}") for path in RULES_PATHS}


def step_rules(r: Runner, ctx: Context) -> str:
    record = state_dir() / "rules-pass.json"
    hashes = rules_hashes() if ctx.gate else None
    unchanged = (
        ctx.gate
        and not ctx.rules_forced
        and record.exists()
        and json.loads(record.read_text(encoding="utf-8")).get("hashes") == hashes
    )
    if unchanged:
        return "skipped: the rules are unchanged since their last passing 300-run check"
    cmd = [PY, "tools/beatability.py", "--runs", str(ctx.beat_runs), "--seed0", str(ctx.beat_seed0)]
    try:
        out = r.run("rules", cmd)
    except StepFailed as exc:
        log = r.log_path("rules").read_text(encoding="utf-8", errors="replace")
        lines = [ln.strip() for ln in log.splitlines() if ln.strip().startswith(("beat every", "seed "))]
        raise StepFailed("; ".join(lines[:4]) or str(exc), exc.command) from exc
    if ctx.gate and ctx.beat_runs >= BEAT_RUNS:
        record.write_text(
            json.dumps({"hashes": hashes, "commit": git("rev-parse", "HEAD")}, indent=1), encoding="utf-8"
        )
    beaten = next((ln for ln in out.splitlines() if ln.startswith("beat every")), "")
    return beaten.replace("beat every contract: ", "beaten: ")


STEPS: dict[str, tuple[Callable[[Runner, Context], str], str]] = {  # cheapest first
    "lint": (step_lint, "ruff check, ruff format --check, import-linter contracts, uv lock --check"),
    "types": (step_types, "mypy (advisory until Phase 2)"),
    "tests": (
        step_tests,
        f"pytest with branch coverage on Python {NEWEST_PYTHON} (.venv-newest); floors: total, "
        + ", ".join(f"{k} {v[0]}" for k, v in LAYER_GATES.items()),
    ),
    "diff": (step_diff, f"diff-cover: at least {DIFF_GATE}% of changed lines run by the tests"),
    "floor": (step_floor, f"the tests again on Python {FLOOR_PYTHON} (.venv), without coverage"),
    "e2e": (step_e2e, "build the wheel, install it in a fresh venv, launch the game from it"),
    "rules": (
        step_rules,
        f"tools/beatability.py --runs {BEAT_RUNS}; in --gate only when RULES_PATHS changed",
    ),
}


# --- gate bookkeeping ------------------------------------------------------------------------


def dirty_paths() -> list[str]:
    out = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", *CLEAN_PATHS],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line for line in out.splitlines() if line.strip()]


def pushed_tree_mismatch() -> str | None:
    """Under pre-commit's pre-push hook: is the pushed commit the one checked out?"""
    to_ref = os.environ.get("PRE_COMMIT_TO_REF")
    if not to_ref or set(to_ref) == {"0"}:
        return None
    if git("rev-parse", f"{to_ref}^{{tree}}") != git("rev-parse", "HEAD^{tree}"):
        return to_ref
    return None


def nightly_banner() -> str | None:
    try:
        last = json.loads(NIGHTLY_STATE.read_text(encoding="utf-8")).get("last") or {}
    except (OSError, ValueError):
        return None
    if last.get("status") != "FAIL":
        return None
    return (
        f"!! The last nightly FAILED on {last.get('date')}: {last.get('failed')} "
        f"(commit {str(last.get('commit'))[:8]}). See {last.get('summary')}"
    )


@dataclass
class Result:
    step: str
    status: str  # PASS | FAIL | FAIL (advisory) | SKIP | not run
    seconds: float
    note: str


def tail(path: Path, lines: int = 40) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.rstrip().splitlines()[-lines:])


def markdown(results: list[Result], header: str) -> str:
    rows = [header, "", "| Step | Result | Time | Notes |", "|---|---|---|---|"]
    for res in results:
        secs = f"{res.seconds:.0f} s" if res.seconds else ""
        note = res.note.replace("|", "/")
        rows.append(f"| {res.step} | {res.status} | {secs} | {note} |")
    return "\n".join(rows) + "\n"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("steps", nargs="*", help=f"steps to run (default: all). Any of {', '.join(STEPS)}")
    ap.add_argument(
        "--gate", action="store_true", help="the PR gate: clean tree, pass cache, rules detection"
    )
    ap.add_argument("--no-cache", action="store_true", help="--gate: run even if this tree already passed")
    ap.add_argument(
        "--rules", action="store_true", help="run the 300-run beatability check even if unchanged"
    )
    ap.add_argument("--beat-seed0", type=int, default=0, help="first beatability seed (the nightly moves it)")
    ap.add_argument("--beat-runs", type=int, default=BEAT_RUNS, help=argparse.SUPPRESS)  # trials only
    ap.add_argument("--keep-going", action="store_true", help="run every step even after one fails")
    ap.add_argument("--logs", type=Path, help="where step logs go (default: .git/goop-check/logs)")
    ap.add_argument("--summary", type=Path, help="where the Markdown table goes (default: .git/goop-check/)")
    ap.add_argument("--list", action="store_true", help="list the steps and exit")
    args = ap.parse_args(argv)
    unknown = [s for s in args.steps if s not in STEPS]
    if unknown:
        ap.error(f"unknown step(s) {', '.join(unknown)}; choose from {', '.join(STEPS)}")
    return args


def gate_preflight(args: argparse.Namespace, state: Path, tree: str) -> int | None:
    """The gate's checks before any step runs. Returns an exit code to stop with, or None to go on."""
    dirty = dirty_paths()
    if dirty:
        print("The gate tests the commit, but these files have changes that aren't committed:")
        print("\n".join("  " + d for d in dirty))
        print(
            "Commit or stash them and push again. (`git push --no-verify` skips the gate for a backup push of"
        )
        print("unfinished work.)")
        return 2
    mismatch = pushed_tree_mismatch()
    if mismatch:
        print(
            f"The gate tests the checked-out commit, but the push sends {mismatch}. Check it out and push again."
        )
        return 2
    if not args.no_cache and (state / "passed" / tree).exists():
        print(f"gate: tree {tree[:10]} already passed; nothing to run.")
        return 0
    return None


def run_step(name: str, runner: Runner, ctx: Context) -> Result:
    func, _ = STEPS[name]
    runner.start(name)
    print(f"[{name}] running...", flush=True)
    t0 = time.monotonic()
    try:
        note = func(runner, ctx)
        status = "SKIP" if note.startswith("skipped") else "PASS"
    except StepFailed as exc:
        status = "FAIL (advisory)" if name in ADVISORY else "FAIL"
        note = str(exc) + (f"; rerun: {' '.join(exc.command)}" if exc.command else "")
    seconds = time.monotonic() - t0
    print(f"[{name}] {status} ({seconds:.0f} s) {note}")
    if status.startswith("FAIL"):
        print(f"----- end of {runner.log_path(name)} -----\n{tail(runner.log_path(name))}\n-----")
    return Result(name, status, seconds, note)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.list:
        for name, (_, what) in STEPS.items():
            print(f"{name:8} {what}")
        return 0
    try:
        banner = nightly_banner()
        if banner:
            print(banner + "\n")
        state = state_dir()
        tree = git("rev-parse", "HEAD^{tree}")
        commit = git("rev-parse", "--short", "HEAD")
        branch = git("rev-parse", "--abbrev-ref", "HEAD")
        stop = gate_preflight(args, state, tree) if args.gate else None
    except StepFailed as exc:
        print(f"check.py: {exc}")
        return 2
    if stop is not None:
        return stop

    if args.steps:
        chosen = args.steps
    elif args.gate or args.rules:
        chosen = list(STEPS)
    else:
        chosen = [s for s in STEPS if s != "rules"]
    ctx = Context(
        gate=args.gate, rules_forced=args.rules, beat_seed0=args.beat_seed0, beat_runs=args.beat_runs
    )
    runner = Runner(args.logs or state / "logs")

    results: list[Result] = []
    t_all = time.monotonic()
    try:
        for name in chosen:
            if any(r.status == "FAIL" for r in results) and not args.keep_going:
                results.append(Result(name, "not run", 0, ""))
            else:
                results.append(run_step(name, runner, ctx))
    except KeyboardInterrupt:
        print("\ninterrupted")
        return 130
    failed = any(r.status == "FAIL" for r in results)

    where = f"commit `{commit}` ({branch})" if args.gate else f"the working tree at `{commit}` ({branch})"
    header = (
        f"**{'Gate' if args.gate else 'Checks'} {'FAILED' if failed else 'PASSED'}** for {where}, "
        f"tree `{tree[:10]}`, {time.monotonic() - t_all:.0f} s, {time.strftime('%Y-%m-%d %H:%M')}"
    )
    table = markdown(results, header)
    summary = args.summary or state / "last-summary.md"
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(table, encoding="utf-8")
    print("\n" + table)
    print(f"(saved to {summary}; logs in {runner.log_dir})")

    if args.gate and not failed and chosen == list(STEPS) and args.beat_runs >= BEAT_RUNS:
        (state / "passed").mkdir(exist_ok=True)
        (state / "passed" / tree).write_text(commit + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

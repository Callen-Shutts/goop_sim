"""The nightly run, on this PC (docs/plans/2026-11-29-code-quality.md, section 7.4).

    uv run --no-project python tools/nightly.py            skipped if origin/main hasn't moved
    uv run --no-project python tools/nightly.py --force    run even if nothing changed
    uv run --no-project python tools/nightly.py --ref X    test commit or branch X instead of origin/main
    uv run --no-project python tools/nightly.py --quick    a few-minute trial; records nothing

Started every night by the Claude scheduled task goop-nightly; it runs the same by hand. It uses
only the standard library, so it needs no venv of its own. Each run:

1. Clean room: `git fetch`, then a fresh detached worktree of origin/main in
   %LOCALAPPDATA%\\goop_sim_ci\\work with a fresh venv built from uv.lock (`uv sync --locked`).
   Anything that passes only because of a working copy (an untracked file, an uncommitted change,
   a package missing from the lock) fails here.
2. The whole gate in that checkout: `tools/check.py --gate --no-cache --keep-going`.
3. Beatability on 300 seeds no run has tried before: night N tests seeds N*300 to N*300+299.
4. Results in %LOCALAPPDATA%\\goop_sim_ci\\runs\\<date-time>\\: summary.md and every log.
   latest.md is a copy of the newest summary. state.json remembers the night number and the last
   result; tools/check.py prints a banner while the last nightly is a failure. 30 runs are kept.

The last line printed is the path of summary.md. Exit code: 0 passed or skipped, 1 a check
failed, 2 the run itself couldn't be set up.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "goop_sim_ci"
WORK = HOME / "work"
RUNS = HOME / "runs"
STATE = HOME / "state.json"
LOCK = HOME / "nightly.lock"
KEEP_RUNS = 30
BEAT_RUNS = 300
QUICK_RUNS = 24  # --quick: a trial of the whole flow in a few minutes
LOW_COMMIT_GB = 4.0  # warn when less memory commit than this is free at the start
WINDOWS = os.name == "nt"


class SetupError(Exception):
    pass


def git(*args: str, cwd: Path = REPO) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise SetupError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout.strip()


def clean_env() -> dict[str, str]:
    """The environment for the clean room: no trace of the venv this script was started from."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH"}
    }
    env["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    return env


def run_logged(cmd: list[str], log: Path, cwd: Path) -> tuple[int, float]:
    t0 = time.monotonic()
    with log.open("wb") as f:
        f.write(f"$ {' '.join(cmd)}\n".encode())
        f.flush()
        code = subprocess.run(
            cmd, cwd=cwd, env=clean_env(), stdout=f, stderr=subprocess.STDOUT, check=False
        ).returncode
    return code, time.monotonic() - t0


def memory_commit_gb() -> tuple[float, float] | None:
    """(in use, limit) of Windows' memory commit, in GB; None where it can't be read."""
    if not WINDOWS:
        return None

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    gb = 1024**3
    return (status.ullTotalPageFile - status.ullAvailPageFile) / gb, status.ullTotalPageFile / gb


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def acquire_lock() -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime > 4 * 3600:
        LOCK.unlink()  # left behind by a run that crashed hours ago
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise SetupError(f"another nightly run is in progress ({LOCK} exists)") from exc
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)


def remove_work() -> None:
    if WORK.exists():
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(WORK)], cwd=REPO, capture_output=True, check=False
        )
        shutil.rmtree(WORK, ignore_errors=True)
    subprocess.run(["git", "worktree", "prune"], cwd=REPO, capture_output=True, check=False)


def clean_room(commit: str, run_dir: Path) -> tuple[str, float]:
    """A fresh worktree of `commit` and a fresh venv from its uv.lock. Returns (note, seconds)."""
    t0 = time.monotonic()
    remove_work()
    git("worktree", "add", "--detach", str(WORK), commit)
    if not (WORK / "uv.lock").exists():
        raise SetupError(f"{commit[:8]} has no uv.lock; the nightly needs Phase 1 of the quality plan")
    uv = shutil.which("uv")
    if not uv:
        raise SetupError("uv is not on PATH")
    code, _ = run_logged([uv, "sync", "--locked"], run_dir / "clean-room.log", WORK)
    if code != 0:
        raise SetupError(f"uv sync --locked failed (exit {code}); see clean-room.log")
    return "fresh worktree, venv from uv.lock", time.monotonic() - t0


def venv_python() -> str:
    return str(WORK / (".venv/Scripts/python.exe" if WINDOWS else ".venv/bin/python"))


def beat_failures(log: Path) -> tuple[str, list[str]]:
    text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    beaten = next((ln.strip() for ln in text.splitlines() if ln.startswith("beat every")), "no result line")
    seeds = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("seed ")]
    return beaten, seeds


def prune_runs() -> None:
    runs = sorted(p for p in RUNS.iterdir() if p.is_dir())
    for old in runs[:-KEEP_RUNS]:
        shutil.rmtree(old, ignore_errors=True)


def write_summary(run_dir: Path, lines: list[str], latest: bool) -> Path:
    summary = run_dir / "summary.md"
    summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if latest:
        shutil.copyfile(summary, HOME / "latest.md")
    return summary


def nightly(args: argparse.Namespace) -> int:
    state = load_state()
    git("fetch", "origin", "--prune", "--quiet")
    commit = git("rev-parse", f"{args.ref}^{{commit}}")
    runs = QUICK_RUNS if args.quick else BEAT_RUNS
    if not (args.force or args.quick) and state.get("last_tested_commit") == commit:
        last = state.get("last", {})
        print(f"SKIPPED: {args.ref} is still {commit[:8]}, tested {last.get('date')} ({last.get('status')})")
        return 0

    started = time.strftime("%Y-%m-%d %H:%M")
    run_dir = RUNS / (time.strftime("%Y-%m-%d_%H%M") + ("_quick" if args.quick else ""))
    run_dir.mkdir(parents=True, exist_ok=True)
    subject = git("log", "-1", "--format=%s", commit)
    mem = memory_commit_gb()
    rows: list[tuple[str, str, float, str]] = []
    failed: list[str] = []
    reproduce: list[str] = []
    gate_table = ""
    t_all = time.monotonic()

    try:
        note, secs = clean_room(commit, run_dir)
        rows.append(("clean room", "PASS", secs, note))

        code, secs = run_logged(
            [
                venv_python(),
                "tools/check.py",
                "--gate",
                "--no-cache",
                "--keep-going",
                "--logs",
                str(run_dir / "gate"),
                "--summary",
                str(run_dir / "gate-summary.md"),
                "--beat-runs",
                str(runs),
            ],
            run_dir / "gate.log",
            WORK,
        )
        gate_summary = run_dir / "gate-summary.md"
        gate_table = gate_summary.read_text(encoding="utf-8") if gate_summary.exists() else ""
        bad = [ln.split("|")[1].strip() for ln in gate_table.splitlines() if "| FAIL |" in ln]
        rows.append(
            (
                "gate",
                "PASS" if code == 0 else "FAIL",
                secs,
                "every step of tools/check.py --gate"
                if code == 0
                else "failed: " + ", ".join(bad or ["see gate.log"]),
            )
        )
        if code != 0:
            failed.append("gate (" + ", ".join(bad or ["see gate.log"]) + ")")
            reproduce.append("uv run python tools/check.py " + " ".join(bad))

        night = int(state.get("night", 0)) + 1
        seed0 = night * BEAT_RUNS
        beat_log = run_dir / "beat-new-seeds.log"
        code, secs = run_logged(
            [venv_python(), "tools/beatability.py", "--runs", str(runs), "--seed0", str(seed0)],
            beat_log,
            WORK,
        )
        if not args.quick:
            state["night"] = night
        beaten, seed_lines = beat_failures(beat_log)
        span = f"seeds {seed0}-{seed0 + runs - 1}"
        rows.append(("new seeds", "PASS" if code == 0 else "FAIL", secs, f"{span}: {beaten}"))
        if code != 0:
            failed.append(f"new seeds ({span})")
            for line in seed_lines:
                seed = line.split()[1]
                reproduce.append(f"uv run python tools/beatability.py --seed {seed}    # {line}")
    except SetupError as exc:
        rows.append(("clean room", "ERROR", 0.0, str(exc)))
        failed.append(f"setup ({exc})")
    finally:
        remove_work()

    status = "FAIL" if failed else "PASS"
    lines = [
        f"# goop_sim nightly{' (quick trial)' if args.quick else ''}: {status}",
        "",
        f"- Commit: `{commit[:8]}` ({args.ref}) {subject}",
        f"- Started {started}, took {(time.monotonic() - t_all) / 60:.0f} min",
    ]
    if mem:
        used, limit = mem
        warn = "  **Low: close apps or let the page file grow.**" if limit - used < LOW_COMMIT_GB else ""
        lines.append(f"- Memory commit at the start: {used:.1f} of {limit:.1f} GB in use.{warn}")
    if failed:
        lines.append(f"- **Failed:** {'; '.join(failed)}")
    lines += ["", "| Step | Result | Time | Notes |", "|---|---|---|---|"]
    lines += [f"| {name} | {res} | {secs:.0f} s | {note} |" for name, res, secs, note in rows]
    if reproduce:
        lines += ["", "## Reproduce", "", "```", *reproduce, "```"]
    if gate_table:
        lines += ["", "## Gate", "", gate_table.strip()]
    lines += ["", f"Logs: {run_dir}"]
    summary = write_summary(run_dir, lines, latest=not args.quick)
    if args.quick:  # a trial leaves the nightly's own record alone
        print(f"{status} (quick trial) {commit[:8]} {'; '.join(failed)}".rstrip())
        print(summary)
        return 1 if failed else 0

    state["last_tested_commit"] = commit
    state["last"] = {
        "date": started,
        "status": status,
        "commit": commit,
        "failed": "; ".join(failed),
        "summary": str(summary),
    }
    STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")
    prune_runs()

    print(f"{status} {commit[:8]} {'; '.join(failed)}".rstrip())
    print(summary)
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default="origin/main", help="what to test (default: origin/main)")
    ap.add_argument(
        "--force", action="store_true", help="run even if the ref hasn't moved since the last run"
    )
    ap.add_argument(
        "--quick", action="store_true", help=f"trial: {QUICK_RUNS} beatability runs, nothing recorded"
    )
    args = ap.parse_args()
    try:
        acquire_lock()
    except SetupError as exc:
        print(f"ERROR: {exc}")
        return 2
    try:
        return nightly(args)
    except SetupError as exc:
        print(f"ERROR: {exc}")
        return 2
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())

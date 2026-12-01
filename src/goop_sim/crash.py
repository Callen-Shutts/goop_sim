"""Crash reports for playtest builds. A packaged build has no console, so an uncaught exception
is written to crash.log in the game's data folder (next to the saves) with the build it came
from, and the player is told where to find it. No pygame here."""

import platform
import sys
import time
import traceback
from pathlib import Path

from goop_sim import version
from goop_sim.run.saves import data_dir

MAX_LOG_BYTES = 256_000  # keep the newest reports; a crash loop shouldn't fill the disk


def log_path() -> Path:
    return data_dir() / "crash.log"


def report(exc: BaseException) -> str:
    """The text of one crash report."""
    lines = [
        "=" * 72,
        time.strftime("%Y-%m-%d %H:%M:%S"),
        version.describe(),
        f"Python {platform.python_version()} on {platform.platform()}",
        f"Frozen build: {bool(getattr(sys, 'frozen', False))}",
        "",
        "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip(),
        "",
    ]
    return "\n".join(lines) + "\n"


def write(exc: BaseException) -> Path | None:
    """Append a report for `exc` to crash.log. Returns the log's path, or None if it couldn't be
    written (a crash report must never raise a second error)."""
    target = log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        old = target.read_text(encoding="utf-8") if target.exists() else ""
        text = (old + report(exc))[-MAX_LOG_BYTES:]
        target.write_text(text, encoding="utf-8")
    except OSError:
        return None
    return target


def tell_player(path: Path | None) -> None:
    """A packaged build has no console: show a Windows message box saying where the report is."""
    where = str(path) if path else "(the crash report could not be saved)"
    message = (
        "Goop Sim hit an error and has to close.\n\n"
        f"A crash report was saved to:\n{where}\n\n"
        f"Please send that file with your playtest notes.\n\n{version.describe()}"
    )
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Goop Sim crashed", 0x10)  # MB_ICONERROR
            return
        except Exception:  # noqa: S110 - no dialog available: fall back to stderr below
            pass
    if sys.stderr is not None:
        print(message, file=sys.stderr)  # noqa: T201 - the last resort when no dialog can show

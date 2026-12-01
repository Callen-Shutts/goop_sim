"""Which build of the game this is, for the title screen, crash logs and playtest bug reports.

A packaged build (tools/release.py) carries a generated `_build_info.py` with the version,
release channel, git commit and build date. Running from source there is none: the version comes
from pyproject.toml and the channel is "dev". No pygame here.
"""

import re
from pathlib import Path

try:
    from goop_sim import _build_info  # written by tools/release.py, never committed
except ImportError:
    _build_info = None


def _source_version() -> str:
    """The version in pyproject.toml when running from a checkout, else "0.0.0"."""
    try:
        text = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return "0.0.0"
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return match.group(1) if match else "0.0.0"


if _build_info is not None:
    VERSION: str = _build_info.VERSION
    CHANNEL: str = _build_info.CHANNEL
    COMMIT: str = _build_info.COMMIT
    BUILT: str = _build_info.BUILT
else:
    VERSION, CHANNEL, COMMIT, BUILT = _source_version(), "dev", "", ""

__version__ = VERSION


def label() -> str:
    """Short text for the corner of the title screen: 'v0.2.0a1 ALPHA · 1a2b3c4', 'v0.1.0 DEV'."""
    text = f"v{VERSION} {CHANNEL.upper()}" if CHANNEL != "release" else f"v{VERSION}"
    return f"{text} · {COMMIT}" if COMMIT else text


def describe() -> str:
    """One line for crash logs and bug reports."""
    parts = [f"Goop Sim {VERSION}", f"channel {CHANNEL}"]
    if COMMIT:
        parts.append(f"commit {COMMIT}")
    if BUILT:
        parts.append(f"built {BUILT}")
    return ", ".join(parts)

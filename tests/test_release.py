"""Version stamping, crash reports, the packaged build's smoke test and tools/release.py checks."""

import importlib.util
from pathlib import Path

import pytest

from goop_sim import crash, smoke, version

ROOT = Path(__file__).resolve().parents[1]


def load_release_tool():
    spec = importlib.util.spec_from_file_location("release_tool", ROOT / "tools" / "release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_source_checkout_is_a_dev_build_with_the_pyproject_version():
    assert version.CHANNEL == "dev"
    assert load_release_tool().project_version() == version.VERSION
    assert version.label() == f"v{version.VERSION} DEV"
    assert version.VERSION in version.describe()


def test_crash_report_is_written_to_the_data_folder_with_the_build():
    try:
        raise ValueError("boom")
    except ValueError as exc:
        path = crash.write(exc)
    assert path == crash.log_path() and path.exists()
    text = path.read_text(encoding="utf-8")
    assert "ValueError: boom" in text and version.describe() in text
    try:
        raise KeyError("again")
    except KeyError as exc:
        crash.write(exc)
    text = path.read_text(encoding="utf-8")
    assert "boom" in text and "again" in text  # appended, not replaced


def test_smoke_test_runs_every_screen_and_leaves_the_environment_alone():
    import os

    before = os.environ.get("GOOP_DATA_DIR")
    smoke.run(frames=2)
    assert os.environ.get("GOOP_DATA_DIR") == before


@pytest.mark.parametrize(
    ("ver", "channel", "ok"),
    [
        ("0.2.0a1", "alpha", True),
        ("0.2.0b3", "beta", True),
        ("0.2.0rc1", "rc", True),
        ("0.2.0", "release", True),
        ("0.2.0", "dev", True),
        ("0.2.0a1", "dev", True),
        ("0.2.0", "alpha", False),
        ("0.2.0b1", "alpha", False),
        ("0.2.0a1", "release", False),
        ("0.2", "release", False),
        ("v0.2.0", "release", False),
    ],
)
def test_staged_versions_must_match_their_channel(ver, channel, ok):
    tool = load_release_tool()
    if ok:
        tool.check_version(ver, channel)
    else:
        with pytest.raises(tool.ReleaseError):
            tool.check_version(ver, channel)

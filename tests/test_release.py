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


def test_github_release_is_a_prerelease_except_for_releases(tmp_path):
    tool = load_release_tool()
    files = (tmp_path / "a.zip", tmp_path / "a.sha256", tmp_path / "a-notes.md")
    push, create = tool.github_commands("0.2.0a1", *files)
    assert push == ["git", "push", "origin", "refs/tags/v0.2.0a1"]
    assert create[:4] == ["gh", "release", "create", "v0.2.0a1"] and "--prerelease" in create
    assert "Goop Sim 0.2.0a1 (alpha)" in create and "--verify-tag" in create
    _push, create = tool.github_commands("0.2.0", *files)
    assert "--prerelease" not in create and "Goop Sim 0.2.0" in create


def test_publishing_needs_a_finished_build_with_written_notes(tmp_path):
    tool = load_release_tool()
    with pytest.raises(tool.ReleaseError, match="missing"):
        tool.release_assets("0.2.0a1", tmp_path)
    name = f"GoopSim-0.2.0a1-{tool.platform_tag()}"
    zip_path = tmp_path / f"{name}.zip"
    zip_path.write_bytes(b"not really a zip")
    (tmp_path / f"{name}.sha256").write_text(f"{tool.sha256(zip_path)}  {zip_path.name}\n", encoding="utf-8")
    notes = tmp_path / f"{name}-notes.md"
    notes.write_text(f"## What to try this round\n\n- {tool.PLACEHOLDER}\n", encoding="utf-8")
    with pytest.raises(tool.ReleaseError, match="What to try"):
        tool.release_assets("0.2.0a1", tmp_path)
    notes.write_text("## What to try this round\n\n- The new store.\n", encoding="utf-8")
    assert tool.release_assets("0.2.0a1", tmp_path)[0] == zip_path
    zip_path.write_bytes(b"changed after the build")
    with pytest.raises(tool.ReleaseError, match="sha256"):
        tool.release_assets("0.2.0a1", tmp_path)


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

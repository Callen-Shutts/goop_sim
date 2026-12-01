"""Build a shareable Goop Sim executable for playtesting.

    .venv\\Scripts\\python tools\\release.py                    # dev build of whatever is checked out
    .venv\\Scripts\\python tools\\release.py --channel alpha --tag

Channels (see docs/RELEASING.md):
    dev      any state of the tree, for your own machine. Not for sharing.
    alpha    version like 0.2.0a1. Small trusted group; expect breakage.
    beta     version like 0.2.0b1. Wider playtest; feature-complete for the milestone.
    rc       version like 0.2.0rc1. Release candidate.
    release  version like 0.2.0.

Every build: runs the tests (beatability included), stamps the version/channel/commit into the
game, builds with PyInstaller, runs the built exe headless with --smoke-test, and zips it with a
playtest README, release notes and a SHA-256 into dist/releases/. Staged channels (everything but
dev) also need a clean git tree, a version in pyproject.toml that matches the channel and hasn't
been released yet, and can't skip the tests; --tag then tags the commit v<version>.
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
BUILD_INFO = SRC / "goop_sim" / "_build_info.py"
WORK = ROOT / "build" / "pyinstaller"
BUNDLE_PARENT = ROOT / "build" / "dist"
OUT = ROOT / "dist" / "releases"
README = ROOT / "packaging" / "README-PLAYTEST.txt"
APP = "GoopSim"

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:(a|b|rc)\d+)?$")
CHANNEL_OF_SUFFIX = {"a": "alpha", "b": "beta", "rc": "rc", None: "release"}
CHANNELS = ("dev", "alpha", "beta", "rc", "release")
SMOKE_TIMEOUT = 180  # seconds


class ReleaseError(Exception):
    pass


def step(text: str) -> None:
    print(f"\n== {text}", flush=True)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def git_ok(*args: str) -> bool:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False).returncode == 0


def project_version() -> str:
    with open(ROOT / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["project"]["version"]


def platform_tag() -> str:
    if sys.platform == "win32":
        return "win64" if sys.maxsize > 2**32 else "win32"
    return "macos" if sys.platform == "darwin" else "linux"


def check_version(version: str, channel: str) -> None:
    """A staged build's version must be well formed and match its channel."""
    match = VERSION_RE.match(version)
    if not match:
        raise ReleaseError(
            f"pyproject.toml version {version!r} should look like 0.2.0, 0.2.0a1, 0.2.0b1 or 0.2.0rc1"
        )
    if channel == "dev":
        return
    implied = CHANNEL_OF_SUFFIX[match.group(1)]
    if implied != channel:
        raise ReleaseError(
            f"version {version} is a {implied} version, not {channel}. Set the version in "
            f"pyproject.toml first (e.g. {example_version(version, channel)}) and commit it."
        )


def example_version(version: str, channel: str) -> str:
    base = re.match(r"^\d+\.\d+\.\d+", version).group(0)
    return {"alpha": f"{base}a1", "beta": f"{base}b1", "rc": f"{base}rc1"}.get(channel, base)


def check_tree(version: str, channel: str, allow_dirty: bool) -> tuple[str, bool]:
    """(short commit, dirty). Staged builds must come from a committed tree and a new version."""
    commit = git("rev-parse", "--short=7", "HEAD")
    dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    if channel != "dev":
        if dirty and not allow_dirty:
            raise ReleaseError(
                "the git tree has uncommitted changes. A shared build must be reproducible from a "
                "commit: commit first (or pass --allow-dirty if you really mean it)."
            )
        tag = f"v{version}"
        if git_ok("rev-parse", "-q", "--verify", f"refs/tags/{tag}"):
            tagged = git("rev-list", "-n", "1", tag)
            if tagged != git("rev-parse", "HEAD"):
                raise ReleaseError(
                    f"{tag} was already released from another commit. Bump the version in "
                    f"pyproject.toml (e.g. the next a/b/rc number) and commit it."
                )
    return commit, dirty


def run_tests() -> None:
    step("Running the tests (beatability included, about a minute)")
    result = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT, check=False)
    if result.returncode != 0:
        raise ReleaseError("tests failed; not building")


def write_build_info(version: str, channel: str, commit: str, built: str) -> None:
    BUILD_INFO.write_text(
        '"""Written by tools/release.py for a packaged build. Not committed."""\n\n'
        f"VERSION = {version!r}\nCHANNEL = {channel!r}\nCOMMIT = {commit!r}\nBUILT = {built!r}\n",
        encoding="utf-8",
    )


def pyinstaller(onefile: bool) -> Path:
    """Build and return the folder that gets zipped (it holds GoopSim.exe)."""
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        raise ReleaseError("PyInstaller isn't installed: uv sync --extra build") from None
    step("Building with PyInstaller")
    bundle = BUNDLE_PARENT / APP
    shutil.rmtree(bundle, ignore_errors=True)
    distpath = WORK / "onefile" if onefile else BUNDLE_PARENT
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--log-level",
        "WARN",
        "--name",
        APP,
        "--windowed",  # no console window
        "--onefile" if onefile else "--onedir",
        "--paths",
        str(SRC),
        "--collect-submodules",
        "goop_sim",  # saves are pickles: every class must be importable
        "--workpath",
        str(WORK),
        "--specpath",
        str(WORK),
        "--distpath",
        str(distpath),
        str(SRC / "goop_sim" / "__main__.py"),
    ]
    assets = ROOT / "assets"
    if any(p.is_file() for p in assets.rglob("*")):
        cmd[-1:-1] = ["--add-data", f"{assets}{os.pathsep}assets"]
    if subprocess.run(cmd, cwd=ROOT, check=False).returncode != 0:
        raise ReleaseError("PyInstaller failed")
    if onefile:
        bundle.mkdir(parents=True)
        exe_name = APP + (".exe" if sys.platform == "win32" else "")
        shutil.copy2(distpath / exe_name, bundle / exe_name)
    return bundle


def executable(bundle: Path) -> Path:
    return bundle / (APP + (".exe" if sys.platform == "win32" else ""))


def smoke_test(bundle: Path) -> None:
    """Run the built game headless through every screen. Catches modules PyInstaller missed."""
    step("Smoke-testing the built executable")
    log = ROOT / "build" / "smoke.log"
    log.unlink(missing_ok=True)
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", GOOP_SMOKE_LOG=str(log))
    try:
        result = subprocess.run(
            [str(executable(bundle)), "--smoke-test"], env=env, timeout=SMOKE_TIMEOUT, check=False
        )
    except subprocess.TimeoutExpired:
        raise ReleaseError(
            f"the built game didn't finish its smoke test in {SMOKE_TIMEOUT}s (an error dialog "
            "may be open; run the exe with --smoke-test by hand to see it)"
        ) from None
    if result.returncode != 0:
        detail = log.read_text(encoding="utf-8") if log.exists() else "(no smoke log was written)"
        raise ReleaseError(f"the built game failed its smoke test (exit {result.returncode}):\n{detail}")
    print("smoke test passed")


def previous_tag(version: str) -> str | None:
    try:
        return git("describe", "--tags", "--abbrev=0", "--match", "v*", "--exclude", f"v{version}", "HEAD")
    except subprocess.CalledProcessError:
        return None


def release_notes(
    name: str, version: str, channel: str, commit: str, dirty: bool, built: str, sha: str
) -> str:
    prev = previous_tag(version)
    span = f"{prev}..HEAD" if prev else "HEAD"
    log = git("log", span, "--no-merges", "--pretty=format:- %s (%h)", *([] if prev else ["-n", "25"]))
    since = f"Changes since {prev}" if prev else "Recent changes"
    return (
        f"# Goop Sim {version} ({channel})\n\n"
        f"- File: `{name}.zip`\n- Commit: `{commit}`{' (with uncommitted changes)' if dirty else ''}\n"
        f"- Built: {built}\n- SHA-256: `{sha}`\n\n"
        "## What to try this round\n\n"
        "- (Write what you want playtesters to focus on before sharing this.)\n\n"
        "## Known issues\n\n- (none listed)\n\n"
        f"## {since}\n\n{log or '- (no commits)'}\n"
    )


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def package(
    bundle: Path, name: str, version: str, channel: str, commit: str, dirty: bool, built: str
) -> Path:
    step("Packaging")
    readme = Template(README.read_text(encoding="utf-8")).safe_substitute(
        version=version, channel=channel, commit=commit + ("-dirty" if dirty else ""), built=built
    )
    (bundle / "README-PLAYTEST.txt").write_text(
        readme.replace("\n", "\r\n") if sys.platform == "win32" else readme, encoding="utf-8", newline=""
    )
    OUT.mkdir(parents=True, exist_ok=True)
    zip_path = OUT / f"{name}.zip"
    zip_path.unlink(missing_ok=True)
    shutil.make_archive(str(OUT / name), "zip", root_dir=bundle.parent, base_dir=bundle.name)
    digest = sha256(zip_path)
    (OUT / f"{name}.sha256").write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
    (OUT / f"{name}-notes.md").write_text(
        release_notes(name, version, channel, commit, dirty, built, digest), encoding="utf-8"
    )
    return zip_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--channel", choices=CHANNELS, default="dev")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="a single GoopSim.exe (slower to start, more antivirus false alarms) instead of a folder",
    )
    parser.add_argument("--skip-tests", action="store_true", help="dev builds only")
    parser.add_argument(
        "--allow-dirty", action="store_true", help="let a staged build include uncommitted changes"
    )
    parser.add_argument(
        "--tag", action="store_true", help="after a staged build succeeds, tag the commit v<version>"
    )
    args = parser.parse_args(argv)

    try:
        version = project_version()
        check_version(version, args.channel)
        if args.skip_tests and args.channel != "dev":
            raise ReleaseError("staged builds always run the tests")
        if args.tag and args.channel == "dev":
            raise ReleaseError("dev builds aren't tagged")
        commit, dirty = check_tree(version, args.channel, args.allow_dirty)
        built = time.strftime("%Y-%m-%d %H:%M")
        stamp = commit + ("-dirty" if dirty else "")
        if args.channel == "dev":
            name = f"{APP}-{version}-dev-{stamp}-{platform_tag()}"
        else:
            name = f"{APP}-{version}-{platform_tag()}"
        print(f"Building {name} ({args.channel})")

        if not args.skip_tests:
            run_tests()
        write_build_info(version, args.channel, stamp, built)
        try:
            bundle = pyinstaller(args.onefile)
        finally:
            BUILD_INFO.unlink(missing_ok=True)  # a source checkout stays a dev build
        smoke_test(bundle)
        zip_path = package(bundle, name, version, args.channel, commit, dirty, built)

        if args.tag:
            step(f"Tagging v{version}")
            if not git_ok("rev-parse", "-q", "--verify", f"refs/tags/v{version}"):
                git("tag", "-a", f"v{version}", "-m", f"Goop Sim {version} ({args.channel})")
    except ReleaseError as exc:
        print(f"\nRELEASE FAILED: {exc}", file=sys.stderr)
        return 1

    size = zip_path.stat().st_size / 1e6
    print(f"\nBuilt {zip_path.relative_to(ROOT)} ({size:.1f} MB)")
    print(f"Notes: {(OUT / (name + '-notes.md')).relative_to(ROOT)}  (fill in 'What to try' before sharing)")
    if args.tag:
        print(f"Tagged v{version} locally. Push it when you share the build:  git push origin v{version}")
    elif args.channel != "dev":
        print("Not tagged (pass --tag to tag the commit).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

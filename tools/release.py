"""Build a shareable Goop Sim executable for playtesting.

    .venv\\Scripts\\python tools\\release.py                    # dev build of the current commit
    .venv\\Scripts\\python tools\\release.py --channel alpha --tag

Channels (see docs/RELEASING.md):
    dev      any commit, for your own machine. Not for sharing.
    alpha    version like 0.2.0a1. Small trusted group; expect breakage.
    beta     version like 0.2.0b1. Wider playtest; feature-complete for the milestone.
    rc       version like 0.2.0rc1. Release candidate.
    release  version like 0.2.0.

Every build is made from a clean git worktree of one commit (HEAD, or --ref), never from the
checkout itself, so uncommitted edits (yours or another session's) can't get into a build and
every zip matches its commit exactly. In that worktree it runs the tests (beatability included),
stamps the version/channel/commit into the game, builds with PyInstaller, checks the bundle was
built from the worktree, runs the built exe headless with --smoke-test, and zips it with a
playtest README, release notes and a SHA-256 into dist/releases/. Staged channels (everything but
dev) need a version in the commit's pyproject.toml that matches the channel and hasn't been
released from another commit, and can't skip the tests; --tag then tags the commit v<version>.
"""

import argparse
import ast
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
WORKTREE = ROOT / "build" / "release-src"  # the clean checkout each build is made from
WORK = ROOT / "build" / "pyinstaller"
BUNDLE_PARENT = ROOT / "build" / "dist"
OUT = ROOT / "dist" / "releases"
APP = "GoopSim"

PLACEHOLDER = "(Write what you want playtesters to focus on before sharing this.)"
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
    """The version in the checkout's pyproject.toml."""
    with open(ROOT / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["project"]["version"]


def resolve(ref: str) -> tuple[str, str]:
    """(full sha, 7-character sha) of the commit `ref` names."""
    if not git_ok("rev-parse", "-q", "--verify", f"{ref}^{{commit}}"):
        raise ReleaseError(f"{ref!r} isn't a commit")
    sha = git("rev-parse", f"{ref}^{{commit}}")
    return sha, sha[:7]


def version_at(sha: str) -> str:
    """The version in pyproject.toml as committed in `sha`."""
    return tomllib.loads(git("show", f"{sha}:pyproject.toml"))["project"]["version"]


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
            f"version {version} is for the {implied} channel, not {channel}. Set the version in "
            f"pyproject.toml first (e.g. {example_version(version, channel)}) and commit it."
        )


def example_version(version: str, channel: str) -> str:
    base = re.match(r"^\d+\.\d+\.\d+", version).group(0)
    return {"alpha": f"{base}a1", "beta": f"{base}b1", "rc": f"{base}rc1"}.get(channel, base)


def check_tag(version: str, channel: str, sha: str) -> None:
    """A staged version can only ever be released from one commit."""
    tag = f"v{version}"
    released = channel != "dev" and git_ok("rev-parse", "-q", "--verify", f"refs/tags/{tag}")
    if released and git("rev-list", "-n", "1", tag) != sha:
        raise ReleaseError(
            f"{tag} was already released from another commit. Bump the version in "
            f"pyproject.toml (e.g. the next a/b/rc number) and commit it."
        )


def note_uncommitted(sha: str) -> None:
    """Say so when the checkout has changes the build won't include."""
    if sha != git("rev-parse", "HEAD"):
        return
    changed = [
        line for line in git("status", "--porcelain", "--untracked-files=no").splitlines() if line.strip()
    ]
    if changed:
        print(
            f"Note: {len(changed)} changed file(s) in the checkout are not committed, so they are not in "
            f"this build. It builds commit {sha[:7]} only."
        )


def remove_worktree() -> None:
    if WORKTREE.exists():
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(WORKTREE)],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )
        shutil.rmtree(WORKTREE, ignore_errors=True)
    subprocess.run(["git", "worktree", "prune"], cwd=ROOT, capture_output=True, check=False)


def make_worktree(sha: str) -> Path:
    """A fresh, clean checkout of `sha` in build/release-src."""
    step(f"Checking out {sha[:7]} in a clean worktree")
    remove_worktree()  # left over from a build that was killed
    WORKTREE.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["git", "worktree", "add", "--detach", str(WORKTREE), sha],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ReleaseError(f"couldn't create the build worktree:\n{result.stderr.strip()}")
    return WORKTREE


def run_tests(src_root: Path) -> None:
    step("Running the tests (beatability included, about two minutes)")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=src_root, check=False
    )
    if result.returncode != 0:
        raise ReleaseError("tests failed; not building")


def write_build_info(src_root: Path, version: str, channel: str, commit: str, built: str) -> None:
    (src_root / "src" / "goop_sim" / "_build_info.py").write_text(
        '"""Written by tools/release.py for a packaged build. Not committed."""\n\n'
        f"VERSION = {version!r}\nCHANNEL = {channel!r}\nCOMMIT = {commit!r}\nBUILT = {built!r}\n",
        encoding="utf-8",
    )


def pyinstaller(onefile: bool, src_root: Path) -> Path:
    """Build and return the folder that gets zipped (it holds GoopSim.exe)."""
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        raise ReleaseError("PyInstaller isn't installed: uv sync --extra build") from None
    step("Building with PyInstaller")
    bundle = BUNDLE_PARENT / APP
    shutil.rmtree(bundle, ignore_errors=True)
    distpath = WORK / "onefile" if onefile else BUNDLE_PARENT
    src = src_root / "src"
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
        str(src),
        "--collect-submodules",
        "goop_sim",  # saves are pickles: every class must be importable
        "--workpath",
        str(WORK),
        "--specpath",
        str(WORK),
        "--distpath",
        str(distpath),
        str(src / "goop_sim" / "__main__.py"),
    ]
    assets = src_root / "assets"
    if assets.is_dir() and any(p.is_file() for p in assets.rglob("*")):
        cmd[-1:-1] = ["--add-data", f"{assets}{os.pathsep}assets"]
    if subprocess.run(cmd, cwd=src_root, check=False).returncode != 0:
        raise ReleaseError("PyInstaller failed")
    if onefile:
        bundle.mkdir(parents=True)
        exe_name = APP + (".exe" if sys.platform == "win32" else "")
        shutil.copy2(distpath / exe_name, bundle / exe_name)
    return bundle


def check_bundle_source(src_root: Path) -> None:
    """Every goop_sim module in the bundle must come from the worktree. The project is installed
    in editable mode, which puts the checkout's own src/ on sys.path too."""
    _pyz, entries = ast.literal_eval((WORK / APP / "PYZ-00.toc").read_text(encoding="utf-8"))
    src = (src_root / "src").resolve()
    ours = [
        (name, Path(path))
        for name, path, _kind in entries
        if name == "goop_sim" or name.startswith("goop_sim.")
    ]
    if "goop_sim._build_info" not in {name for name, _ in ours}:
        raise ReleaseError(
            "the bundle has no goop_sim._build_info, so it wasn't built from the stamped worktree"
        )
    stray = [f"{name} <- {path}" for name, path in ours if not path.resolve().is_relative_to(src)]
    if stray:
        raise ReleaseError(
            "these modules were bundled from outside the build worktree:\n  " + "\n  ".join(stray)
        )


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


def previous_tag(version: str, sha: str) -> str | None:
    try:
        return git("describe", "--tags", "--abbrev=0", "--match", "v*", "--exclude", f"v{version}", sha)
    except subprocess.CalledProcessError:
        return None


def release_notes(name: str, version: str, channel: str, sha: str, built: str, digest: str) -> str:
    prev = previous_tag(version, sha)
    span = f"{prev}..{sha}" if prev else sha
    log = git("log", span, "--no-merges", "--pretty=format:- %s (%h)", *([] if prev else ["-n", "25"]))
    since = f"Changes since {prev}" if prev else "Recent changes"
    return (
        f"# Goop Sim {version} ({channel})\n\n"
        f"- File: `{name}.zip`\n- Commit: `{sha[:7]}`\n"
        f"- Built: {built}\n- SHA-256: `{digest}`\n\n"
        "## What to try this round\n\n"
        f"- {PLACEHOLDER}\n\n"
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
    bundle: Path, src_root: Path, name: str, version: str, channel: str, sha: str, built: str
) -> Path:
    step("Packaging")
    template = src_root / "packaging" / "README-PLAYTEST.txt"
    readme = Template(template.read_text(encoding="utf-8")).safe_substitute(
        version=version, channel=channel, commit=sha[:7], built=built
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
        release_notes(name, version, channel, sha, built, digest), encoding="utf-8"
    )
    return zip_path


def channel_of(version: str) -> str:
    match = VERSION_RE.match(version)
    if not match:
        raise ReleaseError(f"{version!r} isn't a version like 0.2.0a1")
    return CHANNEL_OF_SUFFIX[match.group(1)]


def release_assets(version: str, out: Path = OUT) -> tuple[Path, Path, Path]:
    """(zip, .sha256, notes) of a finished staged build, checked: the zip still matches its
    checksum and the notes' 'What to try' placeholder has been replaced."""
    name = f"{APP}-{version}-{platform_tag()}"
    zip_path, sha_path, notes = out / f"{name}.zip", out / f"{name}.sha256", out / f"{name}-notes.md"
    missing = [p.name for p in (zip_path, sha_path, notes) if not p.exists()]
    if missing:
        raise ReleaseError(
            f"no finished build of {version} in {out} (missing {', '.join(missing)}). Build it "
            f"first: tools\\release.py --channel {channel_of(version)} --tag"
        )
    if sha256(zip_path) != sha_path.read_text(encoding="utf-8").split()[0]:
        raise ReleaseError(f"{zip_path.name} doesn't match its .sha256; rebuild it")
    if PLACEHOLDER in notes.read_text(encoding="utf-8"):
        raise ReleaseError(f"fill in 'What to try this round' in {notes} before publishing")
    return zip_path, sha_path, notes


def github_commands(version: str, zip_path: Path, sha_path: Path, notes: Path) -> list[list[str]]:
    """Push the tag, then make the GitHub release from it (a pre-release unless it's a release)."""
    channel = channel_of(version)
    tag = f"v{version}"
    title = f"Goop Sim {version}" + ("" if channel == "release" else f" ({channel})")
    create = [
        "gh",
        "release",
        "create",
        tag,
        str(zip_path),
        str(sha_path),
        "--verify-tag",
        "--title",
        title,
        "--notes-file",
        str(notes),
    ]
    if channel != "release":
        create.append("--prerelease")
    return [["git", "push", "origin", f"refs/tags/{tag}"], create]


def publish(version: str, dry_run: bool) -> None:
    """--github: put a finished, tagged staged build on GitHub Releases. Dev builds are never tagged,
    so they can't get here."""
    tag = f"v{version}"
    if not git_ok("rev-parse", "-q", "--verify", f"refs/tags/{tag}"):
        raise ReleaseError(
            f"{tag} isn't tagged here. Build it with --channel {channel_of(version)} --tag first."
        )
    commands = github_commands(version, *release_assets(version))
    if dry_run:
        step(f"Would publish {tag} (dry run, nothing sent)")
        for cmd in commands:
            print("  " + subprocess.list2cmdline(cmd))
        return
    if not shutil.which("gh"):
        raise ReleaseError(
            "publishing needs the GitHub CLI. Install it (winget install --id GitHub.cli), "
            "open a new terminal, and sign in with: gh auth login"
        )
    if subprocess.run(["gh", "auth", "status"], cwd=ROOT, capture_output=True, check=False).returncode != 0:
        raise ReleaseError("the GitHub CLI isn't signed in: gh auth login")
    if (
        subprocess.run(["gh", "release", "view", tag], cwd=ROOT, capture_output=True, check=False).returncode
        == 0
    ):
        raise ReleaseError(f"GitHub already has a release {tag}")
    for cmd in commands:
        step(subprocess.list2cmdline(cmd[:4]))
        if subprocess.run(cmd, cwd=ROOT, check=False).returncode != 0:
            raise ReleaseError(f"{cmd[0]} failed; nothing after it was run")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--channel", choices=CHANNELS, default="dev")
    parser.add_argument("--ref", default="HEAD", help="the commit, branch or tag to build (default HEAD)")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="a single GoopSim.exe (slower to start, more antivirus false alarms) instead of a folder",
    )
    parser.add_argument("--skip-tests", action="store_true", help="dev builds only")
    parser.add_argument(
        "--tag", action="store_true", help="after a staged build succeeds, tag the commit v<version>"
    )
    parser.add_argument(
        "--github",
        metavar="VERSION",
        help="don't build: push tag v<VERSION> and make its GitHub (pre-)release from the finished "
        "build in dist/releases (fill in its notes first)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="with --github: check everything, print the commands"
    )
    args = parser.parse_args(argv)

    if args.github:
        try:
            publish(args.github, args.dry_run)
        except ReleaseError as exc:
            print(f"\nPUBLISH FAILED: {exc}", file=sys.stderr)
            return 1
        if not args.dry_run:
            print(f"\nPublished v{args.github} on GitHub.")
        return 0

    try:
        sha, short = resolve(args.ref)
        version = version_at(sha)
        check_version(version, args.channel)
        if args.skip_tests and args.channel != "dev":
            raise ReleaseError("staged builds always run the tests")
        if args.tag and args.channel == "dev":
            raise ReleaseError("dev builds aren't tagged")
        check_tag(version, args.channel, sha)
        built = time.strftime("%Y-%m-%d %H:%M")
        if args.channel == "dev":
            name = f"{APP}-{version}-dev-{short}-{platform_tag()}"
        else:
            name = f"{APP}-{version}-{platform_tag()}"
        print(f"Building {name} ({args.channel}) from commit {short}")
        note_uncommitted(sha)

        try:
            src_root = make_worktree(sha)
            if not args.skip_tests:
                run_tests(src_root)
            write_build_info(src_root, version, args.channel, short, built)
            bundle = pyinstaller(args.onefile, src_root)
            check_bundle_source(src_root)
            smoke_test(bundle)
            zip_path = package(bundle, src_root, name, version, args.channel, sha, built)
        finally:
            remove_worktree()

        if args.tag:
            step(f"Tagging v{version}")
            if not git_ok("rev-parse", "-q", "--verify", f"refs/tags/v{version}"):
                git("tag", "-a", f"v{version}", "-m", f"Goop Sim {version} ({args.channel})", sha)
    except ReleaseError as exc:
        print(f"\nRELEASE FAILED: {exc}", file=sys.stderr)
        return 1

    size = zip_path.stat().st_size / 1e6
    print(f"\nBuilt {zip_path.relative_to(ROOT)} ({size:.1f} MB) from commit {short}")
    print(f"Notes: {(OUT / (name + '-notes.md')).relative_to(ROOT)}  (fill in 'What to try' before sharing)")
    if args.tag:
        print(
            f"Tagged v{version} locally. After filling in the notes, publish with:  "
            f"tools\\release.py --github {version}"
        )
    elif args.channel != "dev":
        print("Not tagged (pass --tag to tag the commit).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

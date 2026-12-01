# Releasing playtest builds

How Goop Sim becomes a zip a playtester can unzip and run, and how builds move through stages.
The whole pipeline is one script: `tools/release.py`.

## One-time setup

```
uv sync --extra build
```

A plain `uv sync` later removes it again; run this one instead while you make builds. That adds
PyInstaller, which bundles Python, pygame-ce and the game into a folder with
`GoopSim.exe`. Players need nothing installed.

## Channels

| Channel   | Version in `pyproject.toml` | Who gets it                     | Promise                                        |
|-----------|-----------------------------|---------------------------------|------------------------------------------------|
| `dev`     | anything                    | you                             | none; any state of the tree                    |
| `alpha`   | `0.2.0a1`, `0.2.0a2`, ...   | 2-5 trusted testers             | it starts; things may be broken or unbalanced  |
| `beta`    | `0.2.0b1`, ...              | the wider playtest group        | the milestone's features are in; tuning only   |
| `rc`      | `0.2.0rc1`, ...             | everyone, as the final check    | ships unchanged unless a blocker turns up      |
| `release` | `0.2.0`                     | public                          | stable                                         |

Versions follow PEP 440: `a` = alpha, `b` = beta, `rc` = release candidate, none = release. A
staged build's version must match its channel and can't be reused once tagged, so each build a
tester holds maps to exactly one commit.

A milestone goes: `0.2.0a1`, `0.2.0a2` (fixes from alpha feedback), `0.2.0b1` (feature freeze),
`0.2.0b2`, `0.2.0rc1`, `0.2.0`. Then the next milestone starts at `0.3.0a1`.

## Making a build

Dev build of whatever is checked out (uncommitted changes allowed, named `-dirty`):

```
.venv\Scripts\python tools\release.py
```

Staged build:

1. Set `version` in `pyproject.toml` (e.g. `0.2.0a1`) and commit it.
2. `.venv\Scripts\python tools\release.py --channel alpha --tag`
3. Open `dist\releases\GoopSim-0.2.0a1-win64-notes.md` and fill in "What to try this round".
4. `git push origin v0.2.0a1`
5. Share `dist\releases\GoopSim-0.2.0a1-win64.zip` with the notes (see Sharing below).

The script refuses a staged build when the tree has uncommitted changes, the version doesn't
match the channel, or the version was already tagged on another commit.

### What the script does

1. Checks the version, channel and git tree.
2. Runs the full test suite, beatability included. A staged build can't skip it; a dev build can
   with `--skip-tests`.
3. Writes `src/goop_sim/_build_info.py` (version, channel, commit, build time). It is git-ignored
   and deleted after the build, so a source checkout always reports `dev`.
4. Runs PyInstaller: windowed (no console), one folder, all of `goop_sim` collected (saves are
   pickles, so every class has to be importable). Work files go to `build\`.
5. Runs the built `GoopSim.exe --smoke-test` headless. It goes through the title screen, a new
   run, the store and a save/load round trip, saving to a temp folder. A module PyInstaller
   missed fails the build here instead of on a tester's first launch. On failure the traceback
   comes from `build\smoke.log`.
6. Adds `README-PLAYTEST.txt` (from `packaging/README-PLAYTEST.txt`), then writes the zip, a
   `.sha256` and a notes file to `dist\releases\`. The notes list the commits since the
   previous tag.
7. With `--tag`, makes an annotated tag `v<version>`. It doesn't push.

`--onefile` makes a single `GoopSim.exe` instead of a folder. It's easier to send, but it
unpacks itself on every launch (slower start) and antivirus flags it more often. The folder zip
is the default.

## What testers see

- The title screen's bottom-right corner shows the build (e.g. `v0.2.0a1 ALPHA · 1a2b3c4`).
  Ask for it in every bug report.
- `GoopSim.exe --version` prints the same line.
- Saves and settings stay in `%APPDATA%\goop_sim`, so unzipping a new build keeps them. When
  `SAVE_VERSION` changes, older saves show as incompatible on the LOAD screen. Mention it in
  the notes if a build does that.
- An uncaught exception writes `%APPDATA%\goop_sim\crash.log` (with the build line, Python and
  OS) and a message box tells the player where it is. Running from source re-raises as usual.

## Sharing

The build isn't code-signed, so Windows SmartScreen says "Windows protected your PC" on first
launch; testers click "More info", then "Run anyway". The playtest README says so. Signing
costs money and only matters for a public release.

Ways to hand out the zip, simplest first:

- **Direct**: Discord, Google Drive or OneDrive link. Fine for an alpha group of a few people.
- **GitHub Releases**: push the tag, make a release from it, tick "pre-release" for alpha, beta
  and rc, attach the zip and paste the notes. Testers need access to the repo if it's private.
- **itch.io** (best for a growing group): a restricted project page with download keys or a
  password, and itch's `butler` tool pushing to one channel per stage
  (`butler push dist\releases\GoopSim-0.2.0b1-win64.zip <user>/goop-sim:windows-beta --userversion 0.2.0b1`).
  The itch app updates testers automatically and butler only uploads what changed.

## Later

- Assets: `assets\` is empty today. Once it has files, the script bundles them, but the game
  must load them via a path that works frozen (`sys._MEIPASS` when `sys.frozen`, else the repo).
- An icon (`--icon`) and a Windows version resource (`--version-file`) for the exe.
- A GitHub Actions workflow that runs this script on `windows-latest` when a `v*` tag is pushed
  and attaches the zip to a pre-release.
- macOS/Linux builds: PyInstaller can't cross-compile, so each needs its own machine or CI
  runner. The script already names zips by platform.

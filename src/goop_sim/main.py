import argparse
import os
import sys
import traceback

from goop_sim import version


def smoke_test() -> None:
    """--smoke-test: run every screen headless and exit 0, or exit 1 with the traceback written to
    GOOP_SMOKE_LOG (a packaged build has no console to print it to)."""
    from goop_sim import smoke

    try:
        smoke.run()
    except Exception:
        log = os.environ.get("GOOP_SMOKE_LOG")
        if log:
            with open(log, "w", encoding="utf-8") as f:
                f.write(f"{version.describe()}\n\n{traceback.format_exc()}")
        if sys.stderr is not None:
            traceback.print_exc()
        sys.exit(1)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="goop_sim", description="Chemical engineering roguelike.")
    parser.add_argument("--seed", type=int, help="skip the title screen and start a new run with this seed")
    parser.add_argument("--new", action="store_true", help="skip the title screen and start a new random run")
    parser.add_argument("--windowed", action="store_true", help="start in a window instead of fullscreen")
    parser.add_argument("--version", action="version", version=version.describe())
    parser.add_argument(
        "--smoke-test", action="store_true", help=argparse.SUPPRESS
    )  # used by tools/release.py
    args = parser.parse_args(argv)

    if args.smoke_test:
        smoke_test()
        return

    from goop_sim.game import Game

    title = (
        False if (args.new or args.seed is not None) else None
    )  # None: title screen, or the tutorial on a first launch
    try:
        Game(seed=args.seed, fullscreen=False if args.windowed else None, title=title).run()
    except Exception as exc:
        from goop_sim import crash

        path = crash.write(exc)
        if not getattr(sys, "frozen", False):
            raise  # running from source: the normal traceback is more useful
        crash.tell_player(path)
        sys.exit(1)


if __name__ == "__main__":
    main()

import argparse

import pygame

from goop_sim.game import Game


class _FrameLimitedGame(Game):
    """A Game that quits by itself after a number of frames, for the launch smoke test."""

    def __init__(self, frames: int, **kwargs) -> None:
        super().__init__(**kwargs)
        self.frames_left = frames

    def present(self) -> None:
        super().present()
        self.frames_left -= 1
        if self.frames_left <= 0:
            pygame.event.post(pygame.event.Event(pygame.QUIT))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="goop_sim", description="Chemical engineering roguelike.")
    parser.add_argument(
        "--frames", type=int, metavar="N", help="quit after N frames (the launch smoke test uses this)"
    )
    args = parser.parse_args(argv)
    game = Game() if args.frames is None else _FrameLimitedGame(args.frames)
    game.run()


if __name__ == "__main__":
    main()

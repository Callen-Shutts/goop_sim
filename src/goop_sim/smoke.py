"""`GoopSim.exe --smoke-test`: start the game headless, run the title screen, a new run, the store
and a save/load round trip for a few frames each, then exit 0. tools/release.py runs this on
every packaged build, so a module PyInstaller missed fails the build instead of a playtester's
first launch. Saves go to a temporary folder, never the player's own."""

import os
import shutil
import sys
import tempfile

SMOKE_SEED = 12345


def _frames(game, n: int) -> None:
    import pygame

    for _ in range(n):
        for event in pygame.event.get():
            game.handle_event(event)
        game.update(1 / 60)
        game.draw()
        game.present()


def run(frames: int = 60) -> None:
    """Raises on any failure; returns normally if every screen ran."""
    keys = ("SDL_VIDEODRIVER", "SDL_AUDIODRIVER", "GOOP_DATA_DIR")
    saved_env = {k: os.environ.get(k) for k in keys}
    folder = tempfile.mkdtemp(prefix="goop_smoke_")
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    os.environ["GOOP_DATA_DIR"] = folder
    try:
        import pygame

        from goop_sim import music
        from goop_sim.game import Game
        from goop_sim.scenes.store import StoreScene

        # A packaged build and a checkout carry the soundtrack; a plain wheel install doesn't (the
        # files live outside the package) and plays without music.
        has_music = getattr(sys, "frozen", False) or music.music_dir().is_dir()
        if has_music:
            for name in {t for tracks in music.PLAYLISTS.values() for t in tracks}:
                if not music.track_path(name).is_file():
                    raise RuntimeError(f"missing music: {music.track_path(name)}")
        game = Game(fullscreen=False, title=True)
        try:
            _frames(game, frames)  # title screen
            if has_music and pygame.mixer.get_init() and game.music.track is None:
                raise RuntimeError("the title music didn't start")
            game.start_tutorial()
            _frames(game, frames)  # the tutorial and its guide
            game.new_run(SMOKE_SEED)
            _frames(game, frames)  # the plant
            game.change_scene(StoreScene(game, game.run_state))
            _frames(game, frames)  # the store
            error = game.save_to("slot1") or game.load_slot("slot1")
            if error:
                raise RuntimeError(f"save/load round trip failed: {error}")
            _frames(game, frames)
            game.to_title()
            _frames(game, frames)
        finally:
            pygame.quit()
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(folder, ignore_errors=True)

"""The soundtrack player: right piece on each screen, fades, volume, and no audio is never an error."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from goop_sim import music, prefs, settings  # noqa: E402
from goop_sim.game import Game  # noqa: E402
from goop_sim.scenes import play, store  # noqa: E402
from goop_sim.scenes.store import StoreScene  # noqa: E402
from goop_sim.ui import volume  # noqa: E402


@pytest.fixture
def game():
    g = Game(fullscreen=False, title=True)
    pygame.display.set_mode(settings.MIN_SIZE)
    g.apply_size()
    yield g
    play.relayout(*settings.MIN_SIZE)
    store.relayout(*settings.MIN_SIZE)
    pygame.quit()


def key(g, k):
    g.handle_event(pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode=""))


def click(g, pos):
    g.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1))


def test_every_track_is_there():
    for tracks in music.PLAYLISTS.values():
        for name in tracks:
            assert music.track_path(name).stat().st_size > 100_000


def test_each_screen_has_its_music_and_the_plant_takes_turns(game):
    game.update(0.01)
    assert game.music.track == "cold_start"
    game.new_run(1)
    game.update(music.FADE_SECONDS / 2)
    assert game.music.track == "cold_start"  # fading out
    game.update(music.FADE_SECONDS)
    assert game.music.track == "steady_state"
    game.change_scene(StoreScene(game, game.run_state))
    game.update(music.FADE_SECONDS * 2)
    assert game.music.track == "spot_price"
    game.new_run(2)
    game.update(music.FADE_SECONDS * 2)
    assert game.music.track == "reflux"
    pygame.mixer.music.stop()  # the piece ends: a pause, then the next one
    game.update(0.01)
    assert game.music.track is None
    game.update(music.GAP_SECONDS)
    assert game.music.track == "residence_time"
    game.to_title()  # opens with the main theme every time
    game.update(music.FADE_SECONDS * 2)
    assert game.music.track == "cold_start"


def test_the_pause_menu_keeps_the_music_and_sets_the_volume(game):
    game.new_run(1)
    game.update(0.01)
    game.open_menu()
    game.draw()
    click(game, volume.segment_rect(game.overlay.volume_pos(), 3).center)
    assert game.music.volume == 3 == prefs.load()["music_volume"] and game.overlay is not None
    key(game, pygame.K_m)
    assert game.music.volume == 0 == prefs.load()["music_volume"]
    game.draw()
    click(game, volume.mute_rect(game.overlay.volume_pos()).center)
    assert game.music.volume == 3
    game.update(0.01)
    assert game.music.track


def test_the_title_screen_has_the_volume_too(game):
    click(game, volume.segment_rect(game.scene.volume_pos(), 10).center)
    assert game.music.volume == 10
    game.draw()


def test_no_audio_device_or_missing_files_are_fine(game, monkeypatch, tmp_path):
    monkeypatch.setattr(music, "music_dir", lambda: tmp_path)
    game.update(0.01)
    assert game.music.track is None
    pygame.mixer.quit()
    game.new_run(1)
    game.update(5)
    key(game, pygame.K_m)
    assert game.music.track is None and game.music.volume == 0

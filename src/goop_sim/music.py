"""The soundtrack: which piece plays on which screen, with fades and a volume setting.

The files in assets/music are made by tools/soundtrack. No audio device or missing files just
means no music: nothing here ever stops the game.
"""

import sys
from pathlib import Path

import pygame

PLAYLISTS = {  # Scene.mood -> tracks, played in turn
    "title": ("cold_start", "control_room"),
    "plant": ("steady_state", "reflux", "residence_time"),
    "store": ("spot_price",),
}
MAX_VOLUME = 10
DEFAULT_VOLUME = 6
FADE_SECONDS = 1.2  # fading out when the screen changes
GAP_SECONDS = 5.0  # quiet between two pieces


def music_dir() -> Path:
    """assets/music: inside the bundle in a packaged build, else in the repository."""
    root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
    return root / "assets" / "music"


def track_path(name: str) -> Path:
    return music_dir() / f"{name}.mp3"


class Music:
    def __init__(self, volume: int = DEFAULT_VOLUME):
        self.volume = volume  # 0 (off) to MAX_VOLUME
        self.unmuted = volume or DEFAULT_VOLUME  # what un-muting goes back to
        self.mood: str | None = None
        self.track: str | None = None  # playing now, or fading out
        self.turn = dict.fromkeys(PLAYLISTS, 0)  # next track of each playlist
        self.fade = 1.0
        self.gap = 0.0

    def play(self, mood: str | None) -> None:
        """Change to a screen's music; the same mood carries on playing."""
        if mood != self.mood:
            self.mood = mood
            self.gap = 0.0
            if mood == "title":  # always opens with the main theme
                self.turn[mood] = 0

    def set_volume(self, volume: int) -> None:
        self.volume = max(0, min(MAX_VOLUME, volume))
        self.unmuted = self.volume or self.unmuted
        self._apply_volume()

    def update(self, dt: float) -> None:
        if not pygame.mixer.get_init():
            return
        if self.track and self.track not in PLAYLISTS.get(self.mood, ()):  # another screen's piece
            self.fade -= dt / FADE_SECONDS
            if self.fade > 0:
                self._apply_volume()
                return
            self._stop()
        elif self.track and self.fade < 1:  # came back before it had faded out
            self.fade = min(1.0, self.fade + dt / FADE_SECONDS)
            self._apply_volume()
        if self.track:
            if pygame.mixer.music.get_busy():
                return
            self.track = None
            self.gap = GAP_SECONDS
        self.gap -= dt
        if self.gap <= 0:
            self._start_next()

    def _start_next(self) -> None:
        tracks = PLAYLISTS.get(self.mood, ())
        if not tracks:
            return
        name = tracks[self.turn[self.mood] % len(tracks)]
        self.turn[self.mood] += 1
        self.fade = 1.0
        try:
            pygame.mixer.music.load(str(track_path(name)))
            self._apply_volume()
            pygame.mixer.music.play()
            self.track = name
        except (pygame.error, OSError):  # missing or unreadable: try the next one later
            self.gap = GAP_SECONDS

    def _stop(self) -> None:
        pygame.mixer.music.stop()
        pygame.mixer.music.unload()
        self.track = None

    def _apply_volume(self) -> None:
        if pygame.mixer.get_init():
            pygame.mixer.music.set_volume((self.volume / MAX_VOLUME) ** 1.6 * max(0.0, self.fade))

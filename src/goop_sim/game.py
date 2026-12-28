import pygame

from goop_sim import prefs, settings
from goop_sim.music import Music
from goop_sim.run import saves
from goop_sim.run.state import RunState
from goop_sim.scenes import play, store
from goop_sim.scenes.play import PlayScene

AUTO_LAYOUT_HEIGHT = 864  # the automatic UI scale aims for a layout about this tall


def auto_scale(height: int) -> float:
    """UI scale for a window `height` px tall, in quarter steps, aiming at a layout about
    AUTO_LAYOUT_HEIGHT tall: 1.25x on 1080p (text a comfortable size, more room than the old
    fixed 1280x720), 1.75x on 1440p, 2.5x on 4K; never below 1."""
    return max(1.0, round(height / AUTO_LAYOUT_HEIGHT * 4) / 4)


def layout_for(window: tuple[int, int], scale: float | None = None) -> tuple[tuple[int, int], float]:
    """(layout size, effective scale) for a window. The layout is the window divided by the UI
    scale, but never smaller than settings.MIN_SIZE: a window too small for that is drawn at
    MIN_SIZE (or the scale is lowered) and scaled to fit."""
    w, h = max(1, window[0]), max(1, window[1])
    s = auto_scale(h) if scale is None else scale
    min_w, min_h = settings.MIN_SIZE
    s = min(s, w / min_w, h / min_h)  # the layout must keep at least MIN_SIZE
    return (round(w / s), round(h / s)), s


_POS_EVENTS = (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP)


class Game:
    """Owns the window and the current scene. With a seed (or `title=False`) it goes straight
    into a new run; `title=True` starts on the title screen; by default (`title=None`, no seed)
    the very first launch opens the tutorial (see `first_launch`) and later ones the title screen."""

    def __init__(self, seed: int | None = None, fullscreen: bool | None = None, title: bool | None = None):
        pygame.mixer.pre_init(
            44100, -16, 2, 2048
        )  # a bigger buffer than the default, so a slow frame doesn't crackle
        pygame.init()
        saved = prefs.load()
        self.music = Music(saved["music_volume"])
        self.fullscreen = saved["fullscreen"] if fullscreen is None else fullscreen
        self.user_scale = saved["ui_scale"]  # None = automatic
        self.window = self._open_window()
        pygame.display.set_caption(settings.TITLE)
        self.clock = pygame.time.Clock()
        self.running = True
        self.frame = None  # layout-sized surface when the UI is scaled; None = draw straight to the window
        self.scale = 1.0
        self.scene = None
        self.run_state: RunState | None = None
        self.overlay = None  # the pause menu, drawn over the scene and given its events
        self.since_autosave = 0.0
        self.apply_size()
        if title is False or (title is None and seed is not None):
            self.new_run(seed)
        elif title is None and self.first_launch(saved):
            self.start_tutorial()
        else:
            self.to_title()

    @staticmethod
    def first_launch(saved_prefs: dict) -> bool:
        """Never started the tutorial and has no saves at all: a new player. Someone with saves
        from before the tutorial existed isn't sent into it."""
        return not saved_prefs.get("tutorial_seen") and all(
            info.status == "empty" for info in saves.list_slots()
        )

    # -- window -----------------------------------------------------------

    def _open_window(self) -> pygame.Surface:
        """Native resolution: fullscreen at the display's size, or a resizable window."""
        try:
            if self.fullscreen:
                return pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
            desk = (
                pygame.display.get_desktop_sizes()[0]
                if pygame.display.get_desktop_sizes()
                else settings.WINDOWED_SIZE
            )
            size = (
                min(settings.WINDOWED_SIZE[0], int(desk[0] * 0.9)),
                min(settings.WINDOWED_SIZE[1], int(desk[1] * 0.9)),
            )
            return pygame.display.set_mode(size, pygame.RESIZABLE)
        except pygame.error:  # e.g. headless drivers
            return pygame.display.set_mode(settings.MIN_SIZE)

    def apply_size(self) -> None:
        """Lay the screens out for the current window size and UI scale."""
        self.window = pygame.display.get_surface() or self.window
        (lw, lh), self.scale = layout_for(self.window.get_size(), self.user_scale)
        self.frame = None if (lw, lh) == self.window.get_size() else pygame.Surface((lw, lh))
        play.relayout(lw, lh)
        store.relayout(lw, lh)
        scene = getattr(self, "scene", None)
        if scene is not None and hasattr(scene, "on_resize"):
            scene.on_resize()
        if getattr(self, "overlay", None) is not None:
            self.overlay.on_resize()

    @property
    def layout_size(self) -> tuple[int, int]:
        return self.frame.get_size() if self.frame else self.window.get_size()

    def toggle_fullscreen(self) -> None:
        self.fullscreen = not self.fullscreen
        self.window = self._open_window()
        self.apply_size()
        prefs.save(fullscreen=self.fullscreen)

    def change_ui_scale(self, step: int) -> None:
        """Ctrl+Plus / Ctrl+Minus: bigger or smaller UI (0 = back to automatic)."""
        if step == 0:
            self.user_scale = None
        else:
            lo, hi = settings.UI_SCALE_RANGE
            current = self.scale if self.user_scale is None else self.user_scale
            self.user_scale = min(hi, max(lo, round((current + step * settings.UI_SCALE_STEP) * 4) / 4))
        self.apply_size()
        prefs.save(ui_scale=self.user_scale)
        say = getattr(self.scene, "say", None)
        if say:
            mode = "AUTO" if self.user_scale is None else f"{self.scale:g}x"
            w, h = self.layout_size
            say(f"UI scale {mode} ({w}x{h} layout)")

    def to_layout(self, event: pygame.event.Event) -> pygame.event.Event:
        """Mouse positions in window pixels -> layout pixels (when the UI is scaled)."""
        if self.frame is None or event.type not in _POS_EVENTS:
            return event
        sx = self.frame.get_width() / self.window.get_width()
        sy = self.frame.get_height() / self.window.get_height()
        data = dict(event.dict)
        data["pos"] = (int(event.pos[0] * sx), int(event.pos[1] * sy))
        if "rel" in data:
            data["rel"] = (event.rel[0] * sx, event.rel[1] * sy)
        return pygame.event.Event(event.type, data)

    def present(self) -> None:
        """Show the frame: drawn straight into the window, or scaled up (or down) to it."""
        if self.frame is not None:
            size = self.window.get_size()
            whole = abs(self.scale - round(self.scale)) < 1e-6 and size == (
                self.frame.get_width() * round(self.scale),
                self.frame.get_height() * round(self.scale),
            )
            (pygame.transform.scale if whole else pygame.transform.smoothscale)(self.frame, size, self.window)
        pygame.display.flip()

    # -- music ------------------------------------------------------------

    def set_music_volume(self, volume: int) -> None:
        self.music.set_volume(volume)
        prefs.save(music_volume=self.music.volume)

    def toggle_music(self) -> None:
        """M: music off, or back to the volume it had."""
        self.set_music_volume(0 if self.music.volume else self.music.unmuted)
        say = getattr(self.scene, "say", None)
        if say:
            say("Music on" if self.music.volume else "Music off")

    # -- run --------------------------------------------------------------

    def new_run(self, seed: int | None = None) -> None:
        self.run_state = RunState(seed)
        self.change_scene(PlayScene(self, self.run_state))

    def start_tutorial(self) -> None:
        """The guided tutorial mission (run/tutorial.py, scenes/tutorial.py). It is never saved,
        so it leaves the autosave and the save slots alone."""
        from goop_sim.run.tutorial import tutorial_run
        from goop_sim.scenes.tutorial import Guide

        prefs.save(tutorial_seen=True)  # started once: later launches open the title screen
        self.run_state = tutorial_run()
        scene = PlayScene(self, self.run_state)
        scene.guide = Guide(scene)
        self.change_scene(scene)

    def change_scene(self, scene) -> None:
        """Show `scene`. Entering a run's screen (a contract starting, the store opening, a run
        loaded) autosaves."""
        self.scene = scene
        self.overlay = None
        self.music.play(scene.mood)
        if hasattr(scene, "on_resize"):
            scene.on_resize()
        self.autosave()

    # -- saving -----------------------------------------------------------

    def save_record(self) -> dict | None:
        """What the current scene wants saved with the run; None when there is nothing to save
        (title screen, a run that is over)."""
        record = getattr(self.scene, "scene_record", None)
        return record() if record else None

    def save_to(self, slot: str) -> str | None:
        """Save the run on screen to `slot`. Returns an error message, or None if it worked."""
        record = self.save_record()
        if record is None:
            return "Nothing to save."
        try:
            saves.write(slot, self.scene.run, record)
        except OSError as exc:
            return f"Couldn't save: {exc.strerror or exc}"
        if slot == saves.AUTOSAVE:
            self.since_autosave = 0.0
        return None

    def autosave(self) -> None:
        if self.save_record() is not None:
            error = self.save_to(saves.AUTOSAVE)
            say = getattr(self.scene, "say", None)
            if error and say:
                say(error, False)

    def load_slot(self, slot: str) -> str | None:
        """Load a save and show the screen it was saved on. Returns an error message, or None."""
        from goop_sim.scenes.store import StoreScene
        from goop_sim.scenes.win import WinScene

        try:
            run, record = saves.load(slot)
        except saves.SaveError as exc:
            return str(exc)
        self.run_state = run
        kinds = {"store": StoreScene, "win": WinScene}
        scene = kinds.get(record.get("scene"), PlayScene)(self, run)
        if hasattr(scene, "restore"):
            scene.restore(record)
        self.change_scene(scene)
        return None

    def continue_run(self) -> str | None:
        info = saves.newest()
        return self.load_slot(info.slot) if info else "No saved run."

    def to_title(self) -> None:
        """Back to the title screen (the run on screen is autosaved first)."""
        from goop_sim.scenes.title import TitleScene

        self.autosave()
        self.change_scene(TitleScene(self))

    def quit(self) -> None:
        self.autosave()
        self.running = False

    def open_menu(self) -> None:
        from goop_sim.scenes.menu import PauseMenu

        if hasattr(self.scene, "run"):
            self.overlay = PauseMenu(self)

    def escape(self, event: pygame.event.Event) -> None:
        """Esc: close the menu's sub-page or the menu; else let the scene cancel what it is doing;
        with nothing to cancel, open the pause menu (the title screen handles Esc itself)."""
        if self.overlay is not None:
            self.overlay.escape()
        elif getattr(self.scene, "cancel", None) and self.scene.cancel():
            pass
        elif hasattr(self.scene, "run"):
            self.open_menu()
        else:
            self.scene.handle_event(event)

    def handle_key(self, event: pygame.event.Event) -> bool:
        """Window-level keys. True if handled."""
        ctrl = event.mod & pygame.KMOD_CTRL
        if event.key == pygame.K_F11:
            self.toggle_fullscreen()
        elif ctrl and event.key == pygame.K_q:
            self.quit()
        elif event.key == pygame.K_m and not ctrl:
            self.toggle_music()
        elif event.key == pygame.K_ESCAPE:
            self.escape(event)
        elif ctrl and event.key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
            self.change_ui_scale(1)
        elif ctrl and event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
            self.change_ui_scale(-1)
        elif ctrl and event.key in (pygame.K_0, pygame.K_KP0):
            self.change_ui_scale(0)
        else:
            return False
        return True

    def handle_event(self, event: pygame.event.Event) -> None:
        if event.type == pygame.QUIT:
            self.quit()
        elif event.type == pygame.VIDEORESIZE:
            self.apply_size()
        elif event.type == pygame.KEYDOWN and self.handle_key(event):
            pass
        elif self.overlay is not None:
            self.overlay.handle_event(self.to_layout(event))
        else:
            self.scene.handle_event(self.to_layout(event))

    def update(self, dt: float) -> None:
        """One frame of logic. The pause menu stops the scene (and the plant) while it is open."""
        self.music.update(dt)
        dt = min(dt, settings.MAX_FRAME_S)
        if self.overlay is not None:
            self.overlay.update(dt)
            return
        self.scene.update(dt)
        self.since_autosave += dt
        # A store being stocked would have to be waited for: save as soon as it is ready instead.
        busy = getattr(getattr(self.scene, "run", None), "dealing", False)
        if self.since_autosave >= settings.AUTOSAVE_SECONDS and not busy:
            self.since_autosave = 0.0
            self.autosave()

    def draw(self) -> None:
        surface = self.frame or self.window
        self.scene.draw(surface)
        if self.overlay is not None:
            self.overlay.draw(surface)

    def run(self) -> None:
        while self.running:
            dt = self.clock.tick(settings.FPS) / 1000
            for event in pygame.event.get():
                self.handle_event(event)
                if not self.running:
                    break
            if not self.running:
                break
            self.update(dt)
            self.draw()
            self.present()
        pygame.quit()

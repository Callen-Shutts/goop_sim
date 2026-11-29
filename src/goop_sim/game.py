import pygame

from goop_sim import settings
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
    def __init__(self, seed: int | None = None, fullscreen: bool = settings.FULLSCREEN):
        pygame.init()
        self.fullscreen = fullscreen
        self.user_scale = settings.UI_SCALE  # None = automatic
        self.window = self._open_window()
        pygame.display.set_caption(settings.TITLE)
        self.clock = pygame.time.Clock()
        self.running = True
        self.frame = None  # layout-sized surface when the UI is scaled; None = draw straight to the window
        self.scale = 1.0
        self.apply_size()
        self.new_run(seed)

    # -- window -----------------------------------------------------------

    def _open_window(self) -> pygame.Surface:
        """Native resolution: fullscreen at the display's size, or a resizable window."""
        try:
            if self.fullscreen:
                return pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
            desk = pygame.display.get_desktop_sizes()[0] if pygame.display.get_desktop_sizes() else settings.WINDOWED_SIZE
            size = (min(settings.WINDOWED_SIZE[0], int(desk[0] * 0.9)), min(settings.WINDOWED_SIZE[1], int(desk[1] * 0.9)))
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

    @property
    def layout_size(self) -> tuple[int, int]:
        return self.frame.get_size() if self.frame else self.window.get_size()

    def toggle_fullscreen(self) -> None:
        self.fullscreen = not self.fullscreen
        self.window = self._open_window()
        self.apply_size()

    def change_ui_scale(self, step: int) -> None:
        """Ctrl+Plus / Ctrl+Minus: bigger or smaller UI (0 = back to automatic)."""
        if step == 0:
            self.user_scale = None
        else:
            lo, hi = settings.UI_SCALE_RANGE
            current = self.scale if self.user_scale is None else self.user_scale
            self.user_scale = min(hi, max(lo, round((current + step * settings.UI_SCALE_STEP) * 4) / 4))
        self.apply_size()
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
            whole = abs(self.scale - round(self.scale)) < 1e-6 and size == (self.frame.get_width() * round(self.scale), self.frame.get_height() * round(self.scale))
            (pygame.transform.scale if whole else pygame.transform.smoothscale)(self.frame, size, self.window)
        pygame.display.flip()

    # -- run --------------------------------------------------------------

    def new_run(self, seed: int | None = None) -> None:
        self.run_state = RunState(seed)
        self.scene = PlayScene(self, self.run_state)

    def change_scene(self, scene) -> None:
        self.scene = scene
        if hasattr(scene, "on_resize"):
            scene.on_resize()

    def handle_key(self, event: pygame.event.Event) -> bool:
        """Window-level keys. True if handled."""
        ctrl = event.mod & pygame.KMOD_CTRL
        if event.key == pygame.K_F11:
            self.toggle_fullscreen()
        elif ctrl and event.key == pygame.K_q:
            self.running = False
        elif ctrl and event.key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
            self.change_ui_scale(1)
        elif ctrl and event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
            self.change_ui_scale(-1)
        elif ctrl and event.key in (pygame.K_0, pygame.K_KP0):
            self.change_ui_scale(0)
        else:
            return False
        return True

    def run(self) -> None:
        while self.running:
            dt = self.clock.tick(settings.FPS) / 1000
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.running = False
                elif event.type == pygame.VIDEORESIZE:
                    self.apply_size()
                elif event.type == pygame.KEYDOWN and self.handle_key(event):
                    pass
                else:
                    self.scene.handle_event(self.to_layout(event))
            self.scene.update(dt)
            self.scene.draw(self.frame or self.window)
            self.present()
        pygame.quit()

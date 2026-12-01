"""The save-slot list used by the title screen's LOAD page and the pause menu's SAVE / LOAD pages."""

import pygame

from goop_sim.run import saves
from goop_sim.ui import theme, widgets

ROW_W, ROW_H, ROW_GAP = 620, 58, 8


class SlotList:
    """Rows of save slots with an action button each, and a two-click confirm where it matters.

    mode "save": the manual slots; SAVE (overwriting a used slot takes a second click).
    mode "load": autosave + manual slots; LOAD (a second click when `confirm_load`, because it
    replaces the run on screen) and DELETE (always two clicks).
    `on_save(slot)` / `on_load(slot)` return an error message or None.
    """

    def __init__(self, mode: str, on_save=None, on_load=None, confirm_load: bool = False):
        self.mode = mode
        self.on_save = on_save
        self.on_load = on_load
        self.confirm_load = confirm_load
        self.armed: tuple[str, str] | None = None  # (action, slot) waiting for its second click
        self.message = ""
        self.message_ok = True
        self.refresh()

    @property
    def slots(self) -> tuple[str, ...]:
        return saves.MANUAL if self.mode == "save" else saves.SLOTS

    def refresh(self) -> None:
        self.infos = {slot: saves.read_meta(slot) for slot in self.slots}

    def say(self, text: str, ok: bool = True) -> None:
        self.message, self.message_ok = text, ok

    # -- layout -------------------------------------------------------------

    def height(self) -> int:
        return len(self.slots) * (ROW_H + ROW_GAP) - ROW_GAP

    def row_rect(self, top_left, i: int) -> pygame.Rect:
        x, y = top_left
        return pygame.Rect(x, y + i * (ROW_H + ROW_GAP), ROW_W, ROW_H)

    def action_rect(self, row: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(row.right - 128, row.y + 12, 116, ROW_H - 24)

    def delete_rect(self, row: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(row.right - 128 - 96, row.y + 12, 86, ROW_H - 24)

    # -- input --------------------------------------------------------------

    def click(self, top_left, pos) -> bool:
        """Handle a click; True if it hit a row's button."""
        for i, slot in enumerate(self.slots):
            row = self.row_rect(top_left, i)
            info = self.infos[slot]
            if self.action_rect(row).collidepoint(pos):
                if self.mode == "save":
                    self._save(slot, info)
                else:
                    self._load(slot, info)
                return True
            if self.mode == "load" and info.status != "empty" and self.delete_rect(row).collidepoint(pos):
                if self.armed == ("delete", slot):
                    saves.delete(slot)
                    self.armed = None
                    self.say(f"{info.label} deleted.")
                    self.refresh()
                else:
                    self.armed = ("delete", slot)
                    self.say(f"Click DELETE again to delete {info.label}. This can't be undone.", False)
                return True
        self.armed = None
        return False

    def _save(self, slot, info) -> None:
        if info.status != "empty" and self.armed != ("save", slot):
            self.armed = ("save", slot)
            self.say(f"Click SAVE again to overwrite {info.label}.", False)
            return
        self.armed = None
        error = self.on_save(slot)
        self.refresh()
        self.say(error or f"Saved to {info.label}.", error is None)

    def _load(self, slot, info) -> None:
        if not info.ok:
            self.say(f"{info.label}: {info.summary.lower()}.", False)
            return
        if self.confirm_load and self.armed != ("load", slot):
            self.armed = ("load", slot)
            self.say(f"Click LOAD again: the run on screen is replaced by {info.label}.", False)
            return
        self.armed = None
        error = self.on_load(slot)
        if error:
            self.refresh()
            self.say(error, False)

    # -- drawing ------------------------------------------------------------

    def draw(self, surface, fonts, top_left, mouse) -> None:
        font, mid = fonts
        for i, slot in enumerate(self.slots):
            row = self.row_rect(top_left, i)
            info = self.infos[slot]
            hover = row.collidepoint(mouse)
            pygame.draw.rect(surface, theme.CARD, row)
            pygame.draw.rect(surface, theme.TAG_TEXT if hover else theme.CARD_EDGE, row, 1)
            color = theme.TEXT if info.ok else theme.MUTED if info.status == "empty" else theme.ALARM
            widgets.draw_text(surface, mid, (row.x + 14, row.y + 10), info.label, theme.TAG_TEXT, "topleft")
            widgets.draw_text(surface, mid, (row.x + 120, row.y + 10), info.summary, color, "topleft")
            if info.ok:
                sub = f"SEED {info.seed}  ·  {saves.age_text(info.saved_at).upper()}"
                widgets.draw_text(surface, font, (row.x + 120, row.y + 32), sub, theme.MUTED, "topleft")
            act = self.action_rect(row)
            label = "SAVE" if self.mode == "save" else "LOAD"
            usable = self.mode == "save" or info.ok
            armed = self.armed == (label.lower(), slot)
            fill = theme.KEY_DANGER if armed else theme.KEY_ACTIVE if usable else theme.KEY_DISABLED
            widgets.draw_button(
                surface, mid, act, label + ("?" if armed else ""), fill, theme.TEXT if usable else theme.MUTED
            )
            if self.mode == "load" and info.status != "empty":
                dele = self.delete_rect(row)
                armed = self.armed == ("delete", slot)
                widgets.draw_button(
                    surface,
                    font,
                    dele,
                    "DELETE?" if armed else "DELETE",
                    theme.KEY_DANGER if armed else theme.KEY,
                )
        if self.message:
            x, y = top_left
            widgets.draw_text(
                surface,
                font,
                (x + ROW_W // 2, y + self.height() + 18),
                self.message,
                theme.OK if self.message_ok else theme.WARN,
            )

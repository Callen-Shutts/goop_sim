import pygame

from goop_sim import settings
from goop_sim.content.archetypes import archetype_of, kind_of
from goop_sim.content.store import SALE_DISCOUNT, column_cut, compare, delta_text, fix_routes
from goop_sim.run import collection
from goop_sim.run.state import RESTARTS, RunState
from goop_sim.scenes.base import Scene
from goop_sim.sim.equipment import Crystalliser, Decanter, Membrane, Pump, Reactor, Separator, Tank
from goop_sim.ui import theme, widgets

TOP = theme.TOOLBAR_HEIGHT
PANELS_Y, PANELS_H = 48, 100  # payout and next-contract panels
GAP, ROW_GAP, COL_GAP = 10, 12, 16
BONUS_W = 250
MINI_H = 124
# Screen layout, recomputed from the window size by relayout() (the Game calls it on resize).
W = H = 0
CARD_W = CARD_H = 0
GRID = BONUS = SELL = pygame.Rect(0, 0, 0, 0)


def relayout(width: int, height: int) -> None:
    """Lay the store out for a `width` x `height` drawing surface: the payout and next-contract
    panels across the top; below them the six store cards (equipment over upgrades), the bonus
    contract and your units (to sell), side by side and centred in the room left above the
    buttons. Cards grow on a tall screen."""
    global W, H, CARD_W, CARD_H, GRID, BONUS, SELL
    W, H = width, height
    top, bottom = PANELS_Y + PANELS_H + 10, H - 62
    CARD_H = max(230, min(300, (bottom - top - ROW_GAP) // 2))
    CARD_W = round(CARD_H * 0.8)
    rows_h = 2 * CARD_H + ROW_GAP
    y = top + max(0, (bottom - top - rows_h) // 2)
    GRID = pygame.Rect(20, y, 3 * CARD_W + 2 * GAP, rows_h)
    BONUS = pygame.Rect(GRID.right + COL_GAP, y, BONUS_W, rows_h)
    SELL = pygame.Rect(BONUS.right + COL_GAP, y, max(230, W - 20 - BONUS.right - COL_GAP), rows_h)


relayout(*settings.MIN_SIZE)
PICK_ROW = 58

# Stand-ins for drawing an upgrade's art (the kind of unit it improves).
_ICON_FOR = {
    "reactor": Reactor("R"),
    "column": Separator("C"),
    "decanter": Decanter("D"),
    "crystalliser": Crystalliser("CR"),
    "membrane": Membrane("MB"),
    "pump": Pump("P"),
    "tank": Tank("T"),
}
_DEAL_COLOR = {"DEAL": theme.OK, "PRICEY": theme.ALARM}


def _fee(amount: float) -> str:
    return f"-${amount:,.0f}" if round(amount) else "$0"


def _dim(color, k=0.35):
    return widgets.mix(theme.CARD, color, k)


class StoreScene(Scene):
    """Between contracts: six cards (three units over three upgrades), one of them on sale; lock
    one to keep it through a reroll; an optional bonus contract (the last one again, harder) to
    play before the next; sell spare units back. The new reaction's reactor is free."""

    mood = "store"

    def __init__(self, game, run: RunState):
        super().__init__(game)
        self.run = run
        run.settle_deal(wait=True)
        self.restocking = False  # a reroll's new cards are being found in the background
        self.small = pygame.font.SysFont("consolas", 11)
        self.font = pygame.font.SysFont("consolas", 13)
        self.mid = pygame.font.SysFont("consolas", 15, bold=True)
        self.big = pygame.font.SysFont("consolas", 26, bold=True)
        self.grant = run.next_grant()
        self.mouse = (0, 0)
        self.flash = ""  # short message after an action
        self.flash_ok = True
        self.picking = None  # upgrade Offer waiting for a target unit
        self.sell_armed = None  # inventory unit clicked once; a second click sells it
        self.bonus_armed = False  # PLAY BONUS clicked once; a second click starts it
        self.sell_scroll = 0
        self.guide = None  # the tutorial's store guidance (scenes/tutorial.Guide), drawn on top
        theme.set_species(run.chem.species, run.chem.waste)
        self.missing = {c.key for c in collection.record(run).missing()}  # rares to mark NEW
        run.schedule_bonus()
        if run.bonus_result == "won" and run.bonus_payout:
            self.say(f"Bonus contract complete: +${run.bonus_payout.total:,}.")
        elif run.bonus_result == "failed" and run.bonus:
            self.say(f"Bonus contract failed: -${run.bonus.forfeit:,}.", ok=False)

    def update(self, dt: float) -> None:
        if self.guide is not None:
            self.guide.update(dt)
        if self.restocking:
            if not self.run.settle_deal():
                return
            self.restocking = False
            kept = next((o for o in self.run.offers if o.locked), None)
            self.say("New stock." + (f" Kept {kept.title}." if kept else ""))
            self.saved()
        self.run.settle_feed()  # the next contract's feed is sized in the background
        self.run.settle_bonus()  # and so is the bonus contract's

    # -- layout ------------------------------------------------------------

    def card_rect(self, i: int) -> pygame.Rect:
        """Store card i: 0-2 the equipment row, 3-5 the upgrade row."""
        row, col = divmod(i, 3)
        return pygame.Rect(GRID.x + col * (CARD_W + GAP), GRID.y + row * (CARD_H + ROW_GAP), CARD_W, CARD_H)

    def price_rect(self, i: int) -> pygame.Rect:
        card = self.card_rect(i)
        return pygame.Rect(card.x + 10, card.bottom - 38, card.width - 20 - 56, 28)

    def lock_rect(self, i: int) -> pygame.Rect:
        card = self.card_rect(i)
        return pygame.Rect(card.right - 10 - 50, card.bottom - 38, 50, 28)

    def bonus_button(self) -> pygame.Rect:
        return pygame.Rect(BONUS.x + 12, BONUS.bottom - 50, BONUS.width - 24, 38)

    def sell_cols(self) -> int:
        return max(2, (SELL.width - 20 + 8) // (100 + 8))

    def sell_rect(self, j: int) -> pygame.Rect:
        cols = self.sell_cols()
        w = (SELL.width - 20 - 8 * (cols - 1)) // cols
        row, col = divmod(j, cols)
        return pygame.Rect(
            SELL.x + 10 + col * (w + 8), SELL.y + 30 + row * (MINI_H + 8) - self.sell_scroll, w, MINI_H
        )

    def sell_view(self) -> pygame.Rect:
        return pygame.Rect(SELL.x + 2, SELL.y + 26, SELL.width - 4, SELL.height - 28)

    def max_sell_scroll(self) -> int:
        rows = -(-len(self.run.inventory) // self.sell_cols())
        content = rows * (MINI_H + 8) + 8
        return max(0, content - (SELL.height - 30))

    def reroll_rect(self) -> pygame.Rect:
        return pygame.Rect(W // 2 - 300, H - 52, 260, 42)

    def continue_rect(self) -> pygame.Rect:
        return pygame.Rect(W // 2 + 40, H - 52, 260, 42)

    def pick_height(self) -> int:
        """Row height in the upgrade picker: smaller when many units fit, so it stays on screen."""
        rows = len(self.run.targets(self.picking)) if self.picking else 0
        return max(40, min(PICK_ROW, (H - 140) // max(1, rows)))

    def picker_rect(self) -> pygame.Rect:
        rows = len(self.run.targets(self.picking)) if self.picking else 0
        rect = pygame.Rect(0, 0, 680, 96 + rows * self.pick_height())
        rect.center = (W // 2, H // 2)
        return rect

    def pick_row(self, k: int) -> pygame.Rect:
        box, h = self.picker_rect(), self.pick_height()
        return pygame.Rect(box.x + 12, box.y + 34 + k * h, box.width - 24, h - 6)

    def cancel_rect(self) -> pygame.Rect:
        box = self.picker_rect()
        return pygame.Rect(box.centerx - 70, box.bottom - 44, 140, 32)

    # -- input -------------------------------------------------------------

    def say(self, text: str, ok: bool = True):
        self.flash, self.flash_ok = text, ok

    def handle_event(self, event):
        if self.guide is not None and not self.picking and self.guide.handle_event(event):
            return
        if event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
        elif event.type == pygame.MOUSEWHEEL and SELL.collidepoint(self.mouse):
            self.sell_scroll = max(0, min(self.max_sell_scroll(), self.sell_scroll - event.y * 60))
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.on_click(event.pos)
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                self.cancel()
            elif event.key == pygame.K_RETURN and not self.picking and not self.restocking:
                self.leave()

    def cancel(self) -> bool:
        """Esc: close the upgrade picker or disarm a sale or the bonus. True if there was one
        (otherwise Esc opens the pause menu)."""
        busy = bool(self.picking or self.sell_armed or self.bonus_armed)
        self.picking = None
        self.sell_armed = None
        self.bonus_armed = False
        return busy

    def scene_record(self) -> dict | None:
        return None if self.run.tutorial else {"scene": "store"}

    def saved(self) -> None:
        """Autosave after anything that spends or earns money, so quitting can't undo a reroll."""
        autosave = getattr(self.game, "autosave", None)
        if autosave:
            autosave()

    def menu_rect(self) -> pygame.Rect:
        return pygame.Rect(20, H - 52, 140, 42)

    def on_click(self, pos):  # noqa: C901 - complexity debt, see CONTRIBUTING.md
        if self.restocking:  # the cards on show are about to go
            if self.menu_rect().collidepoint(pos):
                self.game.open_menu()
            return
        if self.picking:
            for k, eq in enumerate(self.run.targets(self.picking)):
                if self.pick_row(k).collidepoint(pos):
                    self.apply_upgrade(self.picking, eq)
                    return
            if self.cancel_rect().collidepoint(pos) or not self.picker_rect().collidepoint(pos):
                self.picking = None
            return
        if self.bonus_button().collidepoint(pos):
            self.sell_armed = None
            self.play_bonus()
            return
        self.bonus_armed = False
        for i, offer in enumerate(self.run.offers):
            if self.lock_rect(i).collidepoint(pos):
                if not offer.sold:
                    self.run.toggle_lock(offer)
                    self.say(
                        f"{offer.title} locked: rerolls keep it."
                        if offer.locked
                        else f"{offer.title} unlocked."
                    )
                return
            if self.card_rect(i).collidepoint(pos):
                self.buy(offer)
                return
        if SELL.collidepoint(pos):
            if self.sell_view().collidepoint(pos):
                for j, eq in enumerate(self.run.inventory):
                    if self.sell_rect(j).collidepoint(pos):
                        self.sell(eq)
                        return
            return
        self.sell_armed = None
        if self.reroll_rect().collidepoint(pos) and self.run.tutorial:
            self.say("Rerolls are off in the tutorial.", ok=False)
        elif self.reroll_rect().collidepoint(pos):
            if self.run.reroll(wait=False):
                self.restocking = True
                self.say("Finding new stock...")
            else:
                self.say("Not enough money to reroll.", ok=False)
        elif self.continue_rect().collidepoint(pos):
            self.leave()
        elif self.menu_rect().collidepoint(pos):
            self.game.open_menu()

    def buy(self, offer):
        self.sell_armed = None
        if offer.sold:
            return
        if offer.price > self.run.money:
            self.say(f"Not enough money for {offer.title} (${offer.price:,}).", ok=False)
            return
        if self.run.tutorial and not offer.needed and any(o.needed and not o.sold for o in self.run.offers):
            self.say("Tutorial: buy the NEEDED card first.", ok=False)
            return
        if offer.is_upgrade:
            if not self.run.targets(offer):
                self.say(f"Nothing you own fits {offer.title}.", ok=False)
                return
            self.picking = offer  # choose the unit in the picker
            return
        if self.run.buy(offer):
            self.say(f"Bought {offer.item.name} {offer.title} for ${offer.price:,}. It's in your inventory.")
            self.collected(offer)
            self.saved()

    def collected(self, offer) -> None:
        """A rare just bought goes into the collection."""
        if offer.rarity != "rare" or self.run.tutorial:
            return
        if offer.key in self.missing:
            self.say(f"{self.flash} New in your collection.")
        self.missing = {c.key for c in collection.record(self.run).missing()}

    def apply_upgrade(self, offer, eq):
        preview = offer.item.preview(eq)
        if self.run.buy(offer, eq):
            self.say(f"{offer.title} on {eq.name}: {preview}.")
            self.collected(offer)
            self.saved()
        else:
            self.say(f"Couldn't apply {offer.title} to {eq.name}.", ok=False)
        self.picking = None

    def sell(self, eq):
        if self.sell_armed is not eq:
            self.sell_armed = eq
            self.say(f"Click {eq.name} again to sell it for ${self.run.sell_price(eq):,}.")
            return
        price = self.run.sell_price(eq)
        if self.run.sell(eq):
            self.say(f"Sold {eq.name} for ${price:,}.")
            self.saved()
        self.sell_armed = None
        self.sell_scroll = min(self.sell_scroll, self.max_sell_scroll())

    def play_bonus(self):
        """First click arms, second click starts the bonus contract on the plant as it is."""
        run = self.run
        if run.bonus is None or run.bonus_result or run.bonus_pending:
            return
        if run.tutorial:
            self.say("Bonus contracts are for real runs.", ok=False)
            return
        if not self.bonus_armed:
            self.bonus_armed = True
            self.say(f"Click again to play the bonus contract. Failing it costs ${run.bonus.forfeit:,}.")
            return
        self.bonus_armed = False
        from goop_sim.scenes.play import PlayScene

        if run.accept_bonus():
            self.game.change_scene(PlayScene(self.game, run))

    def leave(self):
        from goop_sim.scenes.play import PlayScene

        if self.run.tutorial:
            self.game.new_run()  # the tutorial ends here
            return
        self.run.advance(self.grant)
        self.game.change_scene(PlayScene(self.game, self.run))

    # -- drawing -------------------------------------------------------------

    def draw(self, surface):
        run = self.run
        surface.fill(theme.BACKGROUND)
        pygame.draw.rect(surface, theme.PANEL, (0, 0, W, TOP))
        title = "TUTORIAL CONTRACT COMPLETE" if run.tutorial else f"CONTRACT {run.level} COMPLETE"
        widgets.draw_text(surface, self.mid, (14, TOP // 2), title, theme.OK, "midleft")
        widgets.draw_text(surface, self.mid, (W - 14, TOP // 2), f"${run.money:,}", theme.WARN, "midright")
        if self.flash:
            text = widgets.fit_text(self.font, self.flash, W - 560)
            widgets.draw_text(
                surface, self.font, (W // 2, TOP // 2), text, theme.OK if self.flash_ok else theme.ALARM
            )
        else:
            widgets.draw_text(
                surface, self.font, (W - 100, TOP // 2), "EQUIPMENT STORE", theme.TAG_TEXT, "midright"
            )

        self.draw_payout(surface)
        self.draw_next(surface)
        for i, offer in enumerate(run.offers):
            self.draw_offer(surface, i, offer)
        self.draw_bonus(surface)
        self.draw_sell(surface)

        can_reroll = run.money >= run.reroll_cost
        locked = any(o.locked for o in run.offers)
        label = f"REROLL  ${run.reroll_cost}" + ("  (KEEPS LOCKED)" if locked else "")
        if self.restocking:
            label, can_reroll = "FINDING NEW STOCK...", False
        widgets.draw_button(
            surface, self.mid, self.reroll_rect(), label, theme.KEY if can_reroll else theme.KEY_DISABLED
        )
        leave = "START A RUN  [ENTER]" if run.tutorial else "NEXT CONTRACT  [ENTER]"
        widgets.draw_button(surface, self.mid, self.continue_rect(), leave, theme.KEY_ACTIVE)
        widgets.draw_button(surface, self.mid, self.menu_rect(), "MENU  [ESC]", theme.KEY)

        if self.picking:
            self.draw_picker(surface)
        elif self.guide is not None:
            self.guide.draw(surface)

    def draw_payout(self, surface):
        pay = self.run.last_payout
        rect = pygame.Rect(20, PANELS_Y, 400, PANELS_H)
        widgets.draw_frame(surface, self.font, rect, "CONTRACT PAYOUT")
        if not pay:
            return
        rows = [
            ("BASE PAY", f"${pay.base:,.0f}", theme.TEXT),
            (f"PURITY BONUS  ({pay.avg_purity:.1%} avg)", f"+${pay.purity_bonus:,.0f}", theme.OK),
            (
                "OFF-SPEC, SPILL, STEAM" + (", BOUGHT" if pay.bought_fee else ""),
                _fee(pay.offspec_fee + pay.spill_fee + pay.steam_fee + pay.bought_fee),
                theme.ALARM,
            ),
            ("PAID", f"${pay.total:,}", theme.WARN),
        ]
        for j, (label, value, color) in enumerate(rows):
            y = rect.y + 24 + j * 17
            font = self.font if j < 3 else self.mid
            widgets.draw_text(surface, font, (rect.x + 12, y), label, theme.TEXT, "topleft")
            widgets.draw_text(surface, font, (rect.right - 12, y), value, color, "topright")

    def draw_next(self, surface):
        rect = pygame.Rect(440, PANELS_Y, W - 460, PANELS_H)
        widgets.draw_frame(surface, self.font, rect, "NEXT CONTRACT")
        nxt = self.run.next_contract
        x, y = rect.x + 12, rect.y + 24
        wants = nxt.summary if nxt else self.run.chem.target(self.run.level + 1)
        widgets.draw_text(surface, self.font, (x, y), f"WANTS {wants}", theme.TEXT, "topleft")
        if nxt and len(nxt.orders) > len(self.run.products):
            widgets.draw_text(
                surface, self.font, (rect.right - 12, y), "+ NEW PRODUCT OUTLET", theme.WARN, "topright"
            )
        elif nxt and self.run.feed_pending:
            widgets.draw_text(
                surface, self.font, (rect.right - 12, y), "SIZING FEED...", theme.MUTED, "topright"
            )
        elif nxt and nxt.topped_up():
            widgets.draw_text(
                surface,
                self.font,
                (rect.right - 12, y),
                f"FEED {', '.join(nxt.topped_up())}: EXTRA SUPPLIED",
                theme.TEXT,
                "topright",
            )
        routes = fix_routes(self.run.offers)
        if routes[0]:
            cost = min(sum(o.price for o in route) for route in routes)
            short = " - YOU'RE SHORT" if cost > self.run.money else ""
            n = len(routes[0])
            if len(routes) == 1:
                which, price = f"THE NEEDED CARD{'S' if n > 1 else ''}", f"${cost:,}"
            else:
                which = "EITHER NEEDED CARD" if n == 1 else "THE NEEDED CARDS (ONE OF THE PAIR)"
                price = f"FROM ${cost:,}"
            warn = f"CAN'T MEET THIS YET: BUY {which} ({price}){short}"
            widgets.draw_text(surface, self.mid, (rect.right - 12, y + 24), warn, theme.ALARM, "topright")
        if self.grant:
            names = ", ".join(f"{eq.name} {archetype_of(eq).title.upper()}" for eq in self.grant)
            icon = pygame.Rect(x, y + 18, 36, 36)
            pygame.draw.rect(surface, theme.BACKGROUND, icon)
            widgets.draw_icon(surface, self.grant[0], icon.inflate(-6, -6))
            free = "FREE REACTOR + PUMP" if len(self.grant) > 1 else "FREE REACTOR"
            widgets.draw_text(
                surface, self.mid, (icon.right + 10, icon.y), f"NEW REACTION - {free}", theme.OK, "topleft"
            )
            widgets.draw_text(
                surface,
                self.font,
                (icon.right + 10, icon.y + 19),
                f"{names}  ({widgets.describe(self.grant[0])})",
                theme.TEXT,
                "topleft",
            )
        else:
            widgets.draw_text(
                surface,
                self.mid,
                (x, y + 24),
                "No new reaction: expect more volume, higher purity, dirtier feed.",
                theme.WARN,
                "topleft",
            )
        if nxt:
            self.draw_feeds(surface, nxt, (x, rect.bottom - 20))

    def draw_feeds(self, surface, nxt, pos):
        """One line: each raw feed (its grade if it isn't pure; NEW INLET when it arrives with
        this contract), then the BUY offer if there is one."""
        level = self.run.level + 1
        parts, warn = [], False
        for s in nxt.feeds:
            label = s
            if s in nxt.dirty():
                label += f" ({nxt.dirty()[s]})"
                warn = True
            if level > 1 and self.run.chem.raws.get(s) == level:
                label += " NEW INLET"
                warn = True
            parts.append(label)
        text = "FEEDS  " + "   ".join(parts)
        x, y = pos
        end = widgets.draw_text(
            surface, self.font, (x, y), text, theme.WARN if warn else theme.TEXT, "topleft"
        )
        if nxt.bought:
            end = widgets.draw_text(
                surface,
                self.font,
                (end.right + 24, y),
                f"OPTIONAL: BUY {nxt.bought.summary}",
                theme.OK,
                "topleft",
            )

        # What makes the products awkward, as far as there is room (the plant view lists them all).
        products = sorted({o.species for o in nxt.orders})
        notes = [note for s in products if (note := widgets.trait_note(self.run.chem.props, s))]
        text = widgets.fit_text(self.font, "   ".join(notes), W - 32 - end.right - 24)
        widgets.draw_text(surface, self.font, (W - 32, y), text, theme.WARN, "topright")

    # -- cards -------------------------------------------------------------

    def draw_offer(self, surface, i, offer):
        rect = self.card_rect(i)
        color = theme.RARITY[offer.rarity]
        hover = rect.collidepoint(self.mouse) and not self.picking and not offer.sold
        widgets.draw_card_frame(
            surface,
            rect,
            theme.KEY_ACTIVE if offer.locked and not offer.sold else color,
            hover or offer.locked,
        )
        pad = 10
        inner = rect.width - 2 * pad

        # Name across the top.
        title = widgets.fit_text(self.mid, offer.title.upper(), inner)
        widgets.draw_text(surface, self.mid, (rect.x + pad, rect.y + 9), title, color, "topleft")

        # Art window.
        art = pygame.Rect(rect.x + pad, rect.y + 30, inner, max(56, CARD_H // 4))
        if offer.is_upgrade:
            kind = offer.item.type.kinds[0]
            widgets.draw_card_art(surface, art, _ICON_FOR[kind], color, icon_inset=0.32)
            self.draw_up_arrow(surface, art, color)
        else:
            widgets.draw_card_art(surface, art, offer.item, color)

        # Type line: kind and rarity, and what the price is like.
        kind = "UPGRADE" if offer.is_upgrade else widgets.KIND_TITLES.get(kind_of(offer.item), "")
        y = art.bottom + 5
        widgets.draw_text(
            surface, self.small, (rect.x + pad, y), f"{kind} - {offer.rarity.upper()}", theme.MUTED, "topleft"
        )
        if offer.deal and not offer.sold:
            widgets.draw_text(
                surface, self.small, (rect.right - pad, y), offer.deal, _DEAL_COLOR[offer.deal], "topright"
            )
        y += 15
        widgets.draw_text(
            surface,
            self.small,
            (rect.x + pad, y),
            widgets.fit_text(self.small, self.subtitle(offer), inner),
            theme.TAG_TEXT,
            "topleft",
        )
        y += 17

        # Text box: stats against what you own, or the upgrade's effect.
        bottom = self.price_rect(i).top - 6
        if offer.is_upgrade:
            self.draw_upgrade_body(surface, rect, y, bottom, offer)
        else:
            self.draw_stats(surface, rect, y, bottom, offer.item)

        # Ribbons over the top edge: NEEDED, SALE, LOCKED.
        ribbons = []
        if offer.needed and not offer.sold:
            either = "EITHER ONE" if offer.choice else "NEEDED"
            ribbons.append((f"{either}: {offer.needed}", theme.ALARM, theme.TEXT))
        if offer.sale and not offer.sold:
            ribbons.append((f"SALE -{SALE_DISCOUNT:.0%}", theme.SALE, theme.BACKGROUND))
        if offer.rarity == "rare" and offer.key in self.missing and not (offer.sold or self.run.tutorial):
            ribbons.append(("NEW", theme.RARITY["rare"], theme.BACKGROUND))
        x = rect.x + pad
        for text, fill, ink in ribbons:
            w = self.small.size(text)[0] + 12
            tag = pygame.Rect(x, rect.y - 8, w, 16)
            pygame.draw.rect(surface, fill, tag, border_radius=3)
            widgets.draw_text(surface, self.small, tag.center, text, ink)
            x = tag.right + 4

        # Footer: price and lock.
        price = self.price_rect(i)
        affordable = offer.price <= self.run.money
        if offer.sold:
            widgets.draw_button(surface, self.mid, price, "SOLD", theme.KEY_DISABLED, theme.MUTED)
        else:
            fill = theme.KEY_ACTIVE if affordable else theme.KEY_DISABLED
            label = f"${offer.price:,}"
            widgets.draw_button(
                surface, self.mid, price, label, fill, theme.TEXT if affordable else theme.ALARM
            )
            if offer.sale:
                was = widgets.draw_text(
                    surface,
                    self.small,
                    (price.right - 6, price.centery),
                    f"${offer.base_price:,}",
                    theme.MUTED,
                    "midright",
                )
                pygame.draw.line(
                    surface, theme.MUTED, (was.left - 1, was.centery), (was.right + 1, was.centery), 1
                )
            lock = self.lock_rect(i)
            widgets.draw_button(
                surface,
                self.small,
                lock,
                "LOCKED" if offer.locked else "LOCK",
                theme.KEY_ACTIVE if offer.locked else theme.KEY,
            )
        if offer.sold:
            veil = pygame.Surface(rect.size, pygame.SRCALPHA)
            pygame.draw.rect(veil, (0, 0, 0, 130), veil.get_rect(), border_radius=10)
            surface.blit(veil, rect.topleft)
            plate = pygame.Rect(0, 0, 120, 40)
            plate.center = rect.center
            pygame.draw.rect(surface, theme.PANEL, plate, border_radius=4)
            pygame.draw.rect(surface, theme.MUTED, plate, 2, border_radius=4)
            widgets.draw_text(surface, self.big, plate.center, "SOLD", theme.MUTED)

    def subtitle(self, offer) -> str:
        if offer.is_upgrade:
            kinds = " OR ".join(k.upper() for k in offer.item.type.kinds)
            return f"FOR A {kinds}"
        eq = offer.item
        if isinstance(eq, Reactor):
            return f"{eq.name}  {eq.reaction.label}"
        if isinstance(eq, Separator):
            return f"{eq.name}  {column_cut(eq)}"
        return f"{eq.name}  {widgets.card_stat(eq)}"

    def draw_up_arrow(self, surface, art, color):
        c = (art.right - 26, art.centery)
        s = max(8, art.height // 6)
        pygame.draw.polygon(
            surface,
            color,
            [
                (c[0], c[1] - 2 * s),
                (c[0] + 2 * s, c[1]),
                (c[0] + s // 2, c[1]),
                (c[0] + s // 2, c[1] + 2 * s),
                (c[0] - s // 2, c[1] + 2 * s),
                (c[0] - s // 2, c[1]),
                (c[0] - 2 * s, c[1]),
            ],
        )

    def draw_stats(self, surface, rect, y, bottom, eq):
        """Each stat: label and value, and a bar with a tick where your best owned unit sits
        (the bar is green when this card beats it, red when it is worse)."""
        pad = 10
        rows = compare(eq, self.run.owned)
        for stat, best in rows:
            if y + 22 > bottom:
                break
            widgets.draw_text(surface, self.small, (rect.x + pad, y), stat.label, theme.MUTED, "topleft")
            widgets.draw_text(
                surface, self.small, (rect.right - pad, y), stat.text, theme.VALUE_TEXT, "topright"
            )
            _text, sign = delta_text(stat, best)
            tone = theme.OK if sign > 0 else theme.ALARM if sign < 0 else theme.RARITY[eq.rarity]
            bar = pygame.Rect(rect.x + pad, y + 14, rect.width - 2 * pad, 5)
            widgets.draw_bar(surface, bar, stat.value / stat.scale, tone)
            if best is not None:
                bx = bar.x + round(bar.width * max(0.0, min(1.0, best / stat.scale)))
                pygame.draw.line(surface, theme.TEXT, (bx, bar.y - 2), (bx, bar.bottom + 1), 2)
            y += 24
        if rows and y + 14 <= bottom:
            if all(best is None for _stat, best in rows):
                note = "NONE OWNED" if not isinstance(eq, Reactor) else "NO REACTOR FOR THIS YET"
            else:
                note = "| = YOUR BEST"
            widgets.draw_text(surface, self.small, (rect.x + pad, y), note, theme.MUTED, "topleft")
            y += 14
        for line in widgets.wrap(self.small, archetype_of(eq).blurb, rect.width - 2 * pad):
            if y + 13 > bottom:
                break
            widgets.draw_text(surface, self.small, (rect.x + pad, y), line, theme.TEXT, "topleft")
            y += 13

    def draw_upgrade_body(self, surface, rect, y, bottom, offer):
        pad = 10
        up = offer.item
        widgets.draw_text(
            surface,
            self.font,
            (rect.x + pad, y),
            widgets.fit_text(self.font, up.effect, rect.width - 2 * pad),
            theme.VALUE_TEXT,
            "topleft",
        )
        y += 20
        targets = self.run.targets(offer)
        names = ", ".join(eq.name for eq in targets[:3]) + (
            f" +{len(targets) - 3}" if len(targets) > 3 else ""
        )
        lines = [(f"FITS {len(targets)}: {names or '-'}", theme.TEXT)]
        if targets:
            lines.append((f"{targets[0].name}: {up.preview(targets[0])}", theme.MUTED))
        lines += [(line, theme.TEXT) for line in widgets.wrap(self.small, up.blurb, rect.width - 2 * pad)]
        for text, color in lines:
            if y + 13 > bottom:
                break
            widgets.draw_text(
                surface,
                self.small,
                (rect.x + pad, y),
                widgets.fit_text(self.small, text, rect.width - 2 * pad),
                color,
                "topleft",
            )
            y += 14

    def draw_bonus(self, surface):  # noqa: C901 - complexity debt, see CONTRIBUTING.md
        """The bonus contract card: the last contract again, harder; or how it went."""
        run, rect = self.run, BONUS
        bonus, result = run.bonus, run.bonus_result
        color = theme.WARN
        hot = rect.collidepoint(self.mouse) and bonus is not None and not result and not self.picking
        widgets.draw_card_frame(surface, rect, color, hot or self.bonus_armed)
        pad = 12
        x, y = rect.x + pad, rect.y + 10
        widgets.draw_text(surface, self.mid, (x, y), "BONUS CONTRACT", color, "topleft")
        y += 20
        widgets.draw_text(
            surface, self.small, (x, y), "OPTIONAL - BEFORE THE NEXT ONE", theme.MUTED, "topleft"
        )
        y += 20
        if bonus is None:
            msg = "Your plant can't make a harder version of this contract. No bonus this time."
            for line in widgets.wrap(self.font, msg, rect.width - 2 * pad):
                widgets.draw_text(surface, self.font, (x, y), line, theme.MUTED, "topleft")
                y += 17
            return
        was = run.contract if not result and not run.in_bonus else None  # the contract it repeats
        lines = [("SAME PLANT, HARDER SPEC:", theme.TEXT, self.font)]
        for k, o in enumerate(bonus.orders):
            old = was.orders[k] if was and k < len(was.orders) else None
            lines.append(
                (
                    f"{o.species}  {o.quantity_gal:,.0f} GAL AT {o.purity:.0%}+",
                    theme.SPECIES.get(o.species, theme.TEXT),
                    self.font,
                )
            )
            if old:
                lines.append(
                    (f"   WAS {old.quantity_gal:,.0f} GAL AT {old.purity:.0%}+", theme.MUTED, self.small)
                )
        lines.append(("", theme.TEXT, self.small))
        lines.append(("FEED ALLOWANCE:", theme.TEXT, self.font))
        if run.bonus_pending:
            lines.append(("   SIZING...", theme.MUTED, self.small))
        else:
            for s, st in bonus.feeds.items():
                old = was.feeds.get(s) if was else None
                tail = f"  (WAS {old.total():,.0f})" if old is not None else ""
                lines.append(
                    (f"{s}  {st.total():,.0f} GAL{tail}", theme.SPECIES.get(s, theme.TEXT), self.small)
                )
        lines.append(("", theme.TEXT, self.small))
        lines.append((f"PAYS ${bonus.base_pay:,.0f} + PURITY BONUS", theme.OK, self.font))
        lines.append((f"FAIL ({RESTARTS + 1} TRIES): -${bonus.forfeit:,}", theme.ALARM, self.font))
        bottom = self.bonus_button().top - 8
        for text, tone, font in lines:
            if y + font.get_linesize() > bottom:
                break
            if text:
                widgets.draw_text(
                    surface, font, (x, y), widgets.fit_text(font, text, rect.width - 2 * pad), tone, "topleft"
                )
            y += font.get_linesize() + 2
        note = "Uses the units you own now (the next contract's free units arrive after it)."
        for line in widgets.wrap(self.small, note, rect.width - 2 * pad):
            if y + 13 > bottom:
                break
            widgets.draw_text(surface, self.small, (x, y), line, theme.MUTED, "topleft")
            y += 13

        button = self.bonus_button()
        if result == "won":
            pay = run.bonus_payout.total if run.bonus_payout else 0
            widgets.draw_button(surface, self.mid, button, f"WON  +${pay:,}", theme.KEY_ACTIVE)
        elif result == "failed":
            widgets.draw_button(surface, self.mid, button, f"FAILED  -${bonus.forfeit:,}", theme.KEY_DANGER)
        elif run.bonus_pending:
            widgets.draw_button(surface, self.mid, button, "SIZING FEED...", theme.KEY_DISABLED, theme.MUTED)
        elif self.bonus_armed:
            widgets.draw_button(surface, self.mid, button, "CLICK AGAIN TO START", theme.KEY_DANGER)
        else:
            widgets.draw_button(surface, self.mid, button, "PLAY BONUS", theme.KEY)

    def draw_sell(self, surface):
        widgets.draw_frame(surface, self.font, SELL, "YOUR UNITS - SELL FOR 50% (CLICK TWICE)")
        inv = self.run.inventory
        if not inv:
            for k, line in enumerate(
                widgets.wrap(
                    self.font,
                    "Inventory empty. Units on the plant must go back to the inventory to be sold.",
                    SELL.width - 30,
                )
            ):
                widgets.draw_text(surface, self.font, (SELL.centerx, SELL.y + 60 + 18 * k), line, theme.MUTED)
            return
        if self.max_sell_scroll():
            widgets.draw_text(
                surface,
                self.small,
                (SELL.right - 10, SELL.y + 10),
                "wheel to scroll",
                theme.MUTED,
                "midright",
            )
        clip = surface.get_clip()
        view = self.sell_view()
        surface.set_clip(view)
        for j, eq in enumerate(inv):
            r = self.sell_rect(j)
            if r.bottom < view.y or r.y > view.bottom:
                continue
            armed = eq is self.sell_armed
            footer = (
                f"SELL ${self.run.sell_price(eq):,}" if not armed else f"CONFIRM ${self.run.sell_price(eq):,}"
            )
            widgets.draw_mini_card(
                surface,
                (self.small, self.font),
                r,
                eq,
                hot=r.collidepoint(self.mouse),
                footer=footer,
                footer_color=theme.ALARM if armed else theme.WARN,
            )
            if armed:
                pygame.draw.rect(surface, theme.ALARM, r, 2, border_radius=7)
        surface.set_clip(clip)

    def draw_picker(self, surface):
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill(theme.OVERLAY_SHADE)
        surface.blit(shade, (0, 0))
        offer = self.picking
        box = self.picker_rect()
        color = theme.RARITY[offer.rarity]
        pygame.draw.rect(surface, theme.PANEL, box)
        pygame.draw.rect(surface, color, box, 2)
        widgets.draw_text(
            surface,
            self.mid,
            (box.x + 14, box.y + 16),
            f"APPLY {offer.title.upper()} (${offer.price:,}) TO:",
            color,
            "midleft",
        )
        for k, eq in enumerate(self.run.targets(offer)):
            row = self.pick_row(k)
            hot = row.collidepoint(self.mouse)
            pygame.draw.rect(surface, theme.CARD, row)
            pygame.draw.rect(surface, color if hot else theme.CARD_EDGE, row, 2 if hot else 1)
            icon = pygame.Rect(row.x + 6, row.y + 5, row.height - 10, row.height - 10)
            pygame.draw.rect(surface, theme.BACKGROUND, icon)
            widgets.draw_icon(surface, eq, icon.inflate(-6, -6))
            where = (
                "ON PLANT"
                if eq in self.run.net.equipment
                else "FREE, ARRIVING"
                if eq in self.run.grant
                else "IN INVENTORY"
            )
            compact = row.height < 46
            ups = f"  +{len(eq.upgrades)} UPGRADED" if eq.upgrades else ""
            widgets.draw_text(
                surface,
                self.mid,
                (icon.right + 10, row.y + (4 if compact else 8)),
                f"{eq.name}  {archetype_of(eq).title}{ups}",
                theme.TAG_TEXT,
                "topleft",
            )
            widgets.draw_text(
                surface,
                self.font,
                (icon.right + 10, row.y + (20 if compact else 28)),
                where,
                theme.MUTED,
                "topleft",
            )
            widgets.draw_text(
                surface,
                self.font,
                (row.right - 12, row.centery),
                offer.item.preview(eq),
                theme.VALUE_TEXT,
                "midright",
            )
        widgets.draw_button(surface, self.font, self.cancel_rect(), "CANCEL [ESC]", theme.KEY)

import pygame

from goop_sim import settings
from goop_sim.content.archetypes import archetype_of
from goop_sim.content.store import SALE_DISCOUNT, SLOT_TITLES, column_cut, compare, delta_text
from goop_sim.run.state import RunState
from goop_sim.scenes.base import Scene
from goop_sim.sim.equipment import Decanter, Mixer, Pump, Reactor, Separator, Splitter, Tank
from goop_sim.ui import theme, widgets

TOP = theme.TOOLBAR_HEIGHT
CARD_W, CARD_H, GAP = 400, 310, 20
PANELS_BOTTOM = 178  # payout and next-contract panels end above this
SELL_CARD_W, SELL_CARD_H = 210, 84
# Screen layout, recomputed from the window size by relayout() (the Game calls it on resize).
W = H = 0
CARDS_Y = PANELS_BOTTOM
SELL = pygame.Rect(0, 0, 0, 0)


def relayout(width: int, height: int) -> None:
    """Lay the store out for a `width` x `height` drawing surface: cards centred under the
    header, the sell strip just above the bottom buttons, everything as wide as the screen; on a
    tall screen the cards sit in the middle of the room between the panels and the sell strip."""
    global W, H, SELL, CARDS_Y
    W, H = width, height
    SELL = pygame.Rect(20, max(PANELS_BOTTOM + CARD_H + 12, H - 238), W - 40, 124)
    CARDS_Y = PANELS_BOTTOM + max(0, (SELL.top - 12 - PANELS_BOTTOM - CARD_H) // 3)


relayout(*settings.MIN_SIZE)
PICK_ROW = 58

# Stand-ins for drawing an upgrade's icon (the kind of unit it improves).
_ICON_FOR = {"reactor": Reactor("R"), "column": Separator("C"), "decanter": Decanter("D"), "pump": Pump("P"), "tank": Tank("T")}


def _fee(amount: float) -> str:
    return f"-${amount:,.0f}" if round(amount) else "$0"


def _dim(color, k=0.35):
    return widgets.mix(theme.CARD, color, k)


class StoreScene(Scene):
    """Between contracts: three offers (one for the next contract, one upgrade for the plant, one
    wildcard), one of them on sale; lock one to keep it through a reroll; sell spare units back.
    The new reaction's reactor and column are free."""

    def __init__(self, game, run: RunState):
        super().__init__(game)
        self.run = run
        self.font = pygame.font.SysFont("consolas", 13)
        self.mid = pygame.font.SysFont("consolas", 15, bold=True)
        self.big = pygame.font.SysFont("consolas", 26, bold=True)
        self.grant = run.next_grant()
        self.mouse = (0, 0)
        self.flash = ""  # short message after an action
        self.flash_ok = True
        self.picking = None  # upgrade Offer waiting for a target unit
        self.sell_armed = None  # inventory unit clicked once; a second click sells it
        self.sell_scroll = 0
        theme.set_species(run.chem.species, run.chem.waste)

    def update(self, dt: float) -> None:
        self.run.settle_feed()  # the next contract's feed is sized in the background

    # -- layout ------------------------------------------------------------

    def card_rect(self, i: int) -> pygame.Rect:
        x0 = (W - (3 * CARD_W + 2 * GAP)) // 2
        return pygame.Rect(x0 + i * (CARD_W + GAP), CARDS_Y, CARD_W, CARD_H)

    def price_rect(self, i: int) -> pygame.Rect:
        card = self.card_rect(i)
        return pygame.Rect(card.x + 12, card.bottom - 44, 170, 34)

    def lock_rect(self, i: int) -> pygame.Rect:
        card = self.card_rect(i)
        return pygame.Rect(card.right - 122, card.bottom - 44, 110, 34)

    def sell_rect(self, j: int) -> pygame.Rect:
        return pygame.Rect(SELL.x + 10 + j * (SELL_CARD_W + 10) - self.sell_scroll, SELL.y + 30, SELL_CARD_W, SELL_CARD_H)

    def max_sell_scroll(self) -> int:
        content = len(self.run.inventory) * (SELL_CARD_W + 10) + 10
        return max(0, content - SELL.width)

    def reroll_rect(self) -> pygame.Rect:
        return pygame.Rect(W // 2 - 300, H - 66, 260, 46)

    def continue_rect(self) -> pygame.Rect:
        return pygame.Rect(W // 2 + 40, H - 66, 260, 46)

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
        if event.type == pygame.MOUSEMOTION:
            self.mouse = event.pos
        elif event.type == pygame.MOUSEWHEEL and SELL.collidepoint(self.mouse):
            self.sell_scroll = max(0, min(self.max_sell_scroll(), self.sell_scroll - event.y * 60))
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.on_click(event.pos)
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                self.cancel()
            elif event.key == pygame.K_RETURN and not self.picking:
                self.leave()

    def cancel(self) -> bool:
        """Esc: close the upgrade picker or disarm a sale. True if there was one (otherwise Esc
        opens the pause menu)."""
        busy = bool(self.picking or self.sell_armed)
        self.picking = None
        self.sell_armed = None
        return busy

    def scene_record(self) -> dict:
        return {"scene": "store"}

    def saved(self) -> None:
        """Autosave after anything that spends or earns money, so quitting can't undo a reroll."""
        autosave = getattr(self.game, "autosave", None)
        if autosave:
            autosave()

    def menu_rect(self) -> pygame.Rect:
        return pygame.Rect(20, H - 66, 140, 46)

    def on_click(self, pos):
        if self.picking:
            for k, eq in enumerate(self.run.targets(self.picking)):
                if self.pick_row(k).collidepoint(pos):
                    self.apply_upgrade(self.picking, eq)
                    return
            if self.cancel_rect().collidepoint(pos) or not self.picker_rect().collidepoint(pos):
                self.picking = None
            return
        for i, offer in enumerate(self.run.offers):
            if self.lock_rect(i).collidepoint(pos):
                if not offer.sold:
                    self.run.toggle_lock(offer)
                    self.say(f"{offer.title} locked: rerolls keep it." if offer.locked else f"{offer.title} unlocked.")
                return
            if self.card_rect(i).collidepoint(pos):
                self.buy(offer)
                return
        if SELL.collidepoint(pos):
            for j, eq in enumerate(self.run.inventory):
                if self.sell_rect(j).collidepoint(pos):
                    self.sell(eq)
                    return
            return
        self.sell_armed = None
        if self.reroll_rect().collidepoint(pos):
            if self.run.reroll():
                kept = next((o for o in self.run.offers if o.locked), None)
                self.say("New stock." + (f" Kept {kept.title}." if kept else ""))
                self.saved()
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
        if offer.is_upgrade:
            if not self.run.targets(offer):
                self.say(f"Nothing you own fits {offer.title}.", ok=False)
                return
            self.picking = offer  # choose the unit in the picker
            return
        if self.run.buy(offer):
            self.say(f"Bought {offer.item.name} {offer.title} for ${offer.price:,}. It's in your inventory.")
            self.saved()

    def apply_upgrade(self, offer, eq):
        preview = offer.item.preview(eq)
        if self.run.buy(offer, eq):
            self.say(f"{offer.title} on {eq.name}: {preview}.")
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

    def leave(self):
        from goop_sim.scenes.play import PlayScene

        self.run.advance(self.grant)
        self.game.change_scene(PlayScene(self.game, self.run))

    # -- drawing -------------------------------------------------------------

    def draw(self, surface):
        run = self.run
        surface.fill(theme.BACKGROUND)
        pygame.draw.rect(surface, theme.PANEL, (0, 0, W, TOP))
        widgets.draw_text(surface, self.mid, (14, TOP // 2), f"CONTRACT {run.level} COMPLETE", theme.OK, "midleft")
        widgets.draw_text(surface, self.mid, (W - 14, TOP // 2), f"${run.money:,}", theme.WARN, "midright")
        widgets.draw_text(surface, self.font, (W - 100, TOP // 2), "EQUIPMENT STORE", theme.TAG_TEXT, "midright")

        self.draw_payout(surface)
        self.draw_next(surface)
        for i, offer in enumerate(run.offers):
            self.draw_offer(surface, i, offer)
        self.draw_sell(surface)

        if self.flash:
            widgets.draw_text(surface, self.font, (W // 2, H - 84), self.flash, theme.OK if self.flash_ok else theme.ALARM)
        can_reroll = run.money >= run.reroll_cost
        locked = any(o.locked for o in run.offers)
        label = f"REROLL  ${run.reroll_cost}" + ("  (KEEPS LOCKED)" if locked else "")
        widgets.draw_button(surface, self.mid, self.reroll_rect(), label, theme.KEY if can_reroll else theme.KEY_DISABLED)
        widgets.draw_button(surface, self.mid, self.continue_rect(), "NEXT CONTRACT  [ENTER]", theme.KEY_ACTIVE)
        widgets.draw_button(surface, self.mid, self.menu_rect(), "MENU  [ESC]", theme.KEY)

        if self.picking:
            self.draw_picker(surface)

    def draw_payout(self, surface):
        pay = self.run.last_payout
        rect = pygame.Rect(20, 50, 400, 118)
        widgets.draw_frame(surface, self.font, rect, "CONTRACT PAYOUT")
        if not pay:
            return
        rows = [
            ("BASE PAY", f"${pay.base:,.0f}", theme.TEXT),
            (f"PURITY BONUS  ({pay.avg_purity:.1%} avg)", f"+${pay.purity_bonus:,.0f}", theme.OK),
            ("OFF-SPEC, SPILL, STEAM" + (", BOUGHT" if pay.bought_fee else ""), _fee(pay.offspec_fee + pay.spill_fee + pay.steam_fee + pay.bought_fee), theme.ALARM),
            ("PAID", f"${pay.total:,}", theme.WARN),
        ]
        for j, (label, value, color) in enumerate(rows):
            y = rect.y + 26 + j * 18
            font = self.font if j < 3 else self.mid
            widgets.draw_text(surface, font, (rect.x + 12, y), label, theme.TEXT, "topleft")
            widgets.draw_text(surface, font, (rect.right - 12, y), value, color, "topright")

    def draw_next(self, surface):
        rect = pygame.Rect(440, 50, W - 460, 118)
        widgets.draw_frame(surface, self.font, rect, "NEXT CONTRACT")
        nxt = self.run.next_contract
        x, y = rect.x + 12, rect.y + 28
        wants = nxt.summary if nxt else self.run.chem.target(self.run.level + 1)
        widgets.draw_text(surface, self.font, (x, y), f"WANTS {wants}", theme.TEXT, "topleft")
        if nxt and len(nxt.orders) > len(self.run.products):
            widgets.draw_text(surface, self.font, (rect.right - 12, y), "+ NEW PRODUCT OUTLET", theme.WARN, "topright")
        elif nxt and self.run.feed_pending:
            widgets.draw_text(surface, self.font, (rect.right - 12, y), "SIZING FEED...", theme.MUTED, "topright")
        elif nxt and nxt.topped_up():
            widgets.draw_text(surface, self.font, (rect.right - 12, y), f"FEED {', '.join(nxt.topped_up())}: EXTRA SUPPLIED", theme.TEXT, "topright")
        needed = [o for o in self.run.offers if o.needed and not o.sold]
        if needed:
            cost = sum(o.price for o in needed)
            short = " - YOU'RE SHORT" if cost > self.run.money else ""
            warn = f"YOUR PLANT CAN'T MEET THIS YET: BUY THE NEEDED OFFER{'S' if len(needed) > 1 else ''} (${cost:,}){short}"
            widgets.draw_text(surface, self.mid, (rect.right - 12, y + 30), warn, theme.ALARM, "topright")
        if self.grant:
            names = ", ".join(f"{eq.name} {archetype_of(eq).title.upper()}" for eq in self.grant)
            icon = pygame.Rect(x, y + 22, 40, 40)
            pygame.draw.rect(surface, theme.BACKGROUND, icon)
            widgets.draw_icon(surface, self.grant[0], icon.inflate(-6, -6))
            free = "FREE REACTOR + PUMP" if len(self.grant) > 1 else "FREE REACTOR"
            widgets.draw_text(surface, self.mid, (icon.right + 10, icon.y + 2), f"NEW REACTION - {free}", theme.OK, "topleft")
            widgets.draw_text(surface, self.font, (icon.right + 10, icon.y + 22), f"{names}  ({widgets.describe(self.grant[0])})", theme.TEXT, "topleft")
        else:
            widgets.draw_text(surface, self.mid, (x, y + 30), "No new reaction: expect more volume, higher purity, dirtier feed.", theme.WARN, "topleft")
        if nxt:
            self.draw_feeds(surface, nxt, (x, rect.bottom - 22))

    def draw_feeds(self, surface, nxt, pos):
        """One line: each raw feed (its grade if it isn't pure; NEW INLET when it arrives with
        this contract), then the BUY offer if there is one."""
        level = self.run.level + 1
        parts, warn = [], False
        for s, stock in nxt.feeds.items():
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
        end = widgets.draw_text(surface, self.font, (x, y), text, theme.WARN if warn else theme.TEXT, "topleft")
        if nxt.bought:
            widgets.draw_text(surface, self.font, (end.right + 24, y), f"OPTIONAL: BUY {nxt.bought.summary}", theme.OK, "topleft")

    def draw_offer(self, surface, i, offer):
        rect = self.card_rect(i)
        color = theme.RARITY[offer.rarity]
        hover = rect.collidepoint(self.mouse) and not self.picking
        pygame.draw.rect(surface, theme.CARD, rect)
        pygame.draw.rect(surface, color if hover and not offer.sold else _dim(color, 0.6), rect, 2)

        # Header: rarity, slot, sale/lock badges.
        head = pygame.Rect(rect.x, rect.y, rect.width, 26)
        pygame.draw.rect(surface, _dim(color, 0.45), head)
        widgets.draw_text(surface, self.mid, (head.x + 10, head.centery), offer.rarity.upper(), color, "midleft")
        if offer.needed and not offer.sold:
            tag = pygame.Rect(0, 0, 196, 20)
            tag.midright = (head.right - 6, head.centery)
            pygame.draw.rect(surface, theme.ALARM, tag, border_radius=3)
            widgets.draw_text(surface, self.font, tag.center, f"NEEDED: {offer.needed}", theme.TEXT)
        else:
            widgets.draw_text(surface, self.font, (head.right - 10, head.centery), SLOT_TITLES[offer.slot], theme.TEXT, "midright")
        if offer.sale and not offer.sold:
            badge = pygame.Rect(0, 0, 92, 20)
            badge.center = (head.centerx - 40 if offer.needed else head.centerx - 6, head.centery)
            pygame.draw.rect(surface, theme.SALE, badge, border_radius=3)
            widgets.draw_text(surface, self.font, badge.center, f"SALE -{SALE_DISCOUNT:.0%}", theme.BACKGROUND)

        # Icon and title block.
        icon = pygame.Rect(rect.x + 12, head.bottom + 10, 88, 88)
        pygame.draw.rect(surface, theme.BACKGROUND, icon)
        pygame.draw.rect(surface, _dim(color, 0.5), icon, 1)
        if offer.is_upgrade:
            kind = offer.item.type.kinds[0]
            widgets.draw_icon(surface, _ICON_FOR[kind], icon.inflate(-30, -30).move(-8, 4))
            self.draw_up_arrow(surface, icon, color)
        else:
            widgets.draw_icon(surface, offer.item, icon.inflate(-18, -18))
        x = icon.right + 12
        widgets.draw_text(surface, self.mid, (x, icon.y), offer.title.upper(), color, "topleft")
        widgets.draw_text(surface, self.font, (x, icon.y + 20), self.subtitle(offer), theme.TAG_TEXT, "topleft")
        y = icon.y + 40
        for line in widgets.wrap(self.font, offer.blurb, rect.right - x - 12)[:2]:
            widgets.draw_text(surface, self.font, (x, y), line, theme.TEXT, "topleft")
            y += 16

        # Body: stat bars vs what you own, or the upgrade's effect and targets.
        body_y = icon.bottom + 14
        if offer.is_upgrade:
            self.draw_upgrade_body(surface, rect, body_y, offer)
        else:
            self.draw_stats(surface, rect, body_y, offer.item)

        # Footer: price and lock.
        price = self.price_rect(i)
        affordable = offer.price <= self.run.money
        if offer.sold:
            widgets.draw_button(surface, self.mid, price, "SOLD", theme.KEY_DISABLED, theme.MUTED)
        else:
            fill = theme.KEY_ACTIVE if affordable else theme.KEY_DISABLED
            widgets.draw_button(surface, self.mid, price, f"${offer.price:,}", fill)
            if offer.sale:
                was = widgets.draw_text(surface, self.font, (price.right + 10, price.centery), f"${offer.base_price:,}", theme.MUTED, "midleft")
                pygame.draw.line(surface, theme.MUTED, (was.left - 1, was.centery), (was.right + 1, was.centery), 1)
            elif not affordable:
                widgets.draw_text(surface, self.font, (price.right + 10, price.centery), "CAN'T AFFORD", theme.ALARM, "midleft")
            lock = self.lock_rect(i)
            widgets.draw_button(surface, self.font, lock, "LOCKED" if offer.locked else "LOCK", theme.KEY_ACTIVE if offer.locked else theme.KEY)
        if offer.sold:
            veil = pygame.Surface(rect.size, pygame.SRCALPHA)
            veil.fill((0, 0, 0, 120))
            surface.blit(veil, rect.topleft)
            plate = pygame.Rect(0, 0, 150, 44)
            plate.center = rect.center
            pygame.draw.rect(surface, theme.PANEL, plate)
            pygame.draw.rect(surface, theme.MUTED, plate, 2)
            widgets.draw_text(surface, self.big, plate.center, "SOLD", theme.MUTED)
        elif offer.locked:
            pygame.draw.rect(surface, theme.KEY_ACTIVE, rect.inflate(6, 6), 2)

    def subtitle(self, offer) -> str:
        if offer.is_upgrade:
            kinds = " OR ".join(k.upper() for k in offer.item.type.kinds)
            return f"UPGRADE FOR A {kinds}"
        eq = offer.item
        if isinstance(eq, Reactor):
            return f"{eq.name}  {eq.reaction.label}"
        if isinstance(eq, Separator):
            return f"{eq.name}  {column_cut(eq)}"
        return f"{eq.name}  {widgets.describe(eq)}"

    def draw_up_arrow(self, surface, icon, color):
        c = (icon.right - 24, icon.y + 30)
        pygame.draw.polygon(surface, color, [(c[0], c[1] - 18), (c[0] + 14, c[1]), (c[0] + 5, c[1]), (c[0] + 5, c[1] + 18), (c[0] - 5, c[1] + 18), (c[0] - 5, c[1]), (c[0] - 14, c[1])])

    def draw_stats(self, surface, rect, y, eq):
        rows = compare(eq, self.run.owned)
        for stat, best in rows:
            widgets.draw_text(surface, self.font, (rect.x + 12, y), stat.label, theme.MUTED, "topleft")
            widgets.draw_text(surface, self.font, (rect.x + 132, y), stat.text, theme.VALUE_TEXT, "topleft")
            text, sign = delta_text(stat, best)
            tone = theme.OK if sign > 0 else theme.ALARM if sign < 0 else theme.MUTED
            widgets.draw_text(surface, self.font, (rect.right - 12, y), text, tone, "topright")
            bar = pygame.Rect(rect.x + 12, y + 17, rect.width - 24, 8)
            widgets.draw_bar(surface, bar, stat.value / stat.scale, theme.RARITY[eq.rarity])
            if best is not None:  # tick where your best owned unit sits
                bx = bar.x + round(bar.width * max(0.0, min(1.0, best / stat.scale)))
                pygame.draw.line(surface, theme.TEXT, (bx, bar.y - 3), (bx, bar.bottom + 2), 2)
            y += 34
        if not rows:
            return
        if all(best is None for _stat, best in rows):
            note = "Nothing comparable owned yet." if not isinstance(eq, Reactor) else "You have no reactor for this reaction yet."
            widgets.draw_text(surface, self.font, (rect.x + 12, y), note, theme.MUTED, "topleft")
        else:
            widgets.draw_text(surface, self.font, (rect.x + 12, y), "| marks your best owned unit", theme.MUTED, "topleft")

    def draw_upgrade_body(self, surface, rect, y, offer):
        up = offer.item
        widgets.draw_text(surface, self.mid, (rect.x + 12, y), up.effect, theme.VALUE_TEXT, "topleft")
        targets = self.run.targets(offer)
        names = ", ".join(eq.name for eq in targets[:4]) + (f" +{len(targets) - 4} MORE" if len(targets) > 4 else "")
        widgets.draw_text(surface, self.font, (rect.x + 12, y + 26), f"FITS {len(targets)} OF YOUR UNITS: {names or '-'}", theme.TEXT, "topleft")
        if targets:
            best = targets[0]
            widgets.draw_text(surface, self.font, (rect.x + 12, y + 46), f"e.g. {best.name}: {up.preview(best)}", theme.MUTED, "topleft")
        widgets.draw_text(surface, self.font, (rect.x + 12, y + 70), "Buy, then pick which unit gets it.", theme.MUTED, "topleft")

    def draw_sell(self, surface):
        widgets.draw_frame(surface, self.font, SELL, "SELL FROM INVENTORY  -  50% BACK  (click twice)")
        inv = self.run.inventory
        if not inv:
            widgets.draw_text(surface, self.font, SELL.center, "Inventory empty. Units on the plant must go back to the inventory to be sold.", theme.MUTED)
            return
        widgets.draw_text(surface, self.font, (SELL.right - 10, SELL.y + 10), "wheel to scroll" if self.max_sell_scroll() else "", theme.MUTED, "midright")
        clip = surface.get_clip()
        surface.set_clip(SELL.inflate(-4, -4))
        for j, eq in enumerate(inv):
            r = self.sell_rect(j)
            if r.right < SELL.x or r.x > SELL.right:
                continue
            armed = eq is self.sell_armed
            pygame.draw.rect(surface, theme.CARD, r)
            pygame.draw.rect(surface, theme.ALARM if armed else theme.RARITY[eq.rarity] if r.collidepoint(self.mouse) else theme.CARD_EDGE, r, 2 if armed else 1)
            pygame.draw.rect(surface, theme.RARITY[eq.rarity], (r.x, r.y, 4, r.height))
            icon = pygame.Rect(r.x + 10, r.y + 8, 40, 40)
            pygame.draw.rect(surface, theme.BACKGROUND, icon)
            widgets.draw_icon(surface, eq, icon.inflate(-6, -6))
            name = widgets.draw_text(surface, self.font, (icon.right + 8, r.y + 8), eq.name, theme.TAG_TEXT, "topleft")
            if eq.upgrades:
                widgets.draw_text(surface, self.font, (name.right + 6, r.y + 8), f"+{len(eq.upgrades)}", theme.UPGRADED, "topleft")
            widgets.draw_text(surface, self.font, (icon.right + 8, r.y + 26), archetype_of(eq).title, theme.RARITY[eq.rarity], "topleft")
            label = f"SELL ${self.run.sell_price(eq):,}" + ("  - CONFIRM?" if armed else "")
            widgets.draw_text(surface, self.font, (r.x + 10, r.bottom - 14), label, theme.ALARM if armed else theme.WARN, "midleft")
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
        widgets.draw_text(surface, self.mid, (box.x + 14, box.y + 16), f"APPLY {offer.title.upper()} (${offer.price:,}) TO:", color, "midleft")
        for k, eq in enumerate(self.run.targets(offer)):
            row = self.pick_row(k)
            hot = row.collidepoint(self.mouse)
            pygame.draw.rect(surface, theme.CARD, row)
            pygame.draw.rect(surface, color if hot else theme.CARD_EDGE, row, 2 if hot else 1)
            icon = pygame.Rect(row.x + 6, row.y + 5, row.height - 10, row.height - 10)
            pygame.draw.rect(surface, theme.BACKGROUND, icon)
            widgets.draw_icon(surface, eq, icon.inflate(-6, -6))
            where = "ON PLANT" if eq in self.run.net.equipment else "FREE, ARRIVING" if eq in self.run.grant else "IN INVENTORY"
            compact = row.height < 46
            ups = f"  +{len(eq.upgrades)} UPGRADED" if eq.upgrades else ""
            widgets.draw_text(surface, self.mid, (icon.right + 10, row.y + (4 if compact else 8)), f"{eq.name}  {archetype_of(eq).title}{ups}", theme.TAG_TEXT, "topleft")
            widgets.draw_text(surface, self.font, (icon.right + 10, row.y + (20 if compact else 28)), where, theme.MUTED, "topleft")
            widgets.draw_text(surface, self.font, (row.right - 12, row.centery), offer.item.preview(eq), theme.VALUE_TEXT, "midright")
        widgets.draw_button(surface, self.font, self.cancel_rect(), "CANCEL [ESC]", theme.KEY)

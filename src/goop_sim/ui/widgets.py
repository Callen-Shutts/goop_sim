"""Drawing for the dark HMI look: shaded vessels, colored pipes with moving flow, value boxes, icons."""

import itertools
import math

import pygame

from goop_sim.content.archetypes import archetype_of, kind_of
from goop_sim.sim.chemistry import BOILS_TOGETHER_LIMIT, HEAT_LOSS, SIZE_NAMES
from goop_sim.sim.equipment import (
    OPENINGS,
    Crystalliser,
    Decanter,
    Equipment,
    Feed,
    Membrane,
    Mixer,
    Outlet,
    Pump,
    Reactor,
    Separator,
    Splitter,
    Tank,
)
from goop_sim.sim.network import Port
from goop_sim.sim.stream import Stream
from goop_sim.ui import theme
from goop_sim.ui.geometry import PORT_RADIUS, all_ports, fit_rect, port_pos, rect_of

# -- color helpers ----------------------------------------------------------


def mix(a, b, t: float):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def blend(stream: Stream):
    """Volume-weighted blend of species colors, or None for an empty stream."""
    total = stream.total()
    if total <= 1e-9:
        return None
    rgb = [0.0, 0.0, 0.0]
    for species, gal in stream.items():
        color = theme.SPECIES.get(species, theme.MUTED)
        for i in range(3):
            rgb[i] += color[i] * gal / total
    return tuple(round(c) for c in rgb)


# -- primitives -------------------------------------------------------------

_cylinders: dict = {}


def _cylinder(w: int, h: int, radius: int) -> pygame.Surface:
    """Gray body shaded left-to-right like a lit cylinder, with rounded ends. Cached per size."""
    key = (w, h, radius)
    surf = _cylinders.get(key)
    if surf is None:
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        for x in range(w):
            u = x / max(1, w - 1)
            k = max(0.0, math.cos((u - 0.35) * math.pi * 0.95))
            pygame.draw.line(surf, mix(theme.VESSEL_DARK, theme.VESSEL_LIGHT, k), (x, 0), (x, h - 1))
        mask = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, w, h), border_radius=radius)
        surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        _cylinders[key] = surf
    return surf


def draw_vessel(surface, rect, radius):
    surface.blit(_cylinder(rect.width, rect.height, radius), rect.topleft)
    pygame.draw.rect(surface, theme.OUTLINE, rect, 1, border_radius=radius)


def draw_text(surface, font, pos, text, color=theme.TEXT, anchor="center"):
    img = font.render(text, True, color)
    surface.blit(img, img.get_rect(**{anchor: pos}))
    return img.get_rect(**{anchor: pos})


def wrap(font, text: str, width: int) -> list[str]:
    """Split `text` into lines that fit `width` pixels."""
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and font.size(trial)[0] > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return lines + ([line] if line else [])


def special(eq: Equipment) -> bool:
    """Has an archetype beyond its kind's standard one (bought in the store)."""
    return bool(eq.trait) and not eq.trait.endswith(".standard")


def draw_value_box(surface, font, center, text, color=theme.VALUE_TEXT, edge=theme.VALUE_EDGE):
    img = font.render(text, True, color)
    rect = img.get_rect(center=center).inflate(8, 4)
    pygame.draw.rect(surface, theme.VALUE_BOX, rect)
    pygame.draw.rect(surface, edge, rect, 1)
    surface.blit(img, img.get_rect(center=center))
    return rect


def draw_button(surface, font, rect, text, fill=theme.KEY, text_color=theme.TEXT, edge=theme.KEY_EDGE):
    pygame.draw.rect(surface, fill, rect)
    pygame.draw.rect(surface, edge, rect, 1)
    # bevel like an old softkey
    pygame.draw.line(surface, mix(fill, (255, 255, 255), 0.25), rect.topleft, (rect.right - 1, rect.top))
    draw_text(surface, font, rect.center, text, text_color)


def draw_bar(surface, rect, fraction, color, edge=theme.VALUE_EDGE):
    pygame.draw.rect(surface, theme.VALUE_BOX, rect)
    w = round(rect.width * max(0.0, min(1.0, fraction)))
    if w > 0:
        pygame.draw.rect(surface, color, (rect.x, rect.y, w, rect.height))
    pygame.draw.rect(surface, edge, rect, 1)


# -- pipes --------------------------------------------------------------------


def pipe_fill(pipe) -> list[tuple[float, float, tuple]]:
    """What a pipe holds as (start, end, color) fractions of its length, measured from the inlet
    end: the newest liquid is nearest the inlet, the oldest furthest along. A pipe with no holdup
    is shown full of whatever passed through it last."""
    cap = pipe.capacity_gal
    if cap <= 0:
        color = blend(pipe.carried)
        return [(0.0, 1.0, color)] if color else []
    out, at = [], 0.0
    for slug in reversed(pipe.slugs):
        size = slug.total() / cap
        color = blend(slug)
        if color and size > 0:
            end = min(1.0, at + size)
            if out and out[-1][2] == color:
                out[-1] = (out[-1][0], end, color)
            else:
                out.append((at, end, color))
        at = min(1.0, at + size)
    return out


def part_of(points, lengths, total, f0, f1):
    """Points of the polyline between fractions f0 and f1 of its length."""
    d0, d1 = f0 * total, f1 * total
    out, run = [], 0.0
    for (a, b), seg in zip(itertools.pairwise(points), lengths):
        if seg <= 0:
            continue
        lo, hi = max(d0, run), min(d1, run + seg)
        if lo <= hi:
            av, bv = pygame.Vector2(a), pygame.Vector2(b)
            p0 = av + (bv - av) * ((lo - run) / seg)
            p1 = av + (bv - av) * ((hi - run) / seg)
            if not out:
                out.append(p0)
            out.append(p1)
        run += seg
    return out


def draw_pipe(surface, points, fill, flow_gpm: float, t: float, highlight=False):
    """A pipe drawn with what it holds (`fill` from `pipe_fill`), so a front of liquid moves along
    it as it fills, and dots move through the filled part while it flows."""
    wall = theme.PIPE_HOVER if highlight else theme.PIPE_WALL
    pygame.draw.lines(surface, wall, False, points, 10)
    for p in points:
        pygame.draw.circle(surface, wall, p, 5)
    pygame.draw.lines(surface, theme.PIPE_EMPTY, False, points, 6)
    lengths = [pygame.Vector2(a).distance_to(b) for a, b in itertools.pairwise(points)]
    total = sum(lengths)
    if total <= 0 or not fill:
        return
    for f0, f1, color in fill:
        part = part_of(points, lengths, total, f0, f1)
        if len(part) >= 2:
            pygame.draw.lines(surface, color, False, part, 6)
            for p in part[1:-1]:
                pygame.draw.circle(surface, color, p, 3)
    if flow_gpm <= 0:
        return
    filled = fill[-1][1] * total
    spacing = 22
    speed = 25 + min(flow_gpm, 800) / 5  # px per second
    d = (t * speed) % spacing
    run = 0.0
    for (a, b), length in zip(itertools.pairwise(points), lengths):
        av, bv = pygame.Vector2(a), pygame.Vector2(b)
        while length > 0 and d <= length and run + d <= filled:
            at = run + d
            color = next((c for f0, f1, c in fill if f0 * total <= at <= f1 * total), fill[-1][2])
            pygame.draw.circle(surface, mix(color, (255, 255, 255), 0.65), av + (bv - av) * (d / length), 2)
            d += spacing
        if run + d > filled:
            break
        d -= length
        run += length


def color_at(points, fill, point):
    """Color of the liquid at `point` (one of `points`) along a pipe drawn through `points`, or
    None where that part of the pipe is still empty."""
    run, at = 0.0, None
    for a, b in itertools.pairwise(points):
        if a == point:
            at = run
            break
        run += pygame.Vector2(a).distance_to(b)
    total = sum(pygame.Vector2(a).distance_to(b) for a, b in itertools.pairwise(points))
    if at is None or total <= 0:
        return None
    f = at / total
    return next((color for f0, f1, color in fill if f0 - 1e-9 <= f <= f1 + 1e-9), None)


def draw_hop(surface, arc, color, highlight=False):
    """Redraw a line-jump arc on top of the pipe it crosses, with a background gap around it."""
    pygame.draw.lines(surface, theme.BACKGROUND, False, arc, 14)
    pygame.draw.lines(surface, theme.PIPE_HOVER if highlight else theme.PIPE_WALL, False, arc, 10)
    pygame.draw.lines(surface, color or theme.PIPE_EMPTY, False, arc, 6)


def outlet_names(eq: Equipment) -> tuple[str, str]:
    """What a separator's or splitter's two outlets are called."""
    if isinstance(eq, Decanter):
        return "ORG", "AQ"
    if isinstance(eq, Crystalliser):
        return "CRYSTALS", "LIQUID"
    if isinstance(eq, Membrane):
        return "PASSED", "HELD"
    return "TOP", "BTM"


def pipe_details(pipe, dt: float, running: bool) -> list[str]:
    """Tooltip for a pipe: where it runs, flow, and composition of what it carried last step."""

    def end(port):
        eq = port.equipment
        if port.kind == "out" and isinstance(eq, (Separator, Splitter)):
            return f"{eq.name} {outlet_names(eq)[port.index]}"
        return eq.name

    lines = [f"PIPE {end(pipe.out)} -> {end(pipe.into)}"]
    if pipe.capacity_gal > 0:
        lines.append(f" HOLDS {pipe.held_gal:,.0f}/{pipe.capacity_gal:,.0f} GAL")
    total = pipe.carried.total()
    if total <= 1e-9 or dt <= 0:
        lines.append(" NO FLOW")
        return lines
    gpm = total * 60 / dt
    lines.append(f" FLOW {gpm:,.0f} GPM" + ("" if running else "  (paused)"))
    for species in theme.SPECIES:
        gal = pipe.carried.get(species, 0.0)
        if gal / total >= 0.0005:
            lines.append(f"  {species} {gal / total:6.1%}  {gal * 60 / dt:7,.1f} GPM")
    return lines


# -- equipment ----------------------------------------------------------------


def _tag_points(rect):
    tip = min(16, rect.width // 5)
    return [
        rect.topleft,
        (rect.right - tip, rect.top),
        (rect.right, rect.centery),
        (rect.right - tip, rect.bottom),
        rect.bottomleft,
    ]


def _draw_crystalliser(surface, rect):
    """A jacketed tank with a cone bottom and crystals growing in it."""
    cone = rect.height // 3
    tank = pygame.Rect(rect.x, rect.y, rect.width, rect.height - cone)
    tip = max(3, rect.width // 8)
    shape = [
        (tank.x + 2, tank.bottom - 4),
        (tank.right - 3, tank.bottom - 4),
        (rect.centerx + tip, rect.bottom - 1),
        (rect.centerx - tip, rect.bottom - 1),
    ]
    pygame.draw.polygon(surface, theme.VESSEL_DARK, shape)
    pygame.draw.polygon(surface, theme.OUTLINE, shape, 1)
    draw_vessel(surface, tank, max(4, rect.width // 8))
    for fx, fy, size in ((0.3, 0.36, 0.13), (0.64, 0.28, 0.1), (0.52, 0.52, 0.16)):
        c = (rect.x + round(rect.width * fx), rect.y + round(rect.height * fy))
        r = max(2, round(rect.width * size))
        for angle in (0, 60, 120):
            dx, dy = r * math.cos(math.radians(angle)), r * math.sin(math.radians(angle))
            ends = (c[0] - dx, c[1] - dy), (c[0] + dx, c[1] + dy)
            pygame.draw.line(surface, theme.ICE, *ends, 2 if r > 5 else 1)


def _draw_membrane(surface, rect):
    """A flat module: the sieve is a dashed diagonal from the inlet end to the outlets."""
    draw_vessel(surface, rect, max(3, rect.height // 5))
    inner = rect.inflate(-rect.width // 6, -rect.height // 4)
    dashes = 7
    for i in range(dashes):
        a, b = i / dashes, (i + 0.55) / dashes
        pygame.draw.line(
            surface,
            theme.ICE,
            (inner.x + inner.width * a, inner.bottom - inner.height * a),
            (inner.x + inner.width * b, inner.bottom - inner.height * b),
            3 if rect.height > 24 else 2,
        )


def draw_body(surface, eq: Equipment, rect: pygame.Rect, font=None):  # noqa: C901 - complexity debt, see CONTRIBUTING.md
    """The equipment's symbol inside `rect`. Used full size on the canvas and tiny for icons."""
    small = rect.height < 50
    if isinstance(eq, Tank):
        draw_vessel(surface, rect, max(3, rect.width // 5))
        inset = max(2, rect.width // 10)
        glass = rect.inflate(-2 * inset, -2 * inset)
        pygame.draw.rect(surface, theme.GLASS, glass)
        frac = min(1.0, eq.volume_gal / eq.capacity_gal) if eq.capacity_gal else 0.0
        color = blend(eq.content)
        h = round(glass.height * frac)
        if color and h > 0:
            level = pygame.Rect(glass.x, glass.bottom - h, glass.width, h)
            pygame.draw.rect(surface, color, level)
            pygame.draw.line(
                surface, mix(color, (255, 255, 255), 0.5), level.topleft, (level.right - 1, level.top)
            )
        elif small:
            pygame.draw.rect(
                surface, theme.PALETTE[0], (glass.x, glass.centery, glass.width, glass.height // 2)
            )
        pygame.draw.rect(surface, theme.OUTLINE, glass, 1)
        if eq.level_control and not small:  # level setpoint: a line across the glass and a pointer
            sy = glass.bottom - round(glass.height * eq.level_sp)
            pygame.draw.line(surface, theme.TAG_TEXT, (glass.x, sy), (glass.right - 1, sy), 1)
            pygame.draw.polygon(
                surface, theme.TAG_TEXT, [(rect.x - 1, sy - 4), (rect.x + 5, sy), (rect.x - 1, sy + 4)]
            )
    elif isinstance(eq, Pump):
        r = min(rect.width, rect.height) // 2
        c = rect.center
        base = [
            (c[0] - r, rect.bottom),
            (c[0] + r, rect.bottom),
            (c[0] + r // 2, c[1]),
            (c[0] - r // 2, c[1]),
        ]
        pygame.draw.polygon(surface, theme.VESSEL_DARK, base)
        pygame.draw.circle(surface, theme.VESSEL_DARK, c, r)
        pygame.draw.circle(surface, theme.VESSEL_LIGHT, (c[0] - r // 5, c[1] - r // 5), round(r * 0.75))
        pygame.draw.circle(surface, theme.OUTLINE, c, r, 1)
        color = theme.RUN if eq.running else theme.STOP
        k = r * 0.55
        tri = [(c[0] + k, c[1]), (c[0] - k * 0.6, c[1] - k * 0.8), (c[0] - k * 0.6, c[1] + k * 0.8)]
        pygame.draw.polygon(surface, color, tri)
    elif isinstance(eq, Reactor):
        motor_h = max(3, rect.height // 9)
        body = pygame.Rect(rect.x, rect.y + motor_h + 2, rect.width, rect.height - motor_h - 2)
        draw_vessel(surface, body, rect.width // 3)
        motor = pygame.Rect(0, 0, max(4, rect.width // 6), motor_h)
        motor.midbottom = (rect.centerx, body.top + 1)
        pygame.draw.rect(surface, theme.VESSEL_DARK, motor)
        pygame.draw.line(
            surface,
            theme.OUTLINE,
            (rect.centerx, body.top),
            (rect.centerx, body.centery + body.height // 5),
            max(1, rect.width // 40),
        )
        blade = rect.width // 4
        y = body.centery + body.height // 5
        pygame.draw.line(
            surface,
            theme.OUTLINE,
            (rect.centerx - blade, y),
            (rect.centerx + blade, y),
            max(1, rect.width // 30),
        )
        if not small and eq.volume_gal:
            # Level gauge on the shell, like a tank's sight glass.
            glass = pygame.Rect(0, 0, max(6, rect.width // 9), body.height // 2)
            glass.center = (rect.centerx + rect.width // 4, body.centery + 2)
            pygame.draw.rect(surface, theme.GLASS, glass)
            color = blend(eq.content)
            h = round(glass.height * eq.level)
            if color and h > 0:
                pygame.draw.rect(surface, color, (glass.x, glass.bottom - h, glass.width, h))
            pygame.draw.rect(surface, theme.OUTLINE, glass, 1)
    elif isinstance(eq, Decanter):  # a horizontal drum: organic layer over the aqueous one
        draw_vessel(surface, rect, rect.height // 2)
        mid = rect.centery + 2
        pygame.draw.line(
            surface,
            theme.VESSEL_DARK,
            (rect.x + rect.height // 3, mid),
            (rect.right - rect.height // 3, mid),
            2,
        )
        weir = pygame.Rect(0, 0, 3, rect.height // 2)
        weir.midbottom = (rect.x + rect.width * 2 // 3, rect.bottom - 3)
        pygame.draw.rect(surface, theme.VESSEL_DARK, weir)
    elif isinstance(eq, Crystalliser):
        _draw_crystalliser(surface, rect)
    elif isinstance(eq, Membrane):
        _draw_membrane(surface, rect)
    elif isinstance(eq, Separator):
        draw_vessel(surface, rect, rect.width // 2)
        gap = max(4, rect.height // 11)
        for y in range(rect.y + gap * 2, rect.bottom - gap, gap):
            pygame.draw.line(surface, theme.VESSEL_DARK, (rect.x + 3, y), (rect.right - 4, y), 1)
    elif isinstance(eq, Splitter):
        c = rect.center
        left = [rect.topleft, c, rect.bottomleft]
        right = [(rect.right, rect.top), c, (rect.right, rect.bottom)]
        for tri in (left, right):
            pygame.draw.polygon(surface, theme.VESSEL_LIGHT, tri)
            pygame.draw.polygon(surface, theme.OUTLINE, tri, 1)
        pygame.draw.circle(surface, theme.VESSEL_DARK, c, max(2, rect.height // 6))
    elif isinstance(eq, Mixer):
        r = min(rect.width, rect.height) // 2
        pygame.draw.circle(surface, theme.VESSEL_LIGHT, rect.center, r)
        pygame.draw.circle(surface, theme.OUTLINE, rect.center, r, 1)
        k = round(r * 0.6)
        cx, cy = rect.center
        pygame.draw.line(surface, theme.VESSEL_DARK, (cx - k, cy - k), (cx + k, cy + k), 2)
        pygame.draw.line(surface, theme.VESSEL_DARK, (cx - k, cy + k), (cx + k, cy - k), 2)
    else:
        if isinstance(eq, Feed):
            color = theme.FEED_TAG
        else:
            color = theme.WASTE_TAG if eq.name == "WASTE" else theme.PRODUCT_TAG
        pts = _tag_points(rect)
        pygame.draw.polygon(surface, color, pts)
        pygame.draw.polygon(surface, theme.TEXT, pts, 1)
        if font and not small:
            draw_text(surface, font, (rect.x + 8, rect.y + 6), eq.name, theme.TEXT, "topleft")


def draw_upgrade_badge(surface, font, rect: pygame.Rect, count: int) -> None:
    """Gold "+N" tab on a unit's top-right corner: it has N store upgrades."""
    img = font.render(f"+{count}", True, theme.BACKGROUND)
    badge = img.get_rect().inflate(8, 2)
    badge.bottomleft = (rect.right - 4, rect.y + 6)
    pygame.draw.rect(surface, theme.UPGRADED, badge, border_radius=4)
    surface.blit(img, img.get_rect(center=badge.center))


def draw_equipment(  # noqa: C901 - complexity debt, see CONTRIBUTING.md
    surface, font, eq: Equipment, pos=None, ports=True, highlight=None, selected=False, spec=None
):
    rect = rect_of(eq, pos)
    if selected:
        pygame.draw.rect(surface, theme.SELECT, rect.inflate(14, 14), 1)
    draw_body(surface, eq, rect, font)
    if isinstance(eq, Tank):
        draw_text(surface, font, (rect.centerx, rect.y - 30), eq.name, theme.TAG_TEXT)
        pct = eq.volume_gal / eq.capacity_gal if eq.capacity_gal else 0
        draw_value_box(
            surface,
            font,
            (rect.centerx, rect.y - 12),
            f"{pct:4.0%}",
            theme.WARN if pct > 0.95 else theme.VALUE_TEXT,
        )
        draw_value_box(surface, font, (rect.centerx, rect.bottom + 12), f"{eq.volume_gal:,.0f} GAL")
    elif isinstance(eq, Pump):
        draw_text(surface, font, (rect.centerx, rect.y - 12), eq.name, theme.TAG_TEXT)
        draw_value_box(surface, font, (rect.centerx, rect.bottom + 12), f"{eq.flow_gpm:.0f} GPM")
    elif isinstance(eq, Reactor):
        draw_text(surface, font, (rect.centerx, rect.y - 12), eq.name, theme.TAG_TEXT)
        side = "*" if eq.side else ""
        draw_value_box(
            surface,
            font,
            (rect.centerx, rect.bottom + 12),
            f"{eq.reaction.label} {eq.conversion:.0%}{side}",
            theme.TAG_TEXT,
        )
        _draw_load(surface, font, (rect.centerx, rect.bottom + 32), eq)
    elif isinstance(eq, Separator):
        draw_text(surface, font, (rect.centerx, rect.y - 12), eq.name, theme.TAG_TEXT)
        _draw_load(surface, font, (rect.centerx, rect.bottom + 12), eq)
        if eq.distills:  # the cut: light key | heavy key
            light, heavy = eq.keys
            draw_value_box(
                surface,
                font,
                (rect.centerx, rect.bottom + 32),
                f"{light}|{heavy} R{eq.reflux:g}",
                theme.TAG_TEXT,
            )
        elif isinstance(eq, Decanter):
            draw_value_box(surface, font, (rect.centerx, rect.bottom + 32), "ORG/AQ", theme.TAG_TEXT)
        elif isinstance(eq, Membrane):
            draw_value_box(
                surface, font, (rect.centerx, rect.bottom + 32), f"OPEN {opening_text(eq)}", theme.TAG_TEXT
            )
        elif isinstance(eq, Crystalliser):
            draw_value_box(
                surface,
                font,
                (rect.centerx, rect.bottom + 32),
                f">{eq.freeze_from:.0%} FREEZES",
                theme.TAG_TEXT,
            )
        if ports:
            for i, (text, dy) in enumerate(zip(outlet_names(eq), (-13, 13))):
                x, y = port_pos(Port(eq, "out", i), pos)
                draw_text(surface, font, (x + 6, y + dy), text, theme.MUTED, "midleft")
    elif isinstance(eq, Splitter):
        draw_text(surface, font, (rect.centerx, rect.y - 12), eq.name, theme.TAG_TEXT)
        draw_value_box(surface, font, (rect.centerx, rect.bottom + 12), f"{eq.ratio:.0%}/{1 - eq.ratio:.0%}")
    elif isinstance(eq, Mixer):
        draw_text(surface, font, (rect.centerx, rect.y - 12), eq.name, theme.TAG_TEXT)
    elif isinstance(eq, Feed):
        draw_value_box(surface, font, (rect.centerx - 8, rect.bottom - 14), f"{eq.stock.total():,.0f} GAL")
        y = rect.bottom + 12
        if eq.price:
            draw_text(surface, font, (rect.centerx - 8, y), f"${eq.price:.2f}/GAL", theme.WARN)
            y += 14
        total = eq.stock.total()
        main = eq.stock.dominant()
        if main and eq.stock.fraction(main) < 0.9995:  # a contaminated feed shows what is in it
            parts = sorted(((v / total, k) for k, v in eq.stock.items() if v / total > 0.0005), reverse=True)
            draw_text(
                surface, font, (rect.centerx - 8, y), "  ".join(f"{k} {f:.0%}" for f, k in parts), theme.WARN
            )
    elif isinstance(eq, Outlet):
        if spec:
            species, purity = spec
            if eq.inflow.total() > 0:
                p = eq.inflow.fraction(species)
                ok = p >= purity - 1e-9
                draw_value_box(
                    surface,
                    font,
                    (rect.centerx - 8, rect.bottom - 14),
                    f"{species} {p:.0%}",
                    theme.OK if ok else theme.ALARM,
                    theme.OK if ok else theme.ALARM,
                )
            else:
                draw_value_box(
                    surface, font, (rect.centerx - 8, rect.bottom - 14), f"{species} --%", theme.MUTED
                )
        else:
            draw_value_box(
                surface, font, (rect.centerx - 8, rect.bottom - 14), f"{eq.received.total():,.0f} GAL"
            )
    if eq.upgrades:
        pygame.draw.rect(surface, theme.UPGRADED, rect.inflate(6, 6), 1, border_radius=4)
        draw_upgrade_badge(surface, font, rect, len(eq.upgrades))
    if ports:
        for port in all_ports(eq):
            center = port_pos(port, pos)
            hot = port == highlight
            pygame.draw.circle(surface, theme.PORT_HOT if hot else theme.PORT_FILL, center, PORT_RADIUS)
            pygame.draw.circle(surface, theme.PORT_RING, center, PORT_RADIUS, 1)


def _draw_load(surface, font, center, eq):
    """Load vs rating; turns red when the unit is pushed past it."""
    rated = eq.capacity_gpm if isinstance(eq, Separator) else eq.rated_gpm
    over = eq.load_gpm > rated + 0.5
    color = theme.ALARM if over else theme.VALUE_TEXT
    draw_value_box(
        surface,
        font,
        center,
        f"{eq.load_gpm:.0f}/{rated:.0f} GPM",
        color,
        theme.ALARM if over else theme.VALUE_EDGE,
    )


def draw_icon(surface, eq: Equipment, box: pygame.Rect):
    draw_body(surface, eq, fit_rect(eq, box))


# -- text for cards and tooltips ----------------------------------------------


def describe(eq: Equipment) -> str:
    """One-line summary for an inventory card."""
    if isinstance(eq, Pump):
        return f"PUMP {eq.min_gpm:.0f}-{eq.max_gpm:.0f} GPM"
    if isinstance(eq, Tank):
        return f"TANK {eq.capacity_gal:,.0f} GAL"
    if isinstance(eq, Reactor):
        side = "*" if eq.side else ""
        return f"{eq.reaction.label} {eq.conversion:.0%}{side} <{eq.rated_gpm:.0f}"
    if isinstance(eq, Decanter):
        return f"DECANTER {1 - eq.leak:.0%} BY PHASE <{eq.rated_gpm:.0f}"
    if isinstance(eq, Crystalliser):
        return f"CRYSTALLISER {eq.crystal_purity:.1%} <{eq.rated_gpm:.0f}"
    if isinstance(eq, Membrane):
        return f"MEMBRANE BY SIZE <{eq.rated_gpm:.0f}"
    if isinstance(eq, Separator) and eq.distills:
        return f"COLUMN {eq.stages:.0f} STAGES <{eq.rated_gpm:.0f}"
    if isinstance(eq, Separator):
        tops = "".join(s for s, f in eq.top.items() if f >= 0.5)
        return f"COLUMN TOP:{tops or '-'} <{eq.rated_gpm:.0f}"
    if isinstance(eq, Splitter):
        return f"SPLITTER {eq.step:.0%} STEPS"
    if isinstance(eq, Mixer):
        return f"MIXER {eq.n_in}>1"
    return ""


def opening_text(eq: Membrane) -> str:
    return f"{eq.opening + 1}/{len(OPENINGS)}"


def sizes_line(props) -> str:
    """Which species are small, medium and large: "S: A C  M: B  L: D W"."""
    groups = [
        (name[0], [s for s in props.ladder if props.size.get(s) == i]) for i, name in enumerate(SIZE_NAMES)
    ]
    return "  ".join(f"{letter}: {' '.join(some) or '-'}" for letter, some in groups)


def trait_note(props, species: str) -> str:
    """What makes this product awkward for a column, and by how much; '' for an ordinary one."""
    if props is None or not props.trait(species):
        return ""
    if species in props.boils_with:
        return f"{species} {props.trait(species)}: {BOILS_TOGETHER_LIMIT:.0%} MAX BY COLUMN"
    return f"{species} {props.trait(species)}: -{HEAT_LOSS:.0%} PER COLUMN"


def crystalliser_lines(eq: Crystalliser) -> list[str]:
    return [
        "FREEZES THE MAIN SPECIES",
        f"FEED IT OVER {eq.freeze_from:.0%} PURE",
        f"CRYSTALS: {eq.crystal_purity:.1%} PURE",
        "LIQUID: SEND IT ROUND AGAIN",
    ]


def composition_lines(stream: Stream) -> list[str]:
    total = stream.total()
    lines = []
    for species in theme.SPECIES:
        gal = stream.get(species, 0.0)
        if gal > 0.5:
            lines.append(f" {species} {gal:8,.0f} GAL {gal / total:4.0%}")
    return lines or [" (empty)"]


def details(eq: Equipment) -> list[str]:
    """Tooltip / faceplate lines. Store-bought units lead with their archetype and rarity."""
    lines = _details(eq)
    if special(eq) and lines:
        arch = archetype_of(eq)
        lines[0] = f"{eq.name}  {arch.title.upper()} [{eq.rarity.upper()}]"
        lines.append(arch.blurb)
    if eq.upgrades and lines:
        lines.append("UPGRADED: " + ", ".join(eq.upgrades))
    return lines


def _details(eq: Equipment) -> list[str]:  # noqa: C901 - complexity debt, see CONTRIBUTING.md
    if isinstance(eq, Pump):
        state = "RUNNING" if eq.running else "STOPPED"
        return [
            f"{eq.name}  PUMP",
            f"RANGE {eq.min_gpm:.0f}-{eq.max_gpm:.0f} GPM",
            f"SP {eq.setpoint_gpm:.0f} GPM  {state}",
            "Pulls from a FEED or TANK.",
        ]
    if isinstance(eq, Tank):
        lic = f"LIC AUTO: HOLDS {eq.level_sp:.0%}" if eq.level_control else "LIC OFF: PUMP AT ITS SETPOINT"
        return [f"{eq.name}  TANK", f"CAP {eq.capacity_gal:,.0f} GAL", lic, *composition_lines(eq.content)]
    if isinstance(eq, Reactor):
        lines = [
            f"{eq.name}  REACTOR",
            f"{eq.reaction.label}",
            f"CONVERSION {eq.conversion:.0%}",
            f"RATED {eq.rated_gpm:.0f} GPM",
        ]
        if eq.volume_gal:
            lines.append(f"HOLDS {eq.content.total():,.0f}/{eq.volume_gal:,.0f} GAL")
            if eq.content.total() > 0.5:
                lines += composition_lines(eq.content)
        if eq.load_gpm > eq.rated_gpm + 0.5:
            lines.append(f"OVERLOADED: {eq.effective_conversion(eq.load_gpm):.0%} NOW")
        if eq.side:
            lines.append(f"SIDE {eq.side.label} {eq.side_conversion:.0%}")
        lines.append("Over rating: less conversion")
        return lines
    if isinstance(eq, Separator):
        order = eq.props.ladder if eq.props is not None else list(eq.top)
        items = [f"{s}{eq.top[s]:4.0%}" for s in order if s in eq.top]
        if isinstance(eq, Crystalliser):
            lines = [f"{eq.name}  CRYSTALLISER", *crystalliser_lines(eq)]
            items = []
        elif isinstance(eq, Membrane):
            lines = [f"{eq.name}  MEMBRANE  OPEN {opening_text(eq)}", "BY SIZE: SMALL PASSES, LARGE HELD"]
            lines += [sizes_line(eq.props)] if eq.props is not None and eq.props.size else []
            lines.append("SHARE THAT PASSES:")
        elif isinstance(eq, Decanter):
            lines = [f"{eq.name}  DECANTER", "BY PHASE: ORGANIC UP, AQUEOUS DOWN", "SHARE SENT TO TOP (ORG):"]
        elif eq.distills:
            light, heavy = eq.keys
            lines = [
                f"{eq.name}  COLUMN  {eq.stages:.0f} STAGES",
                f"CUT {light}|{heavy}  REFLUX {eq.reflux:g}",
                "SHARE SENT TO TOP:",
            ]
        else:
            lines = [f"{eq.name}  COLUMN", "SHARE SENT TO TOP:"]
        lines += [" " + "  ".join(items[i : i + 3]) for i in range(0, len(items), 3)]
        lines.append(f"CAPACITY {eq.capacity_gpm:.0f} GPM")
        if eq.load_gpm > eq.capacity_gpm + 0.5:
            lines.append("FLOODING: splits smearing" if eq.distills else "OVERLOADED: splits smearing")
        lines.append("Over capacity: sloppier split")
        if eq.distills:
            lines += [note for s in eq.props.ladder if (note := trait_note(eq.props, s))]
        return lines
    if isinstance(eq, Splitter):
        return [
            f"{eq.name}  SPLITTER",
            f"TOP {eq.ratio:.0%} / BTM {1 - eq.ratio:.0%}",
            f"TUNES IN {eq.step:.0%} STEPS",
        ]
    if isinstance(eq, Mixer):
        return [f"{eq.name}  MIXER", f"Joins {eq.n_in} streams."]
    if isinstance(eq, Feed):
        lines = [f"{eq.name}  REMAINING", *composition_lines(eq.stock)]
        if eq.price:
            lines[1:1] = [
                f"BOUGHT AT ${eq.price:.2f}/GAL",
                f"DRAWN {eq.drawn_gal:,.0f} GAL = ${eq.price * eq.drawn_gal:,.0f}",
            ]
        elif eq.stocked_gal <= 0:
            lines.insert(1, "NOT SUPPLIED THIS CONTRACT")
        return lines
    if isinstance(eq, Outlet):
        lines = [f"{eq.name}  RECEIVED", *composition_lines(eq.received)]
        if eq.spec:
            species, purity = eq.spec
            lines.insert(1, f"WANTS {species} AT {purity:.0%}+ PURITY")
            lines.append(f" OFF-SPEC {eq.rejected_gal:,.0f} GAL")
        elif eq.name.startswith("PRODUCT"):
            lines.insert(1, "NOT USED THIS CONTRACT")
        return lines
    return [eq.name]


# -- cards -------------------------------------------------------------------
# Equipment is drawn as trading cards (the run is a deck you build): a rounded frame in the
# card's rarity color, an "art" window showing the unit on a little HMI screen, its name, a type
# line and its numbers.

KIND_TITLES = {
    "pump": "PUMP",
    "tank": "TANK",
    "reactor": "REACTOR",
    "column": "COLUMN",
    "decanter": "DECANTER",
    "crystalliser": "CRYSTALLISER",
    "membrane": "MEMBRANE",
    "splitter": "SPLITTER",
    "mixer": "MIXER",
}


def rarity_color(eq) -> tuple:
    return theme.RARITY.get(getattr(eq, "rarity", "common"), theme.CARD_EDGE)


def draw_card_frame(surface, rect, color, hot=False, radius=10):
    """The card body: rounded dark face, a border in `color` (bright when `hot`), an inner hairline."""
    pygame.draw.rect(surface, theme.CARD, rect, border_radius=radius)
    pygame.draw.rect(surface, color if hot else mix(theme.CARD, color, 0.65), rect, 2, border_radius=radius)
    inner = rect.inflate(-8, -8)
    pygame.draw.rect(surface, mix(theme.CARD, color, 0.22), inner, 1, border_radius=max(2, radius - 4))


def draw_card_art(surface, rect, eq, color, icon_inset=0.22):
    """The art window: a small dark screen with a faint grid and the unit's icon on it."""
    pygame.draw.rect(surface, theme.BACKGROUND, rect, border_radius=4)
    line = mix(theme.BACKGROUND, color, 0.10)
    step = 10
    for x in range(rect.x + step, rect.right, step):
        pygame.draw.line(surface, line, (x, rect.y + 2), (x, rect.bottom - 3))
    for y in range(rect.y + step, rect.bottom, step):
        pygame.draw.line(surface, line, (rect.x + 2, y), (rect.right - 3, y))
    glow = mix(theme.BACKGROUND, color, 0.18)
    pygame.draw.circle(surface, glow, rect.center, int(min(rect.width, rect.height) * 0.42))
    if eq is not None:
        inset = int(min(rect.width, rect.height) * icon_inset)
        draw_icon(surface, eq, rect.inflate(-inset, -inset))
    pygame.draw.rect(surface, mix(theme.CARD, color, 0.5), rect, 1, border_radius=4)


def card_stat(eq: Equipment) -> str:
    """The unit's key numbers, short enough for a small card."""
    if isinstance(eq, Pump):
        return f"{eq.min_gpm:.0f}-{eq.max_gpm:.0f}GPM"
    if isinstance(eq, Tank):
        cap = eq.capacity_gal
        return f"{cap / 1000:.0f}K GAL" if cap >= 10_000 else f"{cap:,.0f} GAL"
    if isinstance(eq, Reactor):
        side = "*" if eq.side else ""
        return f"{eq.conversion:.0%} CONV{side}"
    if isinstance(eq, Decanter):
        return f"{1 - eq.leak:.0%} SPLIT"
    if isinstance(eq, Crystalliser):
        return f"{eq.crystal_purity:.1%} PURE"
    if isinstance(eq, Membrane):
        return "BY SIZE"
    if isinstance(eq, Separator) and eq.distills:
        return f"{eq.stages:.0f} STAGES"
    if isinstance(eq, Separator):
        tops = "".join(s for s, f in eq.top.items() if f >= 0.5)
        return f"TOP {tops or '-'}"
    if isinstance(eq, Splitter):
        return f"{eq.step:.0%} STEPS"
    if isinstance(eq, Mixer):
        return f"{eq.n_in} INTO 1"
    return ""


def fit_text(font, text: str, width: int) -> str:
    """`text`, cut with '..' so it fits `width` pixels."""
    if font.size(text)[0] <= width:
        return text
    while text and font.size(text + "..")[0] > width:
        text = text[:-1]
    return text + ".."


def draw_mini_card(surface, fonts, rect, eq, hot=False, selected=False, footer=None, footer_color=None):
    """A small card for an owned unit (inventory, sell list): tag, art, archetype, key stat.
    `footer` replaces the stat line (e.g. a sell price)."""
    small, font = fonts
    color = rarity_color(eq)
    draw_card_frame(surface, rect, theme.SELECT if selected else color, hot or selected, radius=7)
    pad = 4
    name = font.render(eq.name, True, theme.TAG_TEXT)
    surface.blit(name, (rect.x + pad + 2, rect.y + pad))
    if eq.upgrades:
        up = small.render(f"+{len(eq.upgrades)}", True, theme.UPGRADED)
        surface.blit(up, (rect.right - pad - 2 - up.get_width(), rect.y + pad + 1))
    line_h = small.get_linesize()
    art_top = rect.y + pad + name.get_height() + 2
    art_h = max(16, rect.bottom - pad - 2 * line_h - 3 - art_top)
    art = pygame.Rect(rect.x + pad, art_top, rect.width - 2 * pad, art_h)
    draw_card_art(surface, art, eq, color, icon_inset=0.18)
    inner = rect.width - 2 * pad - 2
    if isinstance(eq, Reactor):
        title = eq.reaction.label.replace(" ", "")  # the art says reactor; the reaction is what matters
    else:
        title = archetype_of(eq).title if special(eq) else KIND_TITLES.get(kind_of(eq), "")
    y = art.bottom + 2
    surface.blit(small.render(fit_text(small, title.upper(), inner), True, color), (rect.x + pad + 1, y))
    text = footer if footer is not None else card_stat(eq)
    surface.blit(
        small.render(fit_text(small, text, inner), True, footer_color or theme.TEXT),
        (rect.x + pad + 1, y + line_h),
    )


def draw_tooltip(surface, font, pos, lines):
    imgs = [font.render(line, True, theme.TEXT if i else theme.TAG_TEXT) for i, line in enumerate(lines)]
    w = max(img.get_width() for img in imgs) + 16
    h = sum(img.get_height() for img in imgs) + 12
    x = min(pos[0] + 16, surface.get_width() - w - 4)
    y = min(pos[1] + 16, surface.get_height() - h - 4)
    rect = pygame.Rect(x, y, w, h)
    pygame.draw.rect(surface, theme.VALUE_BOX, rect)
    pygame.draw.rect(surface, theme.TAG_TEXT, rect, 1)
    y += 6
    for img in imgs:
        surface.blit(img, (x + 8, y))
        y += img.get_height()


def draw_frame(surface, font, rect, title):
    """A boxed HMI panel with a title strip."""
    pygame.draw.rect(surface, theme.PANEL, rect)
    pygame.draw.rect(surface, theme.PANEL_EDGE, rect, 1)
    strip = pygame.Rect(rect.x, rect.y, rect.width, 20)
    pygame.draw.rect(surface, theme.KEY, strip)
    draw_text(surface, font, (rect.x + 8, strip.centery), title, theme.TAG_TEXT, "midleft")

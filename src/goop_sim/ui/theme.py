"""Colors and sizes for a dark DCS/HMI control-room screen."""

BACKGROUND = (6, 10, 14)
GRID_DOT = (26, 36, 44)
PANEL = (14, 20, 26)
PANEL_EDGE = (50, 70, 80)
CARD = (22, 30, 38)
CARD_EDGE = (60, 80, 92)

TEXT = (225, 230, 235)
TAG_TEXT = (90, 220, 240)  # cyan equipment tags
MUTED = (120, 135, 145)
VALUE_TEXT = (90, 255, 120)  # green numbers in black boxes
VALUE_BOX = (0, 0, 0)
VALUE_EDGE = (110, 120, 130)

VESSEL_LIGHT = (205, 210, 215)
VESSEL_DARK = (70, 76, 84)
OUTLINE = (20, 24, 28)
GLASS = (10, 16, 22)
ICE = (90, 190, 230)  # crystals, and a membrane's sieve

PIPE_WALL = (70, 82, 92)
PIPE_EMPTY = (22, 28, 34)
PIPE_HOVER = (245, 220, 40)

RUN = (40, 200, 80)
STOP = (220, 45, 40)
ALARM = (235, 45, 40)
WARN = (245, 220, 40)
OK = (60, 220, 90)
SELECT = (245, 220, 40)

FEED_TAG = (25, 70, 200)
PRODUCT_TAG = (25, 70, 200)
WASTE_TAG = (110, 80, 55)

KEY = (34, 40, 46)  # softkey buttons, like the bottom bar of a DCS screen
KEY_EDGE = (150, 160, 170)
KEY_ACTIVE = (25, 95, 60)
KEY_DANGER = (130, 30, 25)
KEY_DISABLED = (28, 30, 34)

# Store rarity tiers (card headers, title text, inventory stripes)
RARITY = {"common": (165, 175, 185), "uncommon": (70, 205, 110), "rare": (175, 120, 255)}
SALE = (245, 160, 40)
UPGRADED = (255, 205, 60)  # badge on units that have store upgrades

PORT_RING = (90, 220, 240)
PORT_FILL = (10, 16, 22)
PORT_HOT = (245, 220, 40)
OVERLAY_SHADE = (0, 0, 0, 150)

# One color per species. Streams are drawn as the volume-weighted blend of these, so a stream
# turns toward a species' color as it gets purer. Species letters change every run, so colors are
# handed out by role: feed species first (blue, green), then chain products, waste always brown.
PALETTE = [
    (50, 130, 255),  # blue
    (60, 230, 90),  # green
    (255, 160, 30),  # orange
    (225, 70, 255),  # magenta
    (40, 225, 225),  # cyan
    (245, 225, 60),  # yellow
    (240, 240, 245),  # white (runs have up to seven species besides the waste)
]
WASTE_COLOR = (140, 110, 80)  # brown
SPECIES: dict[str, tuple[int, int, int]] = {}  # current run's species -> color, in display order


def set_species(order, waste) -> None:
    """Point the shared species color table at this run's chemistry (mutated in place)."""
    SPECIES.clear()
    for i, species in enumerate(order):
        SPECIES[species] = PALETTE[i % len(PALETTE)]
    SPECIES[waste] = WASTE_COLOR


set_species("ABCD", "W")

TOOLBAR_HEIGHT = 40
BOTTOM_BAR = 48
PANEL_WIDTH = 240
CARD_HEIGHT = 96  # inventory cards (a grid of small trading cards)
CARD_GAP = 4
FACEPLATE_HEIGHT = 196

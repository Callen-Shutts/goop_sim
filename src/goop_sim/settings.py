FPS = 60
MAX_FRAME_S = 0.1  # longest time one frame may simulate: a hitch slows the plant instead of skipping ahead
TITLE = "Goop Sim"
# Start fullscreen at the display's own resolution. F11 toggles a resizable window.
FULLSCREEN = True
WINDOWED_SIZE = (1600, 900)  # first windowed size (shrunk to fit the display)
# The screens lay out at whatever size the window is, but never smaller than this (the store's
# three cards need 1280 px across). A smaller window draws at this size and is scaled down.
MIN_SIZE = (1280, 720)
# UI scale: drawing pixels per layout pixel. None = automatic (1.25 on 1080p, 1.75 on 1440p,
# 2.5 on 4K: see game.auto_scale). Ctrl+Plus / Ctrl+Minus change it in game,
# Ctrl+0 goes back to automatic.
UI_SCALE = None
UI_SCALE_STEP = 0.25
UI_SCALE_RANGE = (0.5, 3.0)
# Autosave every this many real seconds while a run is on screen (also at every contract start,
# store visit, purchase, and when quitting).
AUTOSAVE_SECONDS = 60

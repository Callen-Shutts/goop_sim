"""The soundtrack's six pieces. Original music for Goop Sim: strings, choir and mallet patterns over
a rhythm section made of plant machinery. The main theme (THEME) is stated in "Control Room" and
comes back in the others."""

import re

import numpy as np
from synth import (
    SR,
    Track,
    bass,
    bubble,
    chuff,
    clang,
    db,
    filt,
    line,
    marimba,
    midi,
    motor,
    peak,
    piano,
    ping,
    pluck,
    press,
    pump,
    rhodes,
    rng,
    section,
    signal,
    solo,
    steam,
    tick,
    vibes,
)

NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

# -- stem tone -----------------------------------------------------------------------------


def strings_tone(x):
    x = filt(x, "highpass", 110)
    for f, g, q in ((300, 2, 1.0), (1000, -2, 0.8), (2400, 2, 1.0)):
        x = peak(x, f, g, q)
    return filt(x, "lowpass", 7500, 1)


def choir_tone(x):
    """An open 'ah': the voices' vowel formants."""
    out = np.zeros_like(x)
    for f, width, g in ((640, 110, 0), (1080, 130, -4), (2500, 220, -13), (3000, 260, -15)):
        sos = signal.butter(1, (f - width / 2, f + width / 2), "bandpass", fs=SR, output="sos")
        out += signal.sosfilt(sos, x, axis=0) * db(g)
    return filt(out + 0.12 * filt(x, "lowpass", 500), "highpass", 130) * 2.4


def low_mono(x):
    return np.repeat(x.mean(1, keepdims=True), 2, 1)


def band(t: Track, **gains) -> None:
    """Set up the usual stems; `gains` (dB) override the defaults."""
    for name, gain, reverb, echo, shape in (
        ("strings", -7, -7, None, strings_tone),
        ("choir", -5, -4, None, choir_tone),
        ("solo", -3, -8, -20, None),
        ("piano", -2, -9, -22, None),
        ("mallets", -4, -11, -16, None),
        ("vibes", -4, -8, -14, None),
        ("plucks", -3, -11, -18, None),
        ("rhodes", -4, -13, -20, None),
        ("bass", -3, -30, None, low_mono),
        ("drums", 1, -18, None, None),
        ("metal", 5, -8, -16, None),
        ("ticks", 7, -16, -18, None),
        ("steam", 4, -9, None, None),
        ("hum", -1, -16, None, None),
        ("goop", 6, -10, -12, None),
        ("pings", 3, -8, -8, None),
    ):
        t.stem(name, gains.get(name, gain), reverb, echo, shape)


def chords(t: Track, name: str, start: float, bars, beats: float, vel, **kw) -> None:
    """Hold each chord for its bar (slightly overlapping). `vel` is a number or (first, last)."""
    a, b = vel if isinstance(vel, tuple) else (vel, vel)
    for i, notes in enumerate(bars):
        v = a + (b - a) * i / max(1, len(bars) - 1)
        for note in notes.split():
            t.add(name, start + i * beats, section(note, beats * t.spb * 1.04, v, **kw), 0.02)


def ostinato(
    t: Track, name: str, start: float, bars, beats: float, pattern, step: float, play, vel=0.5, accents=()
) -> None:
    """Walk `pattern` (indices into each bar's chord) in `step` beats."""
    for i, bar in enumerate(bars):
        notes = bar.split()
        for k in range(round(beats / step)):
            idx = pattern[k % len(pattern)]
            if idx is None:
                continue
            v = vel * (1.25 if k in accents else 1.0) * rng.uniform(0.88, 1.08)
            t.add(name, start + i * beats + k * step, play(notes[idx % len(notes)], v))


def shift(text: str, semitones: int) -> str:
    """Every note name in a chord or a line, moved by some semitones."""

    def move(match):
        n = midi(match[0]) + semitones
        return f"{NAMES[n % 12]}{n // 12 - 1}"

    return re.sub(r"[A-G][#b]?\d", move, text)


def up(text: str, semitones: int = 12) -> list:
    """A line transposed (note names -> midi-named octave shifts of 12 only)."""
    if semitones % 12:
        raise ValueError("up() only moves whole octaves")
    return [(b, d, n[:-1] + str(int(n[-1]) + semitones // 12)) for b, d, n in line(text)]


def sing(t: Track, name: str, start: float, notes, vel: float = 0.5, **kw) -> None:
    """A melody for a whole section."""
    for b, d, n in notes:
        t.add(name, start + b, section(n, d * t.spb * 1.05, vel, attack=0.12, release=0.35, **kw), 0.01)


def bubbles(t: Track, start: float, end: float, per_beat: float, vel: float = 0.4) -> None:
    for _ in range(rng.poisson((end - start) * per_beat)):
        t.add(
            "goop",
            rng.uniform(start, end),
            bubble(vel * rng.uniform(0.4, 1.1), rng.uniform(0.7, 1.9), rng.uniform(-0.8, 0.8)),
        )


# -- the theme: eight bars of four, in D ---------------------------------------------------

THEME = (
    "F#4:1 A4:1 D5:2  E5:1.5 C#5:.5 A4:2  B4:1 D5:1 F#5:2  E5:1 D5:1 B4:2 "
    "A4:1 D5:1 F#5:1.5 G5:.5  A5:2 G5:1 D5:1  G5:1 F#5:.5 E5:.5 D5:1 B4:1  E5:3 C#5:1"
)
THEME_PADS = [
    "D3 A3 E4 F#4",
    "C#3 A3 E4 A4",
    "B2 F#3 D4 A4",
    "G2 D3 B3 F#4",
    "F#2 D3 A3 F#4",
    "G2 D3 A3 B3",
    "E3 B3 D4 G4",
    "A2 E3 B3 E4",
]
THEME_ARPS = [
    "D3 A3 D4 E4 F#4",
    "C#3 A3 C#4 E4 A4",
    "B2 F#3 B3 D4 A4",
    "G2 D3 B3 D4 F#4",
    "F#2 D3 A3 D4 F#4",
    "G2 D3 A3 B3 D4",
    "E2 B2 G3 B3 D4",
    "A2 E3 A3 B3 E4",
]
THEME_BASS = ["D2", "C#2", "B1", "G1", "F#1", "G1", "E1", "A1"]


def cold_start() -> Track:
    """Title screen. Everything comes on at once: a stamping press, driving strings, a horn call, then
    the theme at full tilt, and once more a step higher."""
    t = Track(116, 50 * 4, echo_beats=0.75, hall=3.0)
    band(t, strings=-6, choir=-3, solo=0, drums=2, metal=4, hum=-4)
    drive = [
        "B2 F#3 B3 D4",
        "G2 D3 B3 D4",
        "D3 A3 D4 F#4",
        "A2 E3 A3 C#4",
        "B2 F#3 B3 D4",
        "G2 D3 B3 D4",
        "E3 B3 E4 G4",
        "A2 E3 A3 C#4",
    ]
    drive_bass = ["B1", "G1", "D2", "A1", "B1", "G1", "E2", "A1"]
    call = (
        "B3:1 F#4:1.5 E4:.5 D4:1  D4:1 B4:1.5 A4:.5 G4:1  F#4:1 D5:1.5 C#5:.5 A4:1  C#5:1 E5:3 "
        "D5:1 F#5:1.5 E5:.5 D5:1  B4:1 D5:1.5 C#5:.5 B4:1  G4:1 B4:1.5 A4:.5 G4:1  A4:2 C#5:2"
    )
    theme, higher = THEME, 2

    def engine(start, bars, vel=0.5):
        """Short bows, sixteen to the bar, leaning on 1, the and of 2, and 4."""
        for i, notes in enumerate(bars):
            low, fifth, octave, top = notes.split()
            for k in range(16):
                accent = k in (0, 6, 12)
                note = (low, low, fifth, low)[k % 4] if not accent else octave
                v = vel * (1.35 if accent else 0.8 + 0.15 * (k % 2 == 0))
                b = start + 4 * i + k / 4
                t.add(
                    "strings",
                    b,
                    section(note, 0.09, v, voices=4, attack=0.012, release=0.09, spread=0.5),
                    0.004,
                )
                if accent:
                    t.add(
                        "strings", b, section(top, 0.12, v * 0.9, voices=4, attack=0.012, release=0.12), 0.004
                    )

    def machines(start, bars, harmony, level=1.0):
        for bar in range(bars):
            b = start + 4 * bar
            for beat, v in ((0, 1.0), (1.5, 0.7), (2, 0.5), (3, 0.6)):
                t.add("drums", b + beat, pump(v * level), 0.002)
            for beat in (1, 3):
                t.add("drums", b + beat, chuff(0.95 * level, 0.2), 0.002)
            for k in range(16):
                t.add(
                    "ticks",
                    b + k / 4,
                    tick((0.6, 0.2, 0.4, 0.25)[k % 4] * level, 0.5 * (-1) ** k, (1, 1.2, 0.9, 1.3)[k % 4]),
                    0.002,
                )
            notes = harmony[bar % len(harmony)].split()
            for beat, idx, where in ((1.5, 2, 0.6), (3.5, 3, -0.6)):
                t.add("metal", b + beat, clang(notes[idx], 0.5 * level, where, 0.8))
            if bar % 4 == 3:  # fill: pipes and pistons into the next line
                t.add("steam", b + 2.5, steam(0.8, 0.8 * level, where=0.4))
                for k, v in enumerate((0.5, 0.6, 0.8, 0.95)):
                    t.add("drums", b + 3 + k / 4, pump(v * level), 0.002)

    def low_end(start, roots):
        for i, n in enumerate(roots):
            for beat, length in ((0, 1.3), (1.5, 0.45), (2, 0.9), (3, 0.9)):
                t.add("bass", start + 4 * i + beat, bass(n, length * t.spb, 0.7), 0.002)

    def shout(start, bars, vel=0.8, beats=(0, 1.5, 3)):
        """The choir as a rhythm section."""
        for i, notes in enumerate(bars):
            for beat in beats:
                for note in notes.split()[1:]:
                    t.add(
                        "choir",
                        start + 4 * i + beat,
                        section(
                            shift(note, 12 if midi(note) < 57 else 0),
                            0.3,
                            vel,
                            voices=7,
                            attack=0.03,
                            release=0.25,
                        ),
                        0.006,
                    )

    def hit(b, notes, vel=1.0, ring=2.6):
        t.add("drums", b, press(vel), 0)
        t.add("steam", b, steam(1.8, 0.8 * vel))
        low = notes.split()[0]
        t.add("piano", b, piano(shift(low, -12), 0.9 * vel, 6), 0)
        t.add("metal", b, clang(shift(low, 24), 0.8 * vel, 0.0, 2.2), 0)
        for note in notes.split():
            t.add("strings", b, section(note, ring, 0.8 * vel, attack=0.02, release=1.2), 0)
            t.add(
                "choir",
                b,
                section(
                    shift(note, 12 if midi(note) < 57 else 0),
                    ring,
                    0.8 * vel,
                    voices=7,
                    attack=0.03,
                    release=1.4,
                ),
                0,
            )

    def tutti(start, up_by, vel):
        """The theme with everyone on it."""
        pads, tune = [shift(p, up_by) for p in THEME_PADS], shift(theme, up_by)
        engine(start, [shift(" ".join(a.split()[:3] + a.split()[-1:]), up_by) for a in THEME_ARPS], 0.42)
        machines(start, 8, [shift(a, up_by) for a in THEME_ARPS])
        low_end(start, [shift(n, up_by) for n in THEME_BASS])
        chords(t, "strings", start, pads, 4, 0.45, attack=0.1)
        chords(
            t, "choir", start, [p.split(" ", 1)[1] for p in pads], 4, (vel, vel + 0.15), attack=0.12, voices=7
        )
        sing(t, "strings", start, line(tune), vel, voices=8)
        sing(t, "strings", start, line(shift(tune, 12)), vel * 0.75, voices=6)
        t.add("solo", start, solo(line(shift(tune, -12)), t.spb, 1.0, "horn"), 0)

    # switch on
    hit(0, drive[0])
    t.add("hum", 0, motor("B1", 34 * t.spb, 0.6))
    engine(0, drive)
    machines(0, 8, drive, 0.9)
    low_end(0, drive_bass)
    t.add("solo", 0, solo(line(call), t.spb, 1.0, "horn"), 0)
    sing(t, "strings", 16, [(b - 16, d, n) for b, d, n in line(call) if b >= 16], 0.55, voices=8)
    shout(16, drive[4:], 0.6)
    t.add("steam", 28, steam(2.0, 1.0, attack=1.8))
    # the theme
    hit(32, "D3 A3 D4 F#4", 0.8, 1.0)
    engine(32, [" ".join(a.split()[:3] + a.split()[-1:]) for a in THEME_ARPS], 0.42)
    machines(32, 8, THEME_ARPS, 0.85)
    low_end(32, THEME_BASS)
    chords(t, "strings", 32, THEME_PADS, 4, (0.35, 0.5), attack=0.2)
    sing(t, "strings", 32, line(theme), 0.6, voices=8)
    t.add("solo", 32, solo(line(shift(theme, -12)), t.spb, 1.0), 0)
    # choir against machines
    hit(64, drive[0], 0.9, 1.0)
    engine(64, drive, 0.5)
    machines(64, 8, drive)
    low_end(64, drive_bass)
    shout(64, drive, 0.85)
    t.add("solo", 64, solo(line(call), t.spb, 1.0, "horn"), 0)
    ostinato(
        t,
        "mallets",
        64,
        drive,
        4,
        (2, 3, 1, 3),
        0.25,
        lambda n, v: marimba(shift(n, 12), v, 0.4),
        0.4,
        (0, 6, 12),
    )
    # everyone
    hit(96, "D3 A3 D4 F#4", 0.9, 1.0)
    tutti(96, 0, 0.6)
    # the line stops; only the plant is left, winding itself back up
    hit(128, "B2 F#3 B3 D4", 0.7, 1.4)
    t.add("hum", 128, motor("B1", 16 * t.spb, 0.9, spin_up=4))
    for k in range(64):
        rise = k / 64
        t.add("ticks", 128 + k / 4, tick(0.35 + 0.4 * rise, 0.5 * (-1) ** k, 1 + 0.4 * rise), 0.002)
    for k, n in enumerate(
        ["B3", "F#4", "D4", "A4", "B3", "G4", "D4", "B4", "E4", "B4", "G4", "D5", "F#4", "B4", "D#5", "F#5"]
    ):  # pipes play the tune's bones
        t.add("metal", 128 + k, clang(n, 0.5 + 0.02 * k, 0.6 * (-1) ** k, 0.9))
    bubbles(t, 128, 142, 1.2, 0.6)
    for b in (
        *range(128, 136, 2),
        *range(136, 140),
        *(140 + k / 2 for k in range(4)),
        *(142 + k / 4 for k in range(8)),
    ):
        t.add("drums", b, pump(0.5 + 0.5 * (b - 128) / 16), 0.002)
    chords(t, "choir", 136, ["E4 G4 B4", "F#4 B4 D#5"], 4, (0.5, 0.8), attack=0.8, voices=7)
    chords(t, "strings", 136, ["E3 B3 E4 G4", "B2 F#3 B3 D#4"], 4, (0.4, 0.7), attack=0.8)
    t.add("steam", 138, steam(3.1, 1.0, attack=3.0))
    # and again, a step up
    hit(144, shift("D3 A3 D4 F#4", higher), 1.0, 1.2)
    tutti(144, higher, 0.7)
    # last call and the lights stay on
    last = ["C#3 G#3 C#4 E4", "A2 E3 C#4 E4", "B2 F#3 B3 D#4"]
    for i, notes in enumerate(last):
        hit(176 + 4 * i, notes, 0.8, 1.6)
    machines(176, 3, last, 0.9)
    engine(176, last, 0.5)
    t.add(
        "solo",
        176,
        solo(
            line("E4:1 G#4:1.5 F#4:.5 E4:1  C#4:1 E4:1.5 F#4:.5 A4:1  B4:2 D#5:2  E5:6"), t.spb, 1.0, "horn"
        ),
        0,
    )
    hit(188, "E2 B2 E3 B3 E4 G#4", 1.0, 3.4)
    t.add("hum", 188, motor("E2", 10 * t.spb, 0.5))
    for b, n in ((192, "B5"), (194, "E5"), (197, "B5")):
        t.add("pings", b, ping(n, 0.5, rng.uniform(-0.6, 0.6)))
    return t


def control_room() -> Track:
    """Title screen, after "Cold Start". Night shift: a hall full of humming machines, and the theme on a felt piano."""
    t = Track(74, 46 * 4, echo_beats=1.5, hall=4.2)
    band(t, steam=3)
    arp = (0, 2, 3, 4, 3, 2, 4, 3)

    def keys(n, v):
        return piano(n, v, 3.5)

    t.add("hum", 0, motor("D2", 60 * t.spb, 0.6, spin_up=6))
    t.add("hum", 2, motor("A2", 44 * t.spb, 0.22))
    for b in (1, 6, 10.5, 14):
        t.add("pings", b, ping("A5" if b != 10.5 else "E5", 0.5, rng.uniform(-0.6, 0.6)))
    t.add("steam", 12, steam(2.6, 0.5, attack=1.8))
    # A: piano alone with the room
    ostinato(t, "piano", 16, THEME_ARPS, 4, arp, 0.5, keys, 0.32)
    for b, d, n in line(THEME, 16):
        t.add("piano", b, piano(n, 0.66, d * t.spb + 2.5))
    for bar in range(4, 12):
        t.add("drums", bar * 4, pump(0.32))
        t.add("ticks", bar * 4 + 2, tick(0.35, 0.4))
    chords(t, "strings", 32, THEME_PADS[4:], 4, (0.18, 0.34), attack=1.2)
    # B: the cello takes it, strings under
    chords(t, "strings", 48, THEME_PADS, 4, (0.36, 0.5), attack=0.7)
    ostinato(t, "piano", 48, THEME_ARPS, 4, arp, 0.5, keys, 0.36)
    t.add("solo", 48, solo([(b, d, n[:-1] + str(int(n[-1]) - 1)) for b, d, n in line(THEME)], t.spb, 0.9))
    for bar in range(8):  # the machines find the beat
        b, grow = 48 + 4 * bar, 0.5 + 0.06 * bar
        t.add("drums", b, pump(0.8 * grow))
        t.add("drums", b + 2.5, pump(0.5 * grow))
        t.add("drums", b + 3, chuff(0.7 * grow, 0.3))
        t.add("metal", b + 1.5, clang(THEME_ARPS[bar].split()[2], 0.45 * grow, 0.6 * (-1) ** bar))
        for k in range(4):
            t.add("ticks", b + k + 0.5, tick(0.5 * grow, 0.5 * (-1) ** k))
        if bar % 2:
            t.add("steam", b + 3, steam(1.1, 0.6 * grow, where=-0.5))
    # C: the hall wakes up: choir, horns of pipe, pumps
    chords(t, "strings", 80, THEME_PADS, 4, (0.55, 0.72), attack=0.4)
    chords(
        t, "choir", 80, [" ".join(p.split()[1:]) for p in THEME_PADS], 4, (0.5, 0.75), attack=0.6, voices=7
    )
    sing(t, "strings", 80, line(THEME), 0.62, voices=8)
    sing(t, "strings", 80, up(THEME), 0.34, voices=5)
    t.add(
        "solo",
        80,
        solo([(b, d, n[:-1] + str(int(n[-1]) - 1)) for b, d, n in line(THEME)], t.spb, 0.6, "horn"),
    )
    ostinato(t, "piano", 80, THEME_ARPS, 4, arp, 0.5, keys, 0.42)
    for bar in range(8):
        b = 80 + 4 * bar
        t.add("bass", b, bass(THEME_BASS[bar], 3.8 * t.spb, 0.6))
        t.add("drums", b, press(0.75) if bar % 4 == 0 else pump(0.75))
        t.add("drums", b + 2.5, pump(0.5))
        t.add("metal", b + 2, clang(THEME_ARPS[bar].split()[2], 0.5, 0.5 * (-1) ** bar))
        for k in range(8):
            t.add("ticks", b + k / 2, tick(0.5 if k % 4 == 2 else 0.28, 0.5 * (-1) ** k, 1 + 0.12 * (k % 3)))
    t.add("steam", 76, steam(2.8, 0.8, attack=2.6))
    t.add("steam", 112, steam(2.4, 0.6))
    # D: and settles again
    chords(
        t,
        "strings",
        112,
        [*THEME_PADS[:4], "G2 D3 B3 D4", "A2 E3 A3 D4", "D3 A3 D4 F#4", "D2 A2 F#3 D4"],
        4,
        (0.5, 0.22),
        attack=0.8,
    )
    ostinato(t, "piano", 112, [*THEME_ARPS[:4], "G2 D3 B3 D4 G4", "A2 E3 A3 D4 E4"], 4, arp, 0.5, keys, 0.3)
    for b, _d, n in line(
        "F#4:1 A4:1 D5:2 E5:1.5 C#5:.5 A4:2 B4:1 D5:1 F#5:2 E5:1 D5:1 B4:2 B4:2 D5:2 E5:4 D5:4", 112
    ):
        t.add("vibes", b, vibes(n, 0.6, 5.0))
    t.add("hum", 108, motor("D2", 48 * t.spb, 0.45))
    bubbles(t, 112, 156, 0.35, 0.35)
    for b in (138, 144, 149, 154, 162):
        t.add("pings", b, ping(rng.choice(["A5", "E5", "D5"]), 0.4, rng.uniform(-0.6, 0.6)))
    for b, n in ((144, "D2"), (144, "A3"), (146, "F#4"), (148, "D5"), (152, "D1"), (152, "D3"), (156, "A4")):
        t.add("piano", b, piano(n, 0.4, 7))
    t.n = min(t.n, int((160 * t.spb + 8) * SR))
    t.stems = {k: v[: t.n] for k, v in t.stems.items()}
    return t


def steady_state() -> Track:
    """Plant music. The line is running: interlocking mallets on a machine groove, a long cello tune."""
    t = Track(104, 80 * 4, echo_beats=0.75, hall=2.6)
    band(t, mallets=-1, hum=-3)
    loop_a = ["B2 F#3 B3 C#4 D4 F#4", "G2 D3 B3 D4 F#4 A4", "D3 A3 D4 E4 F#4 A4", "A2 E3 A3 C#4 E4 A4"]
    loop_b = ["E3 B3 D4 E4 F#4 G4", "B2 F#3 B3 D4 F#4 A4", "G2 D3 A3 B3 D4 G4", "F#2 C#3 F#3 B3 C#4 E4"]
    cycle = loop_a + loop_b
    pads = [
        "B2 F#3 D4 A4",
        "G2 D3 B3 F#4",
        "D3 A3 E4 F#4",
        "A2 E3 C#4 A4",
        "E3 B3 G4 D4",
        "B2 F#3 D4 A4",
        "G2 D3 B3 A4",
        "F#2 C#3 B3 F#4",
    ]
    roots = ["B1", "G1", "D2", "A1", "E2", "B1", "G1", "F#1"]
    tune = (
        "F#4:3 E4:.5 D4:.5  D4:2 E4:1 F#4:1  A4:3 F#4:1  E4:4 "
        "G4:3 F#4:.5 E4:.5  F#4:2 D4:1 F#4:1  B4:2 A4:1 G4:1  F#4:2 E4:2"
    )
    one = (2, 4, 3, 5, 2, 4, 3, 5)
    two = (5, None, 4, 5, None, 3, 4, None)

    def groove(start, bars, level=1.0, hats=True, metal=True):
        for bar in range(bars):
            b = start + 4 * bar
            for beat, v in ((0, 0.9), (1.5, 0.45), (2.5, 0.7)):
                t.add("drums", b + beat, pump(v * level), 0.003)
            for beat in (1, 3):
                t.add("drums", b + beat, chuff(0.75 * level, 0.25), 0.003)
            if hats:
                for k in range(16):
                    v = (0.5, 0.16, 0.32, 0.2)[k % 4] * rng.uniform(0.8, 1.1) * level
                    t.add(
                        "ticks",
                        b + k / 4,
                        tick(v, 0.45 if k % 2 else -0.3, (1, 1.18, 0.9, 1.3)[k % 4]),
                        0.002,
                    )
            if metal:
                note = cycle[bar % 8].split()[2]
                t.add("metal", b + 3.5, clang(note, 0.4 * level, 0.5))
                if bar % 2:
                    t.add("metal", b + 1.75, clang(cycle[bar % 8].split()[4], 0.28 * level, -0.5, 0.7))
            if bar % 4 == 3:
                t.add("steam", b + 3, steam(0.7, 0.6 * level, where=0.4))

    def mallet(where):
        return lambda n, v: marimba(n, v, where)

    t.add("hum", 0, motor("B1", 70 * t.spb, 0.6, spin_up=5))
    groove(0, 4, 0.6, hats=False, metal=False)
    groove(16, 4, 0.75, metal=False)
    ostinato(t, "mallets", 8, loop_a[2:] + cycle[4:] + cycle * 8, 4, one, 0.5, mallet(-0.35), 0.42, (0, 3, 6))
    ostinato(t, "mallets", 32, cycle * 3, 4, two, 0.25, mallet(0.4), 0.30, (0, 6, 12))
    ostinato(t, "mallets", 192, cycle * 3, 4, two, 0.25, mallet(0.4), 0.30, (0, 6, 12))
    groove(32, 24, 0.9)
    for start in (32, 64, 96, 160, 192, 224, 256):
        for i, n in enumerate(roots):
            b = start + 4 * i
            for beat, length in ((0, 1.4), (1.5, 0.9), (2.5, 1.3)):
                t.add("bass", b + beat, bass(n, length * t.spb, 0.6), 0.003)
    chords(t, "strings", 32, pads, 4, (0.2, 0.36), attack=1.0)
    # the tune
    chords(t, "strings", 64, pads * 2, 4, (0.34, 0.5), attack=0.6)
    t.add("solo", 64, solo([(b, d, n[:-1] + str(int(n[-1]) - 1)) for b, d, n in line(tune)], t.spb, 0.9))
    t.add("solo", 96, solo(line(tune), t.spb, 0.85))
    # breakdown: only the goop and the instruments talking
    chords(t, "choir", 128, pads, 4, (0.35, 0.6), attack=1.2, voices=7)
    chords(t, "strings", 128, pads, 4, 0.26, attack=1.2)
    bubbles(t, 126, 162, 1.1, 0.5)
    for i in range(16):
        t.add(
            "pings",
            128 + 2 * i + 0.5 * (i % 3),
            ping(cycle[(i // 2) % 8].split()[-1 - i % 3][:-1] + "5", 0.45, 0.6 * (-1) ** i),
        )
    for bar in range(8):
        t.add("drums", 128 + 4 * bar, pump(0.5))
    t.add("steam", 154, steam(3.2, 0.9, attack=3.0))
    # everything
    groove(160, 24, 1.0)
    for b in (160, 192, 224):
        t.add("drums", b, press(0.85))
    chords(t, "strings", 160, pads * 3, 4, (0.5, 0.66), attack=0.35)
    chords(t, "choir", 192, pads * 2, 4, (0.45, 0.7), attack=0.5, voices=7)
    sing(t, "strings", 192, up(tune), 0.5, voices=8)
    sing(t, "strings", 224, up(tune), 0.58, voices=8)
    t.add(
        "solo",
        224,
        solo([(b, d, n[:-1] + str(int(n[-1]) - 1)) for b, d, n in line(tune)], t.spb, 0.6, "horn"),
    )
    # shut-down
    groove(256, 8, 0.7, metal=False)
    groove(288, 4, 0.45, hats=False, metal=False)
    chords(
        t,
        "strings",
        256,
        [*pads, "B2 F#3 D4 F#4", "G2 D3 B3 D4", "E3 B3 D4 G4", "B2 F#3 C#4 D4"],
        4,
        (0.45, 0.15),
        attack=0.8,
    )
    t.add("hum", 250, motor("B1", 48 * t.spb, 0.5))
    t.add("steam", 304, steam(3.0, 0.6))
    return t


def residence_time() -> Track:
    """Plant music. Waiting for a vessel to fill: slow chords, goop, pipework ringing in the distance."""
    t = Track(63, 46 * 4, echo_beats=1.5, hall=5.0)
    band(t, goop=7, vibes=-2, metal=4)
    pads = [
        "C3 G3 E4 B4",
        "E3 B3 F#4 G4",
        "A2 E3 C4 B4",
        "D3 A3 G4 E4",
        "C3 G3 D4 F#4",
        "G2 D3 B3 A4",
        "F3 C4 E4 A4",
        "D3 A3 E4 G4",
    ]
    harp = [
        "C3 G3 E4 G4 B4 D5",
        "E3 B3 F#4 G4 B4 D5",
        "A2 E3 C4 E4 G4 B4",
        "D3 A3 D4 G4 A4 E5",
        "C3 G3 D4 F#4 G4 B4",
        "G2 D3 B3 D4 A4 B4",
        "F3 C4 E4 A4 C5 E5",
        "D3 A3 E4 G4 A4 D5",
    ]
    t.add("hum", 0, motor("C2", 92 * t.spb, 0.45, spin_up=8))
    t.add("hum", 88, motor("C2", 76 * t.spb, 0.45))
    bubbles(t, 0, 180, 0.55, 0.45)
    for i in range(2, 44):
        t.add("drums", 4 * i, pump(0.26))
        t.add("drums", 4 * i + 0.75, pump(0.15))
        if i % 3 == 0:
            t.add(
                "metal",
                4 * i + rng.choice([1.5, 2.5, 3]),
                clang(harp[(i // 2) % 8].split()[2], 0.35, rng.uniform(-0.8, 0.8), 2.2),
            )
        if i % 5 == 1:
            t.add("steam", 4 * i + 2, steam(2.5, 0.4, attack=0.6, where=rng.uniform(-0.8, 0.8)))
    for turn, vel in enumerate((0.26, 0.36)):  # two bars to a chord
        chords(t, "strings", 8 + 64 * turn, pads, 8, (vel, vel + 0.12), attack=2.2, release=2.2)
    chords(t, "choir", 72, pads, 8, (0.3, 0.55), attack=2.5, release=2.5, voices=8)
    for turn in range(2):
        for i, notes in enumerate(harp):
            for k, n in enumerate(notes.split()):
                t.add(
                    "plucks",
                    24 + 64 * turn * 1 + 8 * i + k * 0.5 - 16,
                    pluck(n, 0.34 + 0.02 * k, 5.0, 0.12, 0.998, -0.5 + 0.2 * k),
                    0.015,
                )
    # fragments of the theme, slowly, in this key
    phrase = "r:4 E5:2 B4:1 D5:1  F#5:5 r:3  E5:2 C5:1 B4:1 G4:4  A4:3 D5:1 E5:4  r:2 D5:2 F#5:2 G5:2 B5:5 A5:3  G5:2 E5:2 C5:4  A4:4 D5:4"
    for start, v in ((24, 0.5), (88, 0.62)):
        for b, _d, n in line(phrase, start - 16):
            t.add("vibes", b, vibes(n, v, 7.0, rng.uniform(-0.3, 0.3)), 0.02)
    low = "C4:6 D4:2 E4:8 C4:4 B3:4 A3:4 D4:4 G4:6 F#4:2 D4:8 C4:4 E4:4 D4:8"
    t.add("solo", 72, solo(line(low), t.spb, 0.7))
    chords(
        t,
        "strings",
        136,
        ["C3 G3 E4 D4", "G2 D3 B3 F#4", "C3 G3 D4 E4"],
        12,
        (0.4, 0.12),
        attack=2.5,
        release=4,
    )
    for b, n in ((138, "G4"), (141, "D5"), (146, "E5"), (152, "B4"), (160, "G5"), (166, "C5")):
        t.add("vibes", b, vibes(n, 0.45, 8.0))
    return t


def reflux() -> Track:
    """Plant music. Six-eight, going round and round: plucked strings, pipes for drums, a folk-like tune."""
    t = Track(198, 92 * 6, echo_beats=3, hall=2.8)  # beats are eighths
    band(t, plucks=0)
    bars = [
        "D3 A3 D4 E4 F4",
        "D3 A3 C4 E4 F4",
        "F2 C3 A3 C4 G4",
        "C3 G3 C4 D4 E4",
        "G2 D3 Bb3 D4 G4",
        "D3 A3 D4 F4 A4",
        "Bb2 F3 D4 F4 A4",
        "A2 E3 A3 D4 E4",
    ]
    pads = [
        "D3 A3 F4",
        "D3 A3 C4 F4",
        "F3 C4 A4",
        "C3 G3 E4",
        "G2 D3 Bb3 G4",
        "D3 A3 F4",
        "Bb2 F3 D4 A4",
        "A2 E3 A3 D4",
    ]
    roots = ["D2", "D2", "F1", "C2", "G1", "D2", "Bb1", "A1"]
    tune = "D4:3 F4:2 E4:1  D4:4 A3:2  F4:3 A4:2 G4:1  G4:4 E4:2  Bb4:3 A4:2 G4:1  A4:4 F4:2  D5:3 C5:2 Bb4:1  A4:3 G4:2 E4:1 "
    reply = "F4:3 G4:2 A4:1  C5:4 A4:2  A4:3 G4:2 F4:1  E4:4 G4:2  G4:3 D4:2 G4:1  F4:4 A4:2  Bb4:3 A4:2 F4:1  E4:6 "

    def guitar(where, soft=0.14):
        return lambda n, v: pluck(n, v, 2.0, soft, 0.995, where)

    def kit(start, n, level=1.0, busy=True):
        for bar in range(n):
            b = start + 6 * bar
            t.add("drums", b, pump(0.85 * level), 0.004)
            t.add("drums", b + 3, chuff(0.8 * level, -0.2), 0.004)
            if bar % 2:
                t.add("drums", b + 5, pump(0.5 * level), 0.004)
            if busy:
                for k, v in enumerate((0.5, 0.2, 0.3, 0.45, 0.22, 0.34)):
                    t.add(
                        "ticks",
                        b + k,
                        tick(v * level * rng.uniform(0.8, 1.1), 0.5 * (-1) ** k, (1, 1.2, 1.1)[k % 3]),
                        0.004,
                    )
                t.add("metal", b + 2, clang(bars[bar % 8].split()[2], 0.36 * level, 0.6, 0.6))
                t.add(
                    "metal",
                    b + 4.5 + 0.5 * (bar % 2),
                    clang(bars[bar % 8].split()[3], 0.28 * level, -0.6, 0.6),
                )

    ostinato(t, "plucks", 0, bars * 11, 6, (0, 2, 3, 4, 3, 2), 1, guitar(-0.4), 0.5, (0, 3))
    ostinato(t, "plucks", 96, bars * 3, 6, (4, None, 2, 3, None, 4), 1, guitar(0.5, 0.2), 0.38, (0,))
    ostinato(t, "plucks", 336, bars * 3, 6, (4, None, 2, 3, None, 4), 1, guitar(0.5, 0.2), 0.38, (0,))
    t.add("steam", 42, steam(1.6, 0.7, attack=1.4))
    kit(48, 8, 0.65, busy=False)
    kit(96, 24, 0.9)
    for start in [96 + 48 * k for k in range(3)] + [336, 384, 432]:
        for i, n in enumerate(roots):
            t.add("bass", start + 6 * i, bass(n, 2.7 * t.spb, 0.62))
            t.add("bass", start + 6 * i + 3, bass(n, 2.4 * t.spb, 0.45))
    t.add("solo", 48, solo(line(tune), t.spb, 0.75))
    t.add("solo", 96, solo(line(tune), t.spb, 0.9))
    t.add("solo", 144, solo(line(reply), t.spb, 0.85))
    chords(t, "strings", 96, pads * 2, 6, (0.26, 0.42), attack=0.5)
    sing(t, "strings", 192, line(tune), 0.55, voices=8)
    sing(t, "strings", 192, up(tune), 0.36, voices=5)
    chords(t, "strings", 192, pads, 6, 0.46, attack=0.3)
    # the condenser: choir and bubbles over the ostinato alone
    bubbles(t, 240, 336, 0.35, 0.5)
    chords(t, "choir", 240, pads * 2, 6, (0.35, 0.68), attack=0.7, voices=7)
    for b, _d, n in line(reply, 264):
        t.add("vibes", b, vibes(n[:-1] + str(int(n[-1]) + 1), 0.5, 4))
    for bar in range(0, 16, 2):
        t.add("drums", 240 + 6 * bar, pump(0.5))
    t.add("steam", 324, steam(2.4, 0.9, attack=3.2))
    kit(336, 24, 1.0)
    for b in (336, 384, 432):
        t.add("drums", b, press(0.8))
    chords(t, "strings", 336, pads * 3, 6, (0.48, 0.64), attack=0.25)
    chords(t, "choir", 384, pads * 2, 6, (0.5, 0.7), attack=0.3, voices=7)
    sing(t, "strings", 336, line(reply), 0.5, voices=8)
    sing(t, "strings", 384, up(tune), 0.56, voices=8)
    sing(t, "strings", 432, up(reply), 0.6, voices=8)
    t.add("solo", 384, solo(line(tune), t.spb, 0.7, "horn"))
    t.add("solo", 432, solo(line(reply), t.spb, 0.7, "horn"))
    kit(480, 4, 0.55, busy=False)
    chords(
        t,
        "strings",
        480,
        [*pads[:4], "Bb2 F3 D4", "A2 E3 A3 D4", "D3 A3 D4 F4", "D3 A3 D4"],
        6,
        (0.4, 0.15),
        attack=0.6,
    )
    t.add("plucks", 528, pluck("D3", 0.6, 5, 0.1, 0.998))
    t.add("plucks", 528.4, pluck("A3", 0.5, 5, 0.1, 0.998))
    t.add("plucks", 528.8, pluck("F4", 0.5, 5, 0.1, 0.998))
    return t


def spot_price() -> Track:
    """The store. Off the clock: electric piano and plucked bass over relays, with a till for a triangle."""
    t = Track(98, 56 * 4, echo_beats=0.667, hall=1.8)
    band(t, vibes=-2, plucks=0, rhodes=-3, strings=-9, metal=0, ticks=4)
    comp = ["E3 G3 B3 D4", "D3 F#3 A3 B3", "C3 E3 G3 B3", "C3 E3 G3 B3"]
    full = [*comp[:3], "C3 G3 B3 E4", *comp[:2], "G2 E3 A3 C4", "C3 F#3 A3 D4"]
    roots = [("C2", "G2"), ("B1", "F#2"), ("A1", "E2"), ("D2", "A2")] * 2
    tune = (
        "E5:1.67 D5:.33 B4:1 G4:1  D5:1.67 A4:.33 F#4:2  C5:1 E5:1 B4:1 G4:1  A4:2 B4:1 D5:1 "
        "G5:1.67 E5:.33 D5:1 B4:1  F#5:1.67 D5:.33 A4:2  C5:.67 D5:.33 E5:1 G5:2  E5:1 D5:1 A4:2"
    )

    def swing(k):  # k-th eighth of the bar, swung
        return k // 2 + (0.667 if k % 2 else 0.0)

    def kit(start, n, level=1.0):
        for bar in range(n):
            b = start + 4 * bar
            t.add("drums", b, pump(0.6 * level), 0.004)
            t.add("drums", b + 2.667, pump(0.42 * level), 0.004)
            for beat in (1, 3):
                t.add("drums", b + beat, chuff(0.6 * level, 0.1), 0.004)
                t.add("ticks", b + beat, tick(0.8 * level, 0.1, 0.62), 0.004)
            for k in range(8):
                t.add(
                    "ticks",
                    b + swing(k),
                    tick((0.4, 0.24)[k % 2] * level * rng.uniform(0.8, 1.1), 0.5, 1.25),
                    0.004,
                )
            if bar % 8 == 7:  # ker-ching
                t.add("metal", b + 3, clang("B5", 0.5, 0.4, 0.4))
                t.add("metal", b + 3.333, clang("D6", 0.5, 0.4, 0.6))

    def keys(start, n, vel=0.5):
        for bar in range(n):
            for beat, length in ((0, 1.4), (1.667, 1.0), (3.333 if bar % 2 else 3, 0.5)):
                for note in full[bar % 8].split():
                    t.add(
                        "rhodes",
                        start + 4 * bar + beat,
                        rhodes(
                            note[:-1] + str(int(note[-1]) + (1 if midi(note) < 52 else 0)),
                            vel * rng.uniform(0.85, 1.05),
                            length * t.spb,
                        ),
                        0.008,
                    )

    def walk(start, n):
        for bar in range(n):
            root, fifth = roots[bar % 8]
            for beat, note, v in ((0, root, 0.75), (1.667, root, 0.45), (2, fifth, 0.6), (3.333, fifth, 0.5)):
                t.add("plucks", start + 4 * bar + beat, pluck(note, v, 1.1, 0.3, 0.985), 0.006)

    keys(0, 52)
    walk(16, 36)
    walk(176, 8)
    kit(8, 2, 0.6)
    kit(16, 36)
    for start, v in ((32, 0.6), (96, 0.62), (144, 0.6)):
        for b, d, n in line(tune, start):
            t.add("vibes", b, vibes(n, v * rng.uniform(0.9, 1.05), d * t.spb + 1.5), 0.01)
    t.add("solo", 64, solo([(b, d, n[:-1] + str(int(n[-1]) - 1)) for b, d, n in line(tune)], t.spb, 0.7))
    chords(t, "strings", 64, full, 4, (0.25, 0.4), attack=0.6)
    chords(t, "strings", 96, full, 4, (0.36, 0.46), attack=0.5)
    bubbles(t, 128, 146, 1.4, 0.5)
    chords(t, "choir", 128, full * 1, 4, (0.3, 0.45), attack=0.8)
    chords(t, "strings", 144, full, 4, (0.4, 0.3), attack=0.6)
    for b in (30, 62, 126, 158):
        t.add("steam", b, steam(0.9, 0.5, where=-0.4))
    for k, n in enumerate(("G3", "B3", "D4", "F#4", "A4")):
        t.add("rhodes", 208 + k * 0.12, rhodes(n, 0.5, 4))
    t.add("plucks", 208, pluck("C2", 0.7, 4, 0.2, 0.996))
    return t


TRACKS = {
    "cold_start": cold_start,
    "control_room": control_room,
    "steady_state": steady_state,
    "residence_time": residence_time,
    "reflux": reflux,
    "spot_price": spot_price,
}

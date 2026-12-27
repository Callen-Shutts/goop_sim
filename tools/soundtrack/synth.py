"""Instruments, machine noises and mixing for the soundtrack. Needs numpy and scipy (the game doesn't).

Every instrument function returns a (samples, 2) stereo buffer; `Track` places buffers on named
stems by beat, sends the stems to one reverb and one echo, and masters the mix.
"""

import re

import numpy as np
from scipy import signal

SR = 44_100
rng = np.random.default_rng(7)

_STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def midi(name: str) -> int:
    letter, accidental, octave = re.fullmatch(r"([A-G])([#b]?)(-?\d)", name).groups()
    return 12 * (int(octave) + 1) + _STEPS[letter] + {"#": 1, "b": -1, "": 0}[accidental]


def hz(note) -> float:
    n = midi(note) if isinstance(note, str) else note
    return 440.0 * 2 ** ((n - 69) / 12)


def db(x: float) -> float:
    return 10 ** (x / 20)


def line(text: str, start: float = 0.0) -> list[tuple[float, float, str]]:
    """'D4:1.5 r:.5 A4:2' -> [(beat, length, note), ...]."""
    out, t = [], start
    for word in text.split():
        note, length = word.split(":")
        if note != "r":
            out.append((t, float(length), note))
        t += float(length)
    return out


def length_of(text: str) -> float:
    return sum(float(word.split(":")[1]) for word in text.split())


# -- building blocks -------------------------------------------------------------------


def time(dur: float) -> np.ndarray:
    return np.arange(int(dur * SR)) / SR


def envelope(
    dur: float, attack: float, release: float, sustain: float = 1.0, decay: float = 0.3
) -> np.ndarray:
    """Rises over `attack`, settles to `sustain`, and after `dur` falls over `release`."""
    t = time(dur + release)
    env = np.clip(t / max(attack, 1e-4), 0, 1)
    env = np.sin(env * np.pi / 2) ** 2
    env *= sustain + (1 - sustain) * np.exp(-np.maximum(0, t - attack) / decay)
    off = np.clip((t - dur) / release, 0, 1)
    return env * np.cos(off * np.pi / 2) ** 2


def saw(freq: np.ndarray, phase: float = 0.0) -> np.ndarray:
    """Band-limited (polyBLEP) sawtooth at a changing frequency."""
    dt = freq / SR
    p = (np.cumsum(dt) + phase) % 1.0
    y = 2 * p - 1
    a = p < dt
    t = p[a] / dt[a]
    y[a] -= 2 * t - t * t - 1
    b = p > 1 - dt
    t = (p[b] - 1) / dt[b]
    y[b] -= t * t + 2 * t + 1
    return y


def filt(x: np.ndarray, kind: str, freq, order: int = 2) -> np.ndarray:
    return signal.sosfilt(signal.butter(order, freq, kind, fs=SR, output="sos"), x, axis=0)


def peak(x: np.ndarray, freq: float, gain_db: float, q: float = 1.0) -> np.ndarray:
    """A bell equaliser."""
    a, w = db(gain_db / 2), 2 * np.pi * freq / SR
    alpha = np.sin(w) / (2 * q)
    b = np.array([1 + alpha * a, -2 * np.cos(w), 1 - alpha * a])
    c = np.array([1 + alpha / a, -2 * np.cos(w), 1 - alpha / a])
    return signal.lfilter(b / c[0], c / c[0], x, axis=0)


def pan(x: np.ndarray, where: float = 0.0) -> np.ndarray:
    """Mono -> stereo, constant power; -1 left, +1 right."""
    angle = (where + 1) * np.pi / 4
    return np.stack([x * np.cos(angle), x * np.sin(angle)], axis=1)


def noise(n: int) -> np.ndarray:
    return rng.standard_normal(n)


def modes(freq: float, ratios, amps, decays, dur: float) -> np.ndarray:
    """Struck-object synthesis: decaying partials."""
    t = time(dur)
    y = np.zeros(len(t))
    for r, a, d in zip(ratios, amps, decays):
        if freq * r < SR * 0.45:
            y += a * np.sin(2 * np.pi * freq * r * t + rng.uniform(0, 0.6)) * np.exp(-t / d)
    fade = min(len(t), int(0.02 * SR))
    y[-fade:] *= np.linspace(1, 0, fade)
    y[: int(0.001 * SR)] *= np.linspace(0, 1, int(0.001 * SR))
    return y


# -- instruments -----------------------------------------------------------------------


def _wander(n: int, cents: float, rate: float = 3.0) -> np.ndarray:
    """Slow random pitch drift, so players in a section never line up."""
    points = max(4, int(n / SR * rate) + 3)
    return np.interp(np.linspace(0, points - 1, n), np.arange(points), rng.normal(0, cents, points))


def section(
    note,
    dur: float,
    vel: float = 0.7,
    voices: int = 6,
    attack: float = 0.4,
    release: float = 0.9,
    spread: float = 0.8,
    vibrato: float = 9.0,
) -> np.ndarray:
    """A section of bowed or sung voices on one note: raw, spread, detuned sawtooths. The stem's
    filter makes it strings or choir."""
    f = hz(note)
    env = envelope(dur, attack, release)
    n = len(env)
    t = np.arange(n) / SR
    out = np.zeros((n, 2))
    for i in range(voices):
        depth = vibrato * np.clip((t - 0.25) / 0.6, 0, 1)
        cents = (
            rng.normal(0, 5)
            + _wander(n, 2.5)
            + depth * np.sin(2 * np.pi * rng.uniform(4.6, 5.8) * t + rng.uniform(0, 6))
        )
        y = saw(f * 2 ** (cents / 1200), rng.random())
        out += pan(y, spread * (2 * i / max(1, voices - 1) - 1))
    out = filt(out, "lowpass", min(12_000, 700 + 4200 * vel**1.3 + f), 2)
    return out * env[:, None] * vel / np.sqrt(voices) * 0.5


def solo(notes, spb: float, vel: float = 0.8, voice: str = "cello") -> np.ndarray:
    """One legato player: `notes` from line() (beats), sliding between notes, swelling on long ones."""
    end = max(b + d for b, d, _n in notes) * spb + 1.2
    n = int(end * SR)
    freq = np.zeros(n)
    amp = np.zeros(n)
    last = hz(notes[0][2])
    for k, (b, d, name) in enumerate(notes):
        i, j = int(b * spb * SR), min(n, int((b + d) * spb * SR))
        f, m = hz(name), j - i
        tt = np.arange(m) / SR
        freq[i:] = f
        freq[i:j] = f * (last / f) ** np.exp(-tt / 0.028)
        shape = 0.72 + 0.28 * np.sin(np.pi * np.clip(np.arange(m) / m, 0, 1)) ** 0.8
        amp[i:j] = shape * (1 - 0.35 * np.exp(-tt / 0.05))
        gap = k + 1 < len(notes) and notes[k + 1][0] - (b + d) > 0.01
        if gap or k + 1 == len(notes):
            tail = min(n - j, int(0.35 * SR))
            amp[j : j + tail] = amp[j - 1] * np.cos(np.linspace(0, np.pi / 2, tail)) ** 2
        last = f
    freq[freq == 0] = hz(notes[0][2])
    amp = signal.sosfiltfilt(signal.butter(1, 14, fs=SR, output="sos"), amp)
    t = np.arange(n) / SR
    held = np.ones(n)
    for b, d, _name in notes:  # vibrato grows into each note
        i, j = int(b * spb * SR), min(n, int((b + d) * spb * SR))
        held[i:j] = np.clip((np.arange(j - i) / SR - 0.12) / 0.5, 0, 1)
    held = signal.sosfiltfilt(signal.butter(1, 8, fs=SR, output="sos"), held)
    cents = _wander(n, 2) + 14 * held * np.sin(2 * np.pi * 5.2 * t + 0.6 * np.sin(2 * np.pi * 0.3 * t))
    f = np.maximum(20, freq * 2 ** (cents / 1200))
    y = saw(f) + 0.35 * saw(f * 1.0015, 0.4)
    if voice == "cello":
        y += 0.06 * filt(noise(n), "bandpass", (900, 4000))  # bow
        y = filt(y, "lowpass", 2600, 2)
        for fr, g, q in ((220, 4, 1.2), (430, 3, 1.5), (900, -3, 1.0), (1500, 3, 1.5)):
            y = peak(y, fr, g, q)
    else:  # horn
        y = filt(y, "lowpass", 1100, 2)
        y = peak(y, 450, 5, 1.0)
    return pan(y * amp * vel * 0.28, 0.0)


def piano(note, vel: float = 0.6, dur: float = 4.0) -> np.ndarray:
    """A soft felt piano."""
    f = hz(note)
    base = 3.2 * (220 / f) ** 0.45
    k = np.arange(1, 13)
    ratios = k * np.sqrt(1 + 0.0004 * k * k)
    amps = vel ** (0.5 + 0.12 * k) / k**1.5
    decays = base / (1 + 0.45 * (k - 1))
    dur = min(dur, base * 2.2)
    left = modes(f * 0.9996, ratios, amps, decays, dur)
    right = modes(f * 1.0005, ratios, amps, decays, dur)
    t = time(dur)
    thud = filt(noise(len(t)), "lowpass", 500) * np.exp(-t / 0.018) * 0.25 * vel
    where = np.clip((np.log2(f / 260)) * 0.25, -0.6, 0.6)
    return (
        (np.stack([left, right], 1) + thud[:, None])
        * [1 - 0.4 * max(0, where), 1 + 0.4 * min(0, where)]
        * 0.5
        * vel
    )


def marimba(note, vel: float = 0.7, where: float = 0.0) -> np.ndarray:
    f = hz(note)
    d = 0.42 * (260 / f) ** 0.6
    y = modes(f, (1, 3.95, 9.4), (1, 0.28 * vel, 0.10 * vel), (d, d * 0.28, d * 0.1), min(2.0, d * 6))
    y[: int(0.01 * SR)] += (
        filt(noise(int(0.01 * SR)), "highpass", 1500) * np.linspace(0.12, 0, int(0.01 * SR)) * vel
    )
    return pan(y * vel * 0.5, where)


def vibes(note, vel: float = 0.6, dur: float = 4.0, where: float = 0.0) -> np.ndarray:
    f = hz(note)
    y = modes(f, (1, 4.0, 10.1), (1, 0.16 * vel, 0.05 * vel), (1.9, 0.6, 0.12), dur)
    t = np.arange(len(y)) / SR
    swing = 0.5 * np.sin(2 * np.pi * 4.7 * t)
    return (
        np.stack([y * (0.85 + 0.15 * swing), y * (0.85 - 0.15 * swing)], 1)
        * vel
        * 0.4
        * [1 - where * 0.4, 1 + where * 0.4]
    )


def rhodes(note, vel: float = 0.6, dur: float = 2.0) -> np.ndarray:
    f = hz(note)
    env = envelope(dur, 0.004, 0.25, 0.25, 1.2)
    t = np.arange(len(env)) / SR
    index = 1.6 * vel * np.exp(-t / 0.35)
    y = np.sin(2 * np.pi * f * t + index * np.sin(2 * np.pi * f * t))
    y += 0.10 * vel * np.sin(2 * np.pi * f * 14 * t) * np.exp(-t / 0.05)
    swing = np.sin(2 * np.pi * 3.1 * t)
    return np.stack([y * (0.8 + 0.2 * swing), y * (0.8 - 0.2 * swing)], 1) * (env * vel * 0.3)[:, None]


def pluck(
    note, vel: float = 0.7, dur: float = 2.5, soft: float = 0.18, hold: float = 0.996, where: float = 0.0
) -> np.ndarray:
    """A plucked string (Karplus-Strong). Lower `hold` for pizzicato."""
    f = hz(note)
    n = int(dur * SR)
    burst = int(SR / f) + 1
    x = np.zeros(n)
    x[:burst] = filt(noise(burst + 200), "lowpass", 1200 + 5000 * vel)[200:]
    period = SR / f - 1
    whole, frac = int(period), period - int(period)
    taps = np.convolve([soft, 1 - 2 * soft, soft], [1 - frac, frac]) * hold
    a = np.zeros(whole + len(taps))
    a[0] = 1
    a[whole:] -= taps
    y = filt(signal.lfilter([1.0], a, x), "highpass", 40)
    y[-int(0.05 * SR) :] *= np.linspace(1, 0, int(0.05 * SR))
    return pan(y / (np.abs(y).max() + 1e-9) * vel * 0.4, where)


def bass(note, dur: float, vel: float = 0.7) -> np.ndarray:
    f = hz(note)
    env = envelope(dur, 0.015, 0.12, 0.75, 0.4)
    t = np.arange(len(env)) / SR
    y = np.sin(2 * np.pi * f * t) + 0.35 * filt(saw(np.full(len(t), f)), "lowpass", 380)
    return pan(np.tanh(1.3 * y) * env * vel * 0.4)


# -- the plant ---------------------------------------------------------------------------


def pump(vel: float = 0.8) -> np.ndarray:
    """A reciprocating pump's stroke: a thump and a chuff."""
    t = time(0.45)
    f = 46 + 60 * np.exp(-t / 0.03)
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.13)
    y += 0.22 * filt(noise(len(t)), "bandpass", (250, 1100)) * np.exp(-t / 0.05)
    return pan(np.tanh(1.5 * y) * vel * 0.7)


def chuff(vel: float = 0.6, where: float = 0.2) -> np.ndarray:
    """The pump's return stroke: air through a valve."""
    t = time(0.3)
    y = filt(noise(len(t)), "bandpass", (500, 2600)) * np.clip(t / 0.03, 0, 1) * np.exp(-t / 0.06)
    return pan(y * vel * 0.45, where)


def tick(vel: float = 0.5, where: float = 0.0, pitch: float = 1.0) -> np.ndarray:
    """A relay or valve actuator clicking over."""
    y = modes(2900 * pitch, (1, 1.71, 2.63), (0.5, 0.4, 0.25), (0.012, 0.008, 0.005), 0.08)
    y[:150] += filt(noise(150), "highpass", 4000) * np.linspace(0.5, 0, 150)
    return pan(y * vel * 0.35, where)


def clang(note, vel: float = 0.6, where: float = 0.0, ring: float = 1.4) -> np.ndarray:
    """A length of pipe, struck. Tuned, so it belongs to the harmony."""
    f = hz(note)
    ratios = np.array([1, 2.756, 5.404, 8.933, 1.006, 2.77])
    y = modes(
        f,
        ratios,
        (0.8, 0.5 * vel, 0.35 * vel**2, 0.2 * vel**2, 0.5, 0.3 * vel),
        ring * np.array([1, 0.5, 0.25, 0.12, 0.9, 0.45]),
        ring * 4,
    )
    y[:400] += filt(noise(400), "highpass", 1200) * np.linspace(0.6, 0, 400) * vel
    return pan(y * vel * 0.3, where)


def press(vel: float = 0.8) -> np.ndarray:
    """A stamping press: the big downbeat."""
    t = time(1.6)
    f = 34 + 50 * np.exp(-t / 0.05)
    y = 1.1 * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.35)
    y += 0.5 * filt(noise(len(t)), "lowpass", 700) * np.exp(-t / 0.07)
    y += 0.16 * modes(
        171, (1, 1.58, 2.24, 3.17, 4.11), (1, 0.8, 0.7, 0.5, 0.4), (0.5, 0.4, 0.3, 0.2, 0.15), 1.6
    )
    return pan(np.tanh(1.4 * y) * vel * 0.7)


def steam(dur: float = 1.2, vel: float = 0.5, attack: float = 0.05, where: float = 0.0) -> np.ndarray:
    """A relief valve letting go (a long attack makes it a swell)."""
    env = envelope(dur, attack, dur * 0.7, 0.5, dur / 2)
    out = np.stack([noise(len(env)), noise(len(env))], 1)
    out = filt(filt(out, "highpass", 1800), "lowpass", 9000, 1)
    return out * env[:, None] * vel * 0.11 * [1 - where * 0.6, 1 + where * 0.6]


def bubble(vel: float = 0.5, size: float = 1.0, where: float = 0.0) -> np.ndarray:
    """Goop, bubbling: a bubble's pitch rises as it reaches the surface."""
    t = time(0.22 * size)
    f = rng.uniform(260, 620) / size * (1 + 2.2 * t / t[-1])
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.clip(t / 0.006, 0, 1) * np.exp(-t / (0.05 * size))
    return pan(y * vel * 0.35, where)


def ping(note, vel: float = 0.5, where: float = 0.0) -> np.ndarray:
    """A control-room annunciator, politely in key."""
    y = modes(hz(note), (1, 2.0, 3.01), (1, 0.18, 0.05), (0.28, 0.14, 0.06), 1.2)
    return pan(y * vel * 0.25, where)


def motor(note, dur: float, vel: float = 0.5, spin_up: float = 0.0) -> np.ndarray:
    """A motor's hum on a pitch, optionally spinning up to it."""
    env = envelope(dur, max(1.5, spin_up), 3.0)
    t = np.arange(len(env)) / SR
    f = hz(note) * (1 - 0.6 * np.exp(-t / (spin_up / 3)) if spin_up else np.ones(len(t)))
    ph = 2 * np.pi * np.cumsum(f) / SR
    out = np.zeros((len(t), 2))
    for k, a in ((1, 1.0), (2, 0.6), (3, 0.22), (4, 0.3), (6, 0.12), (8, 0.06)):
        wob = 1 + 0.18 * np.sin(2 * np.pi * rng.uniform(0.1, 0.6) * t + rng.uniform(0, 6))
        out += pan(a * np.sin(k * ph + rng.uniform(0, 6)) * wob, rng.uniform(-0.6, 0.6))
    air = np.stack([noise(len(t)), noise(len(t))], 1)
    out += 0.25 * filt(air, "bandpass", (120, 600)) * (1 + 0.3 * np.sin(ph / 4))[:, None]
    return out * env[:, None] * vel * 0.16


# -- mixing ------------------------------------------------------------------------------


def impulse(seconds: float = 3.2, bright: float = 0.45) -> np.ndarray:
    """A big turbine hall: noise dying away, the treble first."""
    t = time(seconds * 1.1)
    out = np.zeros((len(t), 2))
    for ch in range(2):
        x = noise(len(t))
        low, mid, high = filt(x, "lowpass", 350), filt(x, "bandpass", (350, 3000)), filt(x, "highpass", 3000)
        for band, t60, g in ((low, seconds * 1.05, 0.7), (mid, seconds, 1.0), (high, seconds * bright, 0.6)):
            out[:, ch] += g * band * 10 ** (-3 * t / t60)
    out *= np.clip(t / 0.03, 0, 1)[:, None]
    for _ in range(14):  # early reflections
        out[int(rng.uniform(0.008, 0.07) * SR), rng.integers(2)] += rng.uniform(3, 8) * rng.choice([-1, 1])
    out = np.concatenate([np.zeros((int(0.018 * SR), 2)), out])
    return out / np.sqrt((out**2).sum(0).mean())


def loudness(x: np.ndarray) -> float:
    """Integrated loudness, roughly LUFS (K-weighting, gated)."""
    y = filt(peak(x, 3500, 3.5, 0.5), "highpass", 38)
    size = int(0.4 * SR)
    blocks = np.array([(y[i : i + size] ** 2).mean(0).sum() for i in range(0, len(y) - size, size // 4)])
    levels = -0.691 + 10 * np.log10(blocks + 1e-12)
    keep = blocks[levels > -70]
    gate = -0.691 + 10 * np.log10(keep.mean()) - 10
    return -0.691 + 10 * np.log10(blocks[levels > gate].mean())


class Track:
    """Buffers placed on stems by beat. stem(name, gain, reverb, echo, shape) sets one up."""

    def __init__(
        self, bpm: float, beats: float, tail: float = 7.0, echo_beats: float = 0.75, hall: float = 3.2
    ):
        self.spb = 60 / bpm
        self.n = int((beats * self.spb + tail) * SR)
        self.stems: dict = {}
        self.setup: dict = {}
        self.echo_s = echo_beats * self.spb
        self.hall = hall

    def stem(
        self, name: str, gain: float = 0.0, reverb: float = -12.0, echo: float | None = None, shape=None
    ) -> None:
        self.setup[name] = (gain, reverb, echo, shape)
        self.stems[name] = np.zeros((self.n, 2), dtype=np.float64)

    def add(self, name: str, beat: float, buf: np.ndarray, human: float = 0.006) -> None:
        i = max(0, int((beat * self.spb + rng.normal(0, human)) * SR))
        j = min(self.n, i + len(buf))
        if j > i:
            self.stems[name][i:j] += buf[: j - i]

    def mix(self, target: float = -16.0, report: bool = False) -> np.ndarray:
        dry, wet, echo = (np.zeros((self.n, 2)) for _ in range(3))
        for name, (gain, reverb, send, shape) in self.setup.items():
            x = self.stems[name]
            if shape is not None:
                x = shape(x)
            x = x * db(gain)
            if report and np.abs(x).max() > 0:
                print(f"    {name:10} {loudness(x):6.1f} LUFS  peak {20 * np.log10(np.abs(x).max()):6.1f} dB")
            dry += x
            wet += x * db(reverb)
            if send is not None:
                echo += x * db(send)
        d = int(self.echo_s * SR)
        ping_pong = np.zeros_like(echo)
        source = filt(filt(echo.mean(1), "highpass", 250), "lowpass", 3200)
        for k in range(1, 7):
            side = np.array([1.0, 0.25]) if k % 2 else np.array([0.25, 1.0])
            if k * d < self.n:
                ping_pong[k * d :] += source[: self.n - k * d, None] * side * 0.55**k
        wet += 0.3 * ping_pong
        wet = filt(wet, "highpass", 140)
        ir = impulse(self.hall)
        hall = np.stack([signal.fftconvolve(wet[:, c], ir[:, c])[: self.n] for c in range(2)], 1)
        return master(dry + ping_pong + hall, target)


def master(x: np.ndarray, target: float = -16.0) -> np.ndarray:
    x = filt(x, "highpass", 28)
    x = peak(peak(x, 280, -1.5, 0.8), 9000, 1.5, 0.6)
    x *= db(target - loudness(x))
    # A slow, gentle compressor, then a look-ahead limiter.
    size = 1024
    blocks = np.sqrt([(x[i : i + size] ** 2).mean() for i in range(0, len(x), size)])
    level = 20 * np.log10(
        signal.sosfiltfilt(signal.butter(1, 1.2, fs=SR / size, output="sos"), blocks).clip(1e-5)
    )
    reduce = -np.maximum(0, level - (target + 1)) * 0.35
    x *= db(np.interp(np.arange(len(x)), np.arange(len(blocks)) * size, reduce))[:, None]
    x *= db(target - loudness(x))
    ceiling = db(-1.5)
    over = np.abs(x).max(1)
    width = int(0.006 * SR)
    from scipy.ndimage import maximum_filter1d, uniform_filter1d

    need = np.minimum(1, ceiling / np.maximum(maximum_filter1d(over, 2 * width + 1), 1e-9))
    x *= uniform_filter1d(need, width)[:, None]
    fade = int(3.5 * SR)
    x[-fade:] *= (np.cos(np.linspace(0, np.pi / 2, fade)) ** 2)[:, None]
    return np.clip(x, -0.98, 0.98)

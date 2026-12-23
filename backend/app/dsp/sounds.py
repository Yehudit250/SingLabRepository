"""Background music, wordless voices, ambience and short effects for narration.

Everything is synthesised here, so there are no copyrights and no files to store. Loops are built on a circular
time line (what rings past the end continues at the beginning), so they repeat without a seam.
"""

from functools import lru_cache

import numpy as np
from scipy.signal import butter, resample_poly, sosfilt

from . import SR, effects

# key: (Hebrew name, category, loops)
LIBRARY = {
    "calm": ("רוגע", "music", True),
    "piano": ("פסנתר עדין", "music", True),
    "story": ("קסם של סיפור", "music", True),
    "hope": ("מרומם", "music", True),
    "tension": ("מתח", "music", True),
    "podcast": ("קצב קליל", "music", True),
    "hum": ("זמזום חרישי", "voices", True),
    "choir": ("מקהלה רכה", "voices", True),
    "choir_rise": ("מקהלה מרוממת", "voices", True),
    "rain": ("גשם", "ambience", True),
    "wind": ("רוח", "ambience", True),
    "sea": ("גלי ים", "ambience", True),
    "stream": ("נחל", "ambience", True),
    "fire": ("מדורה", "ambience", True),
    "birds": ("ציפורים", "ambience", True),
    "night": ("לילה וצרצרים", "ambience", True),
    "ding": ("צלצול פתיחה", "effects", False),
    "bells": ("פעמונים", "effects", False),
    "whoosh": ("מעבר מהיר", "effects", False),
    "riser": ("מתח עולה", "effects", False),
    "boom": ("מכה עמוקה", "effects", False),
    "thunder": ("רעם", "effects", False),
    "applause": ("מחיאות כפיים", "effects", False),
    "knock": ("דפיקות בדלת", "effects", False),
    "steps": ("צעדים", "effects", False),
    "clock": ("תקתוק שעון", "effects", False),
    "page": ("דפדוף", "effects", False),
    "heartbeat": ("דופק", "effects", False),
}
# How loud each category sits next to the narrator (dB).
CATEGORY_DB = {"music": -8.0, "voices": -8.0, "ambience": -11.0, "effects": -5.0, "own": -8.0}



def gain(category: str) -> float:
    """Effects are matched by peak and not by average level, hence the extra factor."""
    return 10 ** (CATEGORY_DB[category] / 20) * (2.0 if category == "effects" else 1.0)


hz = lambda note: 440.0 * 2 ** ((note - 69) / 12)


class _Tape:
    """Stereo buffer; with loop=True everything wraps around the end."""

    def __init__(self, seconds: float, loop: bool):
        self.n, self.loop = int(seconds * SR), loop
        self.data = np.zeros((self.n, 2), dtype=np.float32)

    def add(self, at: float, sound: np.ndarray, gain: float = 1.0, pan: float = 0.0) -> None:
        angle = (pan + 1) * np.pi / 4
        i = int(at * SR)
        if not self.loop:
            sound = sound[: max(0, self.n - i)]
        index = np.arange(i, i + len(sound)) % self.n
        np.add.at(self.data, index, (sound * gain)[:, None] * np.array([np.cos(angle), np.sin(angle)], dtype=np.float32))

    def room(self, amount: float, kind: str = "hall") -> None:
        mono = self.data.mean(axis=1)
        if self.loop:  # play it twice and keep the second round: the tail of the end rings into the beginning
            self.data += effects.reverb(np.concatenate([mono, mono]), amount, kind)[self.n:]
        else:
            self.data += effects.reverb(mono, amount, kind)


def _time(seconds: float, rate: int = SR) -> np.ndarray:
    return np.arange(int(seconds * rate)) / rate


SLOW = 4  # pads and voices hold nothing above 5 kHz: build them at a quarter of the rate, four times faster


def _swell(n: int, attack: float, release: float, rate: int = SR) -> np.ndarray:
    a, r = min(n // 2, int(attack * rate)), min(n // 2, int(release * rate))
    env = np.ones(n)
    env[:a] = np.sin(np.linspace(0, np.pi / 2, a)) ** 2
    env[n - r:] = np.cos(np.linspace(0, np.pi / 2, r)) ** 2
    return env


def _pad(f: float, seconds: float, rng, bright: float = 1.7) -> np.ndarray:
    t = _time(seconds, SR // SLOW)
    out = np.zeros(len(t))
    for detune in (-0.07, 0.0, 0.06):
        base = f * 2 ** (detune / 12)
        for h in range(1, 9):
            if base * h < 5000:
                out += np.sin(2 * np.pi * base * h * t + rng.uniform(0, 6.28)) / h ** bright
    return resample_poly(out * _swell(len(t), seconds * 0.3, seconds * 0.35, SR // SLOW) / 3, SLOW, 1)


def _piano(f: float, seconds: float = 3.5) -> np.ndarray:
    t = _time(seconds)
    out = np.zeros(len(t))
    for h in range(1, 10):
        partial = f * h * np.sqrt(1 + 0.0004 * h * h)
        if partial < 10000:
            out += np.sin(2 * np.pi * partial * t) * np.exp(-t * (0.9 + 0.55 * h) * (f / 260) ** 0.4) / h ** 1.35
    return out * np.minimum(1, t / 0.006) * _swell(len(t), 0.002, 0.4)


def _bell(f: float, seconds: float = 2.5, partials=((1, 1, 1.6), (2.76, 0.45, 3), (5.4, 0.22, 5), (8.9, 0.08, 8))) -> np.ndarray:
    t = _time(seconds)
    out = sum(g * np.sin(2 * np.pi * f * k * t) * np.exp(-t * d) for k, g, d in partials if f * k < 16000)
    return out * np.minimum(1, t / 0.003) * _swell(len(t), 0.002, 0.3)


VOWELS = {"ah": ((700, 110, 1.0), (1150, 130, 0.6), (2700, 220, 0.25)), "oo": ((320, 80, 1.0), (850, 120, 0.25), (2400, 250, 0.05)),
          "mm": ((260, 90, 1.0), (1000, 200, 0.05), (2200, 300, 0.02))}


def _singer(f: float, seconds: float, vowel: str, rng) -> np.ndarray:
    """One wordless voice: harmonics shaped by the resonances of the mouth, with a slow, imperfect vibrato."""
    t = _time(seconds, SR // SLOW)
    rate, depth = rng.uniform(4.6, 5.6), rng.uniform(0.1, 0.2)
    cents = rng.normal(0, 0.05) + depth * np.sin(2 * np.pi * rate * t + rng.uniform(0, 6.28)) * np.minimum(1, t / 0.8)
    phase = 2 * np.pi * np.cumsum(f * 2 ** (cents / 12)) / (SR // SLOW)
    out = np.zeros(len(t))
    for h in range(1, 26):
        if f * h > 5000:
            break
        shape = sum(g * np.exp(-0.5 * ((f * h - c) / w) ** 2) for c, w, g in VOWELS[vowel]) + 0.02
        out += shape / h ** 0.5 * np.sin(h * phase + rng.uniform(0, 6.28))
    env = _swell(len(t), min(1.0, seconds * 0.25), min(1.4, seconds * 0.35), SR // SLOW)
    return resample_poly(out * env, SLOW, 1)


def _noise(n: int, rng, shape) -> np.ndarray:
    """Coloured noise that repeats exactly after n samples. shape(frequencies) -> amplitude."""
    f = np.fft.rfftfreq(n, 1 / SR)
    spectrum = shape(np.maximum(f, 1.0)) * np.exp(1j * rng.uniform(0, 2 * np.pi, len(f)))
    spectrum[0] = 0
    x = np.fft.irfft(spectrum, n)
    return x / (x.std() + 1e-12)


def _band(lo: float, hi: float, slope: float = 0.0):
    return lambda f: f ** slope / np.sqrt((1 + (lo / f) ** 4) * (1 + (f / hi) ** 4))


def _wander(n: int, rng, cycles: int) -> np.ndarray:
    """Slow random movement 0..1, periodic over the loop."""
    t = np.arange(n) / n
    x = sum(np.sin(2 * np.pi * k * t + rng.uniform(0, 6.28)) / k ** 0.5 for k in range(1, cycles + 1))
    return (x - x.min()) / (x.max() - x.min())


# chords as MIDI notes, bass first
CALM = [(45, 57, 60, 64, 71), (41, 57, 60, 65, 67), (48, 55, 60, 64, 67), (43, 55, 59, 62, 69)]
HOPE = [(48, 55, 60, 64, 67), (43, 55, 59, 62, 67), (45, 57, 60, 64, 69), (41, 53, 60, 65, 69)]
TALE = [(50, 57, 62, 65, 69), (46, 58, 62, 65, 70), (43, 55, 62, 67, 70), (45, 57, 61, 64, 69)]


def _music(key: str, rng) -> np.ndarray:
    chords = {"calm": CALM, "piano": CALM, "story": TALE, "hope": HOPE, "podcast": HOPE, "tension": None}[key]
    bar = {"calm": 7.0, "piano": 5.0, "story": 4.8, "hope": 6.0, "podcast": 4.0, "tension": 6.0}[key]
    tape = _Tape(bar * 4, True)
    if key == "tension":
        for i, bass in enumerate((38, 38, 39, 37)):
            tape.add(i * bar - 1 if i else tape.n / SR - 1, _pad(hz(bass), bar + 2, rng, 1.2), 0.8)
            tape.add(i * bar + 1, _pad(hz(bass + 24 + (6 if i % 2 else 7)), bar, rng, 2.2), 0.16, 0.4 if i % 2 else -0.4)
            for k in range(4):  # a low pulse
                t = _time(0.5)
                tape.add(i * bar + k * bar / 4, np.sin(2 * np.pi * (48 * t + 6 * (1 - np.exp(-t * 18)))) * np.exp(-t * 9) * np.minimum(1, t / 0.004), 0.9)
        tape.room(0.8)
        return tape.data
    for i, chord in enumerate(chords):
        at = i * bar
        if key in ("calm", "hope", "story"):
            for j, note in enumerate(chord):
                sound = _pad(hz(note), bar * 1.45, rng, 1.6 if key == "hope" else 2.0)
                tape.add((at - bar * 0.2) % (bar * 4), sound, (0.5 if j else 0.65) * (0.5 if key == "story" else 1), (j - 2) * 0.3)
        if key == "piano":
            tape.add(at, _piano(hz(chord[0]), 5), 0.7)
            for k, j in enumerate((1, 3, 4, 2, 3, 4, 2, 3)):
                tape.add(at + k * bar / 8 + rng.uniform(0, 0.015), _piano(hz(chord[j] + (12 if j > 2 else 0))), rng.uniform(0.3, 0.5), (j - 2) * 0.2)
        if key == "story":
            for k, j in enumerate((2, 4, 3, 4, 1, 3, 2, 4)):
                if (i + k) % 7 != 6:
                    tape.add(at + k * bar / 8, _bell(hz(chord[j] + 24)), rng.uniform(0.18, 0.3), rng.uniform(-0.5, 0.5))
        if key == "hope":
            for k in range(4):
                tape.add(at + k * bar / 4, _piano(hz(chord[(1, 3, 4, 3)[k]] + 12)), 0.3, (k - 1.5) * 0.25)
        if key == "podcast":
            for k in range(8):
                step = at + k * bar / 8
                tape.add(step, _piano(hz(chord[(1, 3, 2, 4, 3, 2, 4, 3)[k]]), 0.9), 0.4 if k % 2 else 0.55, 0.35 if k % 2 else -0.35)
                if k % 4 == 0:
                    tape.add(step, _piano(hz(chord[0]), 1.4), 0.9)
                tick = rng.standard_normal(int(0.05 * SR)) * np.exp(-_time(0.05) * 90)
                tape.add(step + bar / 16, sosfilt(butter(2, 6000, "highpass", fs=SR, output="sos"), tick), 0.12, 0.2)
    tape.room({"calm": 0.7, "piano": 0.45, "story": 0.6, "hope": 0.6, "podcast": 0.15}[key])
    return tape.data


def _voices(key: str, rng) -> np.ndarray:
    chords, bar = (HOPE, 5.0) if key == "choir_rise" else (CALM, 6.5)
    vowel = {"hum": "mm", "choir": "oo", "choir_rise": "ah"}[key]
    tape = _Tape(bar * 4, True)
    for i, chord in enumerate(chords):
        for j, note in enumerate(chord[:4] if key == "hum" else chord):
            for _ in range(2 if key == "hum" else 3):
                sound = _singer(hz(note), bar * 1.25, vowel, rng)
                tape.add((i * bar - bar * 0.12 + rng.uniform(0, 0.06)) % (bar * 4), sound, 0.5 if j else 0.6, float(np.clip((j - 2) * 0.35 + rng.uniform(-0.2, 0.2), -1, 1)))
    tape.room(0.8)
    return tape.data


def _drops(tape: _Tape, rng, count: int, make, gain=(0.1, 1.0)) -> None:
    for _ in range(count):
        tape.add(rng.uniform(0, tape.n / SR), make(), rng.uniform(*gain) ** 2, rng.uniform(-0.9, 0.9))


def _ambience(key: str, rng) -> np.ndarray:
    tape = _Tape(20, True)
    n = tape.n
    wide = lambda shape: np.stack([_noise(n, rng, shape), _noise(n, rng, shape)], axis=1)
    if key == "rain":
        tape.data += wide(_band(500, 9000, -0.3)) * 0.5 * (0.85 + 0.15 * _wander(n, rng, 6))[:, None]
        def drop():
            t = _time(0.03)
            return np.sin(2 * np.pi * rng.uniform(1800, 5200) * t) * np.exp(-t * rng.uniform(150, 350))
        _drops(tape, rng, 900, drop, (0.3, 1.2))
    elif key == "wind":
        a, b = _wander(n, rng, 7), _wander(n, rng, 9)
        tape.data += wide(_band(90, 420, -0.6)) * (0.25 + 0.75 * a)[:, None] + wide(_band(500, 1100, -0.2)) * 0.45 * (b ** 2)[:, None]
    elif key == "sea":
        t = np.arange(n) / n
        for phase, side in ((0.0, 0.8), (0.37, 1.0)):
            wave = np.maximum(0, np.sin(2 * np.pi * (2 * t + phase)) * 0.5 + 0.5) ** 2.2
            tape.data += wide(_band(120, 2600, -0.45)) * (0.12 + side * wave)[:, None]
            tape.data += wide(_band(2500, 9000)) * (0.25 * np.roll(wave, int(0.5 * SR)) ** 2)[:, None]
    elif key == "stream":
        tape.data += wide(_band(400, 3500, -0.4)) * 0.35
        def bubble():
            t = _time(rng.uniform(0.03, 0.09))
            f = rng.uniform(450, 1500)
            return np.sin(2 * np.pi * f * (t + 3 * t * t)) * np.sin(np.pi * t / t[-1])
        _drops(tape, rng, 700, bubble, (0.2, 0.9))
    elif key == "fire":
        tape.data += wide(_band(60, 600, -0.7)) * 0.4 * (0.6 + 0.4 * _wander(n, rng, 25))[:, None]
        def crack():
            t = _time(rng.uniform(0.004, 0.03))
            return rng.standard_normal(len(t)) * np.exp(-t * rng.uniform(150, 500))
        _drops(tape, rng, 260, crack, (0.2, 1.7))
    elif key == "birds":
        tape.data += wide(_band(300, 5000, -0.6)) * 0.05
        for _ in range(16):
            at, f, side = rng.uniform(0, 20), rng.uniform(2300, 4600), rng.uniform(-0.9, 0.9)
            for k in range(rng.integers(2, 7)):
                t = _time(rng.uniform(0.05, 0.14))
                sweep = f * (1 + rng.uniform(-0.25, 0.25) * t / t[-1] + 0.04 * np.sin(2 * np.pi * 40 * t))
                tape.add(at + k * 0.16, np.sin(2 * np.pi * np.cumsum(sweep) / SR) * np.maximum(0, np.sin(np.pi * t / t[-1])) ** 1.5, 0.3, side)
        tape.room(0.25)
    else:  # night
        tape.data += wide(_band(100, 900, -0.8)) * 0.1
        for f, side, period in ((4100, -0.6, 1.0), (4500, 0.5, 1.25), (3700, 0.1, 2.0)):
            for k in range(int(20 / period)):
                t = _time(0.42)
                chirp = np.sin(2 * np.pi * f * t) * (np.sin(2 * np.pi * 26 * t) > 0.1) * np.sin(np.pi * t / t[-1])
                tape.add(k * period, sosfilt(butter(1, 7000, fs=SR, output="sos"), chirp), 0.2, side)
    return tape.data


def _effect(key: str, rng) -> np.ndarray:
    def tape(seconds):
        return _Tape(seconds, False)
    def burst(seconds, lo, hi, decay):
        t = _time(seconds)
        return _noise(len(t), rng, _band(lo, hi)) * np.exp(-t * decay) * np.minimum(1, t / 0.001)
    if key == "ding":
        out = tape(3.2)
        for k, note in enumerate((76, 80, 83)):
            out.add(k * 0.14, _bell(hz(note)), 0.6, (k - 1) * 0.3)
        out.room(0.4)
    elif key == "bells":
        out = tape(5)
        for k, note in enumerate((79, 76, 72, 67)):
            out.add(k * 0.55, _bell(hz(note), 3.2, ((0.5, 0.5, 1), (1, 1, 1.3), (1.2, 0.4, 2), (2, 0.4, 2.2), (2.74, 0.25, 4))), 0.6, (k - 1.5) * 0.3)
        out.room(0.7)
    elif key in ("whoosh", "riser"):
        length = 1.2 if key == "whoosh" else 4.0
        out = tape(length + 1.0)
        t = _time(length)
        x = t / length
        rise = np.exp(-((x - 0.6) / 0.2) ** 2) if key == "whoosh" else x ** 2.2 * np.minimum(1, (1 - x) / 0.02)
        for lo, hi, centre in ((200, 700, 0.35), (700, 2200, 0.6), (2200, 7000, 0.85)):
            layer = _noise(len(t), rng, _band(lo, hi)) * rise * (np.exp(-((x - centre) / 0.35) ** 2) + 0.15)
            pan = np.linspace(-0.7, 0.7, len(t)) if key == "whoosh" else np.zeros(len(t))
            out.data[: len(t), 0] += layer * np.cos((pan + 1) * np.pi / 4)
            out.data[: len(t), 1] += layer * np.sin((pan + 1) * np.pi / 4)
        if key == "riser":
            out.add(0, np.sin(2 * np.pi * np.cumsum(110 * 2 ** (2 * x ** 1.5)) / SR) * rise, 0.7)
        out.room(0.4)
    elif key == "boom":
        out = tape(3.5)
        t = _time(2.6)
        out.add(0, np.sin(2 * np.pi * np.cumsum(38 + 70 * np.exp(-t * 14)) / SR) * np.exp(-t * 2.2) * np.minimum(1, t / 0.003), 1.0)
        out.add(0, burst(0.4, 80, 900, 14), 0.25)
        out.room(0.6)
    elif key == "thunder":
        out = tape(7)
        t = _time(6)
        rumble = _noise(len(t), rng, _band(35, 220, -0.6)) * (0.35 + 0.65 * _wander(len(t), rng, 22)) * np.exp(-t * 0.65) * np.minimum(1, t / 0.05)
        out.add(0.12, rumble, 1.0)
        for at in (0, 0.09, 0.22):
            out.add(at, burst(0.7, 150, 3500, 9), 0.3, rng.uniform(-0.5, 0.5))
        out.room(0.8)
    elif key == "applause":
        out = tape(5)
        for _ in range(1500):
            at = rng.uniform(0, 4.4)
            loud = min(1, at / 0.5) * min(1, (4.6 - at) / 1.6)
            t = _time(0.03)
            clap = rng.standard_normal(len(t)) * np.exp(-t * rng.uniform(140, 260))
            f = rng.uniform(900, 2300)
            out.add(at, sosfilt(butter(1, [f * 0.6, f * 1.7], "bandpass", fs=SR, output="sos"), clap), loud * rng.uniform(0.15, 0.6), rng.uniform(-0.9, 0.9))
        out.room(0.3, "room")
    elif key == "knock":
        out = tape(1.8)
        for k, at in enumerate((0, 0.24, 0.48)):
            t = _time(0.25)
            wood = sum(g * np.sin(2 * np.pi * f * t) * np.exp(-t * d) for f, g, d in ((165, 1, 28), (290, 0.6, 38), (520, 0.3, 60)))
            out.add(at, wood * np.minimum(1, t / 0.001), 0.9 - 0.1 * (k == 1))
            out.add(at, burst(0.03, 600, 3500, 160), 0.12)
        out.room(0.35, "room")
    elif key == "steps":
        out = tape(4)
        for k in range(6):
            for delay, gain in ((0, 1.0), (0.09, 0.5)):  # heel, then sole
                out.add(k * 0.58 + delay, burst(0.12, 90, 700 if delay == 0 else 2200, 45), gain * rng.uniform(0.8, 1), 0.2 if k % 2 else -0.2)
        out.room(0.3, "room")
    elif key == "clock":
        out = tape(6)
        for k in range(12):
            t = _time(0.05)
            f = 2300 if k % 2 else 1800
            out.add(k * 0.5, np.sin(2 * np.pi * f * t) * np.exp(-t * 130) + 0.5 * burst(0.05, 2000, 8000, 200), 0.7)
        out.room(0.2, "room")
    elif key == "page":
        out = tape(1.1)
        t = _time(0.75)
        x = t / t[-1]
        rustle = _noise(len(t), rng, _band(1200, 8000)) * (np.exp(-((x - 0.25) / 0.13) ** 2) + 0.8 * np.exp(-((x - 0.72) / 0.1) ** 2))
        out.add(0, rustle * (0.5 + 0.5 * _wander(len(t), rng, 40)), 0.6)
    else:  # heartbeat
        out = tape(5)
        t = _time(0.3)
        for k in range(5):
            for delay, gain in ((0, 1.0), (0.26, 0.7)):
                out.add(k * 0.95 + delay, np.sin(2 * np.pi * np.cumsum(42 + 40 * np.exp(-t * 30)) / SR) * np.exp(-t * 14) * np.minimum(1, t / 0.006), gain)
    data = out.data
    fade = int(0.15 * SR)
    data[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
    return data


@lru_cache(maxsize=12)
def render(key: str) -> np.ndarray:
    """The sound as stereo float32. Beds are matched in loudness, effects in peak level."""
    category = LIBRARY[key][1]
    rng = np.random.default_rng(sum(map(ord, key)))
    x = {"music": _music, "voices": _voices, "ambience": _ambience, "effects": _effect}[category](key, rng)
    peak = float(np.abs(x).max()) + 1e-9
    gain = 0.7 / peak
    if category != "effects":
        gain = min(0.85 / peak, 10 ** (-20 / 20) / (float(np.sqrt((x ** 2).mean())) + 1e-9))
    x = (x * gain).astype(np.float32)
    x.setflags(write=False)
    return x

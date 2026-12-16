"""Studio vocal effects: compressor, warmth (analogue-style saturation + body), 3-band EQ,
de-esser, reverb (room / plate / hall) and tempo-synced delay.

Every effect is controlled by one or two plain settings so the UI can stay simple:
    compressor 0..1, warmth 0..1, eq_low / eq_mid / eq_high in dB (-6..+6),
    reverb 0..1 + reverb_type, delay 0..1 + delay_time.
"""

from functools import lru_cache

import numpy as np
from scipy.signal import butter, fftconvolve, lfilter, sosfilt

from . import SR

# ---------- filters (RBJ biquads) ----------


def _peaking(fc: float, gain_db: float, q: float, sr: int) -> tuple[np.ndarray, np.ndarray]:
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * fc / sr
    alpha = np.sin(w0) / (2 * q)
    b = np.array([1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a])
    den = np.array([1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a])
    return b / den[0], den / den[0]


def _shelf(fc: float, gain_db: float, sr: int, high: bool) -> tuple[np.ndarray, np.ndarray]:
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * fc / sr
    cos, alpha = np.cos(w0), np.sin(w0) / 2 * np.sqrt(2)  # slope S = 1
    sq = 2 * np.sqrt(a) * alpha
    if high:
        b = [a * ((a + 1) + (a - 1) * cos + sq), -2 * a * ((a - 1) + (a + 1) * cos), a * ((a + 1) + (a - 1) * cos - sq)]
        d = [(a + 1) - (a - 1) * cos + sq, 2 * ((a - 1) - (a + 1) * cos), (a + 1) - (a - 1) * cos - sq]
    else:
        b = [a * ((a + 1) - (a - 1) * cos + sq), 2 * a * ((a - 1) - (a + 1) * cos), a * ((a + 1) - (a - 1) * cos - sq)]
        d = [(a + 1) + (a - 1) * cos + sq, -2 * ((a - 1) + (a + 1) * cos), (a + 1) + (a - 1) * cos - sq]
    b, d = np.array(b), np.array(d)
    return b / d[0], d / d[0]


def _apply(x: np.ndarray, ba: tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    return lfilter(ba[0], ba[1], x, axis=0)


# Band centres, shared with the UI's response curve.
EQ_LOW_HZ, EQ_MID_HZ, EQ_HIGH_HZ = 160.0, 3000.0, 10000.0


def tone_eq(x: np.ndarray, low_db: float, mid_db: float, high_db: float, sr: int = SR) -> np.ndarray:
    """A little less 'boxiness' at 300 Hz + the user's 3 bands."""
    y = _apply(x, _peaking(300, -1.5, 1.0, sr))
    if abs(low_db) > 0.05:
        y = _apply(y, _shelf(EQ_LOW_HZ, low_db, sr, high=False))
    if abs(mid_db) > 0.05:
        y = _apply(y, _peaking(EQ_MID_HZ, mid_db, 0.8, sr))
    if abs(high_db) > 0.05:
        y = _apply(y, _shelf(EQ_HIGH_HZ, high_db, sr, high=True))
    return y.astype(np.float32)


# ---------- dynamics ----------

def _level_db(x: np.ndarray) -> float:
    """Level of the sung parts (ignores silence)."""
    mono = x if x.ndim == 1 else x.mean(axis=1)
    hop = 2048
    frames = len(mono) // hop
    if frames < 1:
        return -120.0
    rms = np.sqrt(np.mean(mono[: frames * hop].reshape(frames, hop) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    loud = db[db > db.max() - 25]
    return float(loud.mean()) if loud.size else -120.0


def _envelope_db(x: np.ndarray, sr: int, attack: float, release: float, hop: int = 64) -> np.ndarray:
    """Peak envelope (dB) with separate attack / release, computed on short blocks then interpolated."""
    mono = np.abs(x if x.ndim == 1 else x.mean(axis=1))
    frames = int(np.ceil(len(mono) / hop))
    padded = np.pad(mono, (0, frames * hop - len(mono)))
    level = 20 * np.log10(padded.reshape(frames, hop).max(axis=1) + 1e-9)
    a_att = np.exp(-hop / (attack * sr))
    a_rel = np.exp(-hop / (release * sr))
    env = np.empty_like(level)
    e = level[0]
    for i, v in enumerate(level):  # ~700 blocks per second: cheap even for a whole song
        coeff = a_att if v > e else a_rel
        e = coeff * e + (1 - coeff) * v
        env[i] = e
    return np.interp(np.arange(len(mono)), np.arange(frames) * hop + hop / 2, env)


def _phrase_gain(x: np.ndarray, amount: float, sr: int, hop: int = 512) -> np.ndarray:
    """Per-sample gain that brings each phrase's loudness toward the song's typical sung level."""
    mono = x if x.ndim == 1 else x.mean(axis=1)
    frames = len(mono) // hop
    if frames < 8:
        return np.ones(len(mono), dtype=np.float32)
    db = 10 * np.log10(np.mean(mono[: frames * hop].reshape(frames, hop) ** 2, axis=1) + 1e-12)
    sung = db > db.max() - 32
    if sung.sum() < 4:
        return np.ones(len(mono), dtype=np.float32)
    target = float(np.median(db[sung]))
    win = np.hanning(2 * int(0.35 * sr / hop) + 1)  # about +-350 ms
    num = np.convolve(np.where(sung, db, 0.0), win, mode="same")
    den = np.convolve(sung.astype(float), win, mode="same")
    loudness = np.where(den > 1e-3, num / np.maximum(den, 1e-3), target)
    gain_db = np.clip((target - loudness) * 0.8 * amount, -10, 10)
    gain_db *= np.clip(den / den.max() * 3, 0, 1)  # fade out far from any singing: never lift pure silence
    centres = np.arange(frames) * hop + hop / 2
    return (10 ** (np.interp(np.arange(len(mono)), centres, gain_db) / 20)).astype(np.float32)


def compressor(x: np.ndarray, amount: float, sr: int = SR) -> np.ndarray:
    """amount 0..1: gentle levelling (ratio 1.5) up to a firm radio-style sound (ratio 6). Soft knee."""
    if amount <= 0.01:
        return x.astype(np.float32)
    stage = 10 ** ((-20 - _level_db(x)) / 20)  # gain staging: same behaviour at any recording level
    y = x * stage
    # 1) Leveller: evens out whole phrases. Offline, so it looks at each phrase as a whole
    #    (centred window) instead of reacting late at every onset -> no pumping.
    lg = _phrase_gain(y, amount, sr)
    y = y * (lg[:, None] if y.ndim == 2 else lg)
    # 2) Fast peak compressor with a soft knee.
    threshold = -14 - 14 * amount
    ratio = 1.5 + 4.5 * amount
    knee = 6.0
    env = _envelope_db(y, sr, attack=0.006, release=0.14)
    look = int(0.005 * sr)  # 5 ms look-ahead: the gain is already down when a consonant hits
    env = np.concatenate([env[look:], np.full(look, env[-1])])
    over = env - threshold
    slope = 1 - 1 / ratio
    gain_db = np.where(over <= -knee / 2, 0.0,
                       np.where(over >= knee / 2, -over * slope, -((over + knee / 2) ** 2) / (2 * knee) * slope))
    g = 10 ** (gain_db / 20)
    if y.ndim == 2:
        g = g[:, None]
    return (y * g / stage).astype(np.float32)


def deesser(x: np.ndarray, strength: float = 1.0, sr: int = SR) -> np.ndarray:
    """Turns down sharp 's'/'sh' sounds (5-10 kHz) only when they stick out."""
    if strength <= 0:
        return x
    hi = sosfilt(butter(2, 5200, "highpass", fs=sr, output="sos"), x, axis=0)
    env_hi = _envelope_db(hi, sr, attack=0.002, release=0.06)
    env_all = _envelope_db(x, sr, attack=0.002, release=0.06)
    excess = env_hi - (env_all - 4.0)  # sibilance: the top band nearly as loud as everything
    keep = 10 ** (-np.clip(excess * 1.2, 0, 9) * strength / 20)
    if x.ndim == 2:
        keep = keep[:, None]
    return (x - hi * (1 - keep)).astype(np.float32)


# ---------- warmth ----------

def warmth(x: np.ndarray, amount: float, sr: int = SR) -> np.ndarray:
    """Analogue-style warmth: asymmetric soft saturation (even harmonics, like tape / tubes),
    blended in parallel, plus low-mid body and slightly softened highs."""
    if amount <= 0.01:
        return x.astype(np.float32)
    peak = float(np.abs(x).max()) or 1.0
    u = x / peak
    drive = 1.5 + 5.0 * amount
    bias = 0.12 * amount
    sat = np.tanh(drive * (u + bias)) - np.tanh(drive * bias)
    sat *= np.sqrt(np.mean(u ** 2) / (np.mean(sat ** 2) + 1e-12))  # same loudness as the input
    sat = sosfilt(butter(1, 25, "highpass", fs=sr, output="sos"), sat, axis=0)  # remove the bias' DC
    blend = 0.6 * amount
    y = (u * (1 - blend) + sat * blend) * peak
    y = _apply(y, _peaking(220, 3.5 * amount, 0.9, sr))          # body / chest
    y = _apply(y, _shelf(9000, -2.5 * amount, sr, high=True))     # smoother, darker top
    return y.astype(np.float32)


# ---------- space ----------

REVERB_TYPES = {
    #        decay(s)  length(s)  predelay(s)  lowpass(Hz)  early reflections
    "room":  (0.14,    0.9,       0.006,       6500,        True),
    "plate": (0.34,    1.8,       0.018,       8000,        False),
    "hall":  (0.62,    3.2,       0.032,       4800,        True),
}


@lru_cache(maxsize=8)
def _impulse(kind: str, sr: int) -> tuple[np.ndarray, np.ndarray]:
    decay, length_s, predelay_s, lowpass, early = REVERB_TYPES[kind]
    rng = np.random.default_rng(7)
    length = int(length_s * sr)
    env = np.exp(-(np.arange(length) / sr) / decay)
    sos = butter(2, lowpass, "lowpass", fs=sr, output="sos")
    spread = 2.2 if kind == "hall" else 1.0
    irs = []
    for ch in range(2):
        ir = sosfilt(sos, rng.standard_normal(length)) * env
        if early:  # a few distinct early reflections give the sense of walls
            top = np.abs(ir).max()
            for k, (ms, g) in enumerate(((7, 0.5), (13, 0.38), (19, 0.3), (29, 0.22), (41, 0.16))):
                i = int((ms + 2.5 * ch) * spread * sr / 1000)
                if i < length:
                    ir[i] += g * (1 if (k + ch) % 2 else -1) * top * 3
        ir = np.concatenate([np.zeros(int(predelay_s * sr)), ir])
        irs.append((ir / np.sqrt((ir ** 2).sum())).astype(np.float32))
    return irs[0], irs[1]


def reverb(send: np.ndarray, amount: float, kind: str = "plate", sr: int = SR) -> np.ndarray:
    """Stereo reverb return for a mono send. The send is cleaned (no lows, no harsh highs) so the tail stays clear."""
    if amount <= 0.01:
        return np.zeros((len(send), 2), dtype=np.float32)
    s = sosfilt(butter(2, [220, 9000], "bandpass", fs=sr, output="sos"), send)
    left, right = _impulse(kind if kind in REVERB_TYPES else "plate", sr)
    wet = np.stack([fftconvolve(s, left)[: len(s)], fftconvolve(s, right)[: len(s)]], axis=1)
    return (wet * amount * 0.4).astype(np.float32)


DELAY_DIVISIONS = {"slap": None, "1/8": 0.5, "1/8.": 0.75, "1/4": 1.0}


def delay(send: np.ndarray, amount: float, division: str = "1/8", bpm: float | None = None,
          sr: int = SR) -> np.ndarray:
    """Tempo-synced ping-pong delay. Each repeat is darker and quieter (like analogue tape echo),
    and the echoes duck while the singer is singing so the words stay clear."""
    if amount <= 0.01:
        return np.zeros((len(send), 2), dtype=np.float32)
    beat = 60.0 / bpm if bpm and 40 <= bpm <= 240 else 0.6
    factor = DELAY_DIVISIONS.get(division, 0.5)
    slap = factor is None
    step = int((0.11 if slap else beat * factor) * sr)
    repeats = 2 if slap else 7
    feedback = 0.28 if slap else 0.32 + 0.22 * amount
    sos = butter(1, [280, 4200], "bandpass", fs=sr, output="sos")
    n = len(send)
    out = np.zeros((n, 2), dtype=np.float32)
    tap = send.astype(np.float32)
    gain = 1.0
    for k in range(1, repeats + 1):
        shift = step * k
        if shift >= n:
            break
        tap = sosfilt(sos, tap)
        if k > 1:
            gain *= feedback
        piece = tap[: n - shift] * gain
        if slap:
            out[shift:] += piece[:, None]
        else:
            out[shift:, (k - 1) % 2] += piece  # ping-pong left / right
    # Ducking: echoes step back while the voice is loud and bloom in the gaps.
    env = _envelope_db(send, sr, attack=0.01, release=0.3)
    duck = 1 - 0.65 * np.clip((env - (env.max() - 24)) / 24, 0, 1)
    return (out * duck[:, None] * amount * 0.55).astype(np.float32)


# ---------- the whole chain ----------

def vocal_chain(x: np.ndarray, s: dict, sr: int = SR) -> np.ndarray:
    """Order as on a console: low cut -> compressor -> warmth -> tone EQ -> de-esser."""
    y = sosfilt(butter(2, 80, "highpass", fs=sr, output="sos"), x, axis=0)
    y = compressor(y, float(s.get("compressor", 0.5)), sr)
    y = warmth(y, float(s.get("warmth", 0.3)), sr)
    y = tone_eq(y, float(s.get("eq_low", 0.0)), float(s.get("eq_mid", 1.5)), float(s.get("eq_high", 1.5)), sr)
    # More highs and more compression make 's' sounds stick out: de-ess accordingly.
    strength = 0.6 + 0.1 * max(0.0, float(s.get("eq_high", 1.5))) + 0.3 * float(s.get("compressor", 0.5))
    return deesser(y, strength, sr)

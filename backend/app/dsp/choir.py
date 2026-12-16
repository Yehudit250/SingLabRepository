"""Choir / doubling: the same voice, several times, at the same place.

Every copy gets its own small, slowly drifting detune, its own timing per phrase, a short delay and
its own position in the stereo field, so it sounds like several singers and not like an echo.
"""

import numpy as np

from . import SR
from .align import _phrases
from .pitch import psola_shift


def _jitter_phrases(x: np.ndarray, rng: np.random.Generator, max_ms: float, sr: int) -> np.ndarray:
    out = np.zeros_like(x)
    pad = int(0.02 * sr)
    for start, end in _phrases(x, sr):
        shift = int(rng.uniform(-max_ms, max_ms) / 1000 * sr)
        a, b = max(0, start - pad), min(len(x), end + pad)
        dst = max(0, a + shift)
        seg = x[a:b]
        stop = min(len(out), dst + len(seg))
        out[dst:stop] += seg[: stop - dst]
    return out


def render_choir(voice: np.ndarray, times: np.ndarray, f0: np.ndarray, voices: int,
                 sr: int = SR, seed: int = 11, spread: float = 0.85) -> list[tuple[np.ndarray, float]]:
    if voices <= 0:
        return []
    rng = np.random.default_rng(seed)
    pans = list(np.linspace(-spread, spread, voices)) if voices > 1 else [0.0]
    rng.shuffle(pans)
    out = []
    for i in range(voices):
        cents = rng.uniform(5, 13) * (1 if i % 2 else -1)
        drift = 4 * np.sin(2 * np.pi * times / rng.uniform(3, 7) + rng.uniform(0, 2 * np.pi))
        copy = psola_shift(voice, times, f0, (cents + drift) / 100, sr)
        copy = _jitter_phrases(copy, rng, 22, sr)
        delay = int(rng.uniform(0.008, 0.035) * sr)
        copy = np.concatenate([np.zeros(delay, dtype=np.float32), copy[:-delay]]) * rng.uniform(0.75, 1.0)
        out.append((copy.astype(np.float32), float(pans[i])))
    return out

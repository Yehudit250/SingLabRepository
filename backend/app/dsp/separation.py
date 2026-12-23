"""Backing-track creation: split a full song into accompaniment and vocals.

Plain signal processing, with no trained model and nothing to download. In a stereo song the lead singer is almost
always mixed to the exact middle, while guitars, keyboards and choirs are spread to the sides. So for every moment
and every pitch we ask how equal left and right are, and take out what is in the middle. Bass and the deepest drums
are also in the middle, but lower than any voice, so they stay.

A song without stereo has no "middle": there we fall back on what repeats (accompaniment) and what does not (singing),
which is much weaker.
"""

from pathlib import Path
from typing import Callable

import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import istft, stft

from . import SR, audio_io

N, HOP = 4096, 1024
CHUNK, MARGIN = 30 * SR, SR
CENTRE_FOCUS = 6  # higher: less damage to the music, more of the singer left in it
_f = np.fft.rfftfreq(N, 1 / SR)[:, None].astype(np.float32)
VOICE_BAND = np.clip((_f - 90) / 60, 0, 1) * np.clip((13000 - _f) / 3000, 0, 1)
WORDS_BAND = np.clip((_f - 200) / 60, 0, 1) * np.clip((4500 - _f) / 1000, 0, 1)
WORDS_BINS = int(np.flatnonzero(WORDS_BAND[:, 0])[-1]) + 1


def _repeating(v: np.ndarray, similar: int = 25) -> np.ndarray:
    """0..1 per cell: how much of it is unlike the similar moments around it."""
    columns = v[:700] / (np.linalg.norm(v[:700], axis=0) + 1e-9)
    alike = columns.T @ columns
    n, gap = v.shape[1], SR // HOP // 2
    background = np.empty_like(v)
    for j in range(n):
        row = alike[j]
        row[max(0, j - gap): j + gap + 1] = -1
        background[:, j] = np.median(v[:, np.argpartition(-row, min(similar, n - 1))[:similar]], axis=1)
    background = np.minimum(background, v)
    return (v - background) ** 2 / ((v - background) ** 2 + background ** 2 + 1e-12)


def _split(x: np.ndarray, stereo: bool) -> tuple[np.ndarray, np.ndarray]:
    """-> the singer (mono), and the same with the words brought out (only for finding where the singing is)."""
    spec = [stft(x[:, c], SR, nperseg=N, noverlap=N - HOP)[2].astype(np.complex64) for c in (0, 1)]
    middle = (spec[0] + spec[1]) / 2
    v = np.abs(middle)
    if stereo:
        equal = 2 * (spec[0] * np.conj(spec[1])).real / (np.abs(spec[0]) ** 2 + np.abs(spec[1]) ** 2 + 1e-12)
        mask = np.clip(equal, 0, 1) ** CENTRE_FOCUS
    else:
        mask = _repeating(v)
    # Drums are in the middle too: they are wide in pitch and short in time, a voice is the opposite.
    low = v[:WORDS_BINS]
    held, struck = median_filter(low, (1, 17)), median_filter(low, (17, 1))
    sung = np.zeros_like(v)
    sung[:WORDS_BINS] = held ** 2 / (held ** 2 + struck ** 2 + 1e-12)
    back = lambda m: istft(middle * m, SR, nperseg=N, noverlap=N - HOP)[1][: len(x)].astype(np.float32)
    return back(mask * VOICE_BAND), back(mask * sung * WORDS_BAND)


def is_stereo(x: np.ndarray) -> bool:
    return float((x[:, 0] - x[:, 1]).std()) > 0.03 * float(x.std())


def separate(path: Path, progress: Callable[[float], None]) -> dict:
    """Return {"backing": (n,2), "vocals": (n,2), "words": (n,), "stereo": bool} at SR."""
    mix = audio_io.load(path, mono=False)
    n = len(mix)
    if n < N:
        raise ValueError("song too short")
    stereo = is_stereo(mix)
    voice, words, weight = np.zeros(n, np.float32), np.zeros(n, np.float32), np.zeros(n, np.float32)
    for start in range(0, n, CHUNK):
        a, b = max(0, start - MARGIN), min(n, start + CHUNK + MARGIN)
        if b - a < N:
            continue
        ramp = np.ones(b - a, np.float32)
        edge = min(2 * MARGIN, b - a)
        if a > 0:
            ramp[:edge] = np.linspace(0, 1, edge, dtype=np.float32)
        if b < n:
            ramp[-edge:] *= np.linspace(1, 0, edge, dtype=np.float32)
        for whole, part in zip((voice, words), _split(mix[a:b], stereo)):
            whole[a: a + len(part)] += part * ramp[: len(part)]
        weight[a:b] += ramp
        progress(min(0.99, b / n))
    weight = np.maximum(weight, 1e-3)
    voice /= weight
    vocals = np.stack([voice, voice], axis=1)
    return {"backing": mix - vocals, "vocals": vocals, "words": words / weight, "stereo": stereo}

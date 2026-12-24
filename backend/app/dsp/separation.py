"""Backing-track creation: split a full song into accompaniment and vocals.

Plain signal processing, with no trained model and nothing to download. With the lead singer in the middle of the
stereo picture, L = music_left + singer and R = music_right + singer. Everything below follows from two facts:

1. L - R does not contain the singer at all. It is a clean view of the music, moment by moment and pitch by pitch.
2. Music repeats, words do not.

The steps, for every moment and every pitch:
- find where the singer really stands (often slightly off the middle) and straighten the picture around that point;
- rebuild the part of the middle that belongs to instruments at the sides, from L - R (`_lean`);
- what is left in the middle is the singer, plus bass, drums and centred instruments. Those are recognised by looking
  at the moments of the song where the music is most alike (`_background`), and stay;
- learn how the echo of the singer spreads and fades in this song, and take that out as well (`_echo`).

A song without stereo has no L - R: there only repetition and the pitch of the singer help, which is much weaker.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import numpy as np
from scipy.fft import irfft, rfft
from scipy.ndimage import gaussian_filter1d, median_filter, uniform_filter, uniform_filter1d
from scipy.optimize import nnls

from . import SR, audio_io

N, HOP = 4096, 1024
CHUNK, MARGIN = 1024, 24  # frames
TOP = int(16000 * N / SR)  # bins above this hold no audible singing
FREQ = np.arange(N // 2 + 1, dtype=np.float32) * SR / N
VOICE_BAND = np.clip((FREQ[:TOP] - 90) / 60, 0, 1) * np.clip((16000 - FREQ[:TOP]) / 2000, 0, 1)
WORDS_BAND = np.clip((FREQ[:TOP] - 200) / 60, 0, 1) * np.clip((4500 - FREQ[:TOP]) / 1000, 0, 1)
WINDOW = np.hanning(N + 1)[:-1].astype(np.float32)
SIMILAR = 16
TYPICAL = 0.5  # which of the similar moments counts as the music: lower takes out more of everything
SPREAD = 0.7  # how much of the unexplained side sound is assumed in the middle too; higher: more music and singer stay
ECHO_FORCE = 3  # how strongly the echo is taken out
ECHO_FLOOR = 0.05
DELAYS = (0, 1, 2, 4, 7, 11, 15, 20, 28, 36, 48, 64, 90)  # frames of 23 ms: up to two seconds of echo
SURE = 0.8  # clearness of the melody, relative to the clear parts, needed to rely on it
DETAIL = (61, 121)  # bins, frames: the neighbourhood within which loudness is compared
PEAK = 20  # limit on single cells, so that one loud chord does not decide
EPS = 1e-10
THREADS = max(1, min(4, (os.cpu_count() or 2) - 1))


def _spectrum(x: np.ndarray, a: int, b: int) -> np.ndarray:
    """Frames a..b of a signal that was padded by N on both sides -> (bins, frames)."""
    view = np.lib.stride_tricks.sliding_window_view(x[a * HOP: (b - 1) * HOP + N], N)[::HOP]
    return rfft(view * WINDOW, axis=1, workers=2).T.astype(np.complex64)


def is_stereo(x: np.ndarray) -> bool:
    return float((x[:, 0] - x[:, 1]).std()) > 0.03 * float(x.std())


def _position(left: np.ndarray, right: np.ndarray, frames: int) -> float:
    """Level of the singer in the left channel relative to the right one: the most common balance near the middle."""
    votes = np.zeros(161)
    lo, hi = int(300 * N / SR), int(4000 * N / SR)
    for a in np.linspace(0, max(0, frames - 64), 24).astype(int):
        b = min(frames, a + 64)
        l, r = _spectrum(left, a, b)[lo:hi], _spectrum(right, a, b)[lo:hi]
        cross = l * np.conj(r)
        balance = 20 * np.log10((np.abs(l) + EPS) / (np.abs(r) + EPS))
        ok = (np.abs(balance) < 4) & (cross.real > 0.95 * np.abs(cross))
        votes += np.histogram(balance[ok], bins=161, range=(-4, 4), weights=np.abs(cross[ok]) ** 0.5)[0]
    votes = gaussian_filter1d(votes, 4)
    return float(10 ** (np.linspace(-4, 4, 161)[np.argmax(votes)] / 20))


def _lean(mid: np.ndarray, side: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """-> the middle without what the sides explain, and the power that side sound may still have in it."""
    m2, s2 = np.abs(mid) ** 2, np.abs(side) ** 2
    trust = 1 / (m2 + s2 + EPS)  # moments between the sung notes say most about the instruments
    size = (3, 9)
    lean = uniform_filter(trust * (mid * np.conj(side)).real, size) / (uniform_filter(trust * s2, size) + EPS)
    lean = np.clip(lean, -1, 1)
    return mid - lean * side, SPREAD * uniform_filter(s2, (3, 3)) * (1 - lean ** 2)


def _background(middle: np.ndarray, looks: np.ndarray) -> np.ndarray:
    """Centred music: at every pitch, the level that stays the same whenever the music around is alike."""
    n = middle.shape[1]
    looks = looks - uniform_filter1d(looks, 400, axis=1)
    looks = np.concatenate([looks, np.roll(looks, 4, 1), np.roll(looks, -4, 1)])
    looks /= np.linalg.norm(looks, axis=0) + EPS
    gap, out = SR // HOP // 2, np.empty_like(middle)
    k = min(SIMILAR, max(1, n // 4))

    def block(a: int) -> None:
        alike = looks[:, a: a + 256].T @ looks
        for i, row in enumerate(alike):
            j = a + i
            row[max(0, j - gap): j + gap + 1] = -2
            best = np.argpartition(-row, k)[:k] if n > k else np.arange(n)
            out[:, j] = np.partition(middle[:, best], int(k * TYPICAL), axis=1)[:, int(k * TYPICAL)]

    with ThreadPoolExecutor(THREADS) as pool:
        list(pool.map(block, range(0, n, 256)))
    return out


def _pitch(voice: np.ndarray) -> np.ndarray:
    """0..1 per cell: does it belong to the overtones of one sung melody? (only needed without stereo)"""
    notes = 80 * 2 ** (np.arange(0, 42 * 4) / 48)
    voice = voice * (FREQ[: len(voice), None] > 220)  # the pitch is heard from the overtones, clear of the bass
    level = np.sqrt(voice / (uniform_filter1d(voice, 61, axis=0) + 1e-3 * voice.max() + EPS))
    score = np.zeros((len(notes), voice.shape[1]), np.float32)
    for k in range(1, 11):
        at = notes * k * N / SR
        between = notes * (k - 0.5) * N / SR
        score += 0.86 ** k * (level[np.round(at).astype(int)] - level[np.round(between).astype(int)])
    # Best path: a melody moves in small steps from frame to frame.
    n, m = score.shape[1], len(notes)
    step = -0.06 * np.minimum(np.abs(np.arange(m)[:, None] - np.arange(m)), 30).astype(np.float32)
    total, back = score[:, 0].copy(), np.zeros((m, n), np.int16)
    for t in range(1, n):
        reach = total[None, :] + step
        back[:, t] = reach.argmax(1)
        total = reach[np.arange(m), back[:, t]] + score[:, t]
    path = np.empty(n, int)
    path[-1] = total.argmax()
    for t in range(n - 1, 0, -1):
        path[t - 1] = back[path[t], t]
    f0 = notes[path][None, :]
    f = FREQ[: len(voice), None]
    away = np.abs(f - np.maximum(1, np.round(f / f0)) * f0)
    width = 18 + 0.012 * f
    clear = uniform_filter1d(score[path, np.arange(n)], 9)
    unsure = np.clip(2 - clear / (SURE * np.percentile(clear, 75) + EPS), 0, 1)
    return np.maximum(np.clip(2 - away / width, 0, 1), unsure)


def _echo(voice: np.ndarray, rest: np.ndarray) -> np.ndarray:
    """Power of the singer's echo inside `rest` (both are powers).

    How much comes back after how long is measured from the song itself, per band, so it covers halls as well as
    distinct repeats (delay) and doubled voices."""
    t = np.arange(voice.shape[1])
    out = np.empty_like(rest)
    edges = np.unique(np.minimum(TOP, (np.array([0, 300, 600, 1000, 1600, 2500, 4000, 5500, 7500, 10000, 13000, 16000]) * N / SR).astype(int)))
    # Compare only fine detail (overtones of the singer), so music that is merely loud together with them is ignored.
    detail = lambda p: p - uniform_filter(p, DETAIL)

    def band(lo: int, hi: int) -> None:
        sung, target = voice[lo:hi], rest[lo:hi]
        total = np.cumsum(np.pad(sung, ((0, 0), (1, 0))), axis=1, dtype=np.float64)
        scale = 1 / (uniform_filter(target + sung * 0.1, DETAIL) + EPS)
        tails, columns = [], []
        for first, last in zip(DELAYS, DELAYS[1:]):  # mean power of the voice `first` to `last` frames ago
            ends, starts = np.maximum(t - first + 1, 0), np.maximum(t - last + 1, 0)
            tails.append(((total[:, ends] - total[:, starts]) / (last - first)).astype(np.float32))
            columns.append((detail(tails[-1]) * scale)[:, ::5].ravel())
        goal = np.clip(detail(target) * scale, -PEAK, PEAK)[:, ::5].ravel()
        table = np.stack(columns)
        gram = (table @ table.T).astype(float)
        steadier = (1e-4 * np.trace(gram) / len(gram) + 1e-9) * np.eye(len(gram))
        amount = nnls(gram + steadier, (table @ goal).astype(float))[0]
        out[lo:hi] = sum(np.float32(a) * tail for a, tail in zip(amount, tails))

    with ThreadPoolExecutor(min(2, THREADS)) as pool:
        list(pool.map(band, edges[:-1], edges[1:]))
    return out


def separate(path: Path, progress: Callable[[float], None]) -> dict:
    """Return {"backing": (n,2), "vocals": (n,2), "words": (n,), "stereo": bool} at SR."""
    mix = audio_io.load(path, mono=False)
    n = len(mix)
    if n < N:
        raise ValueError("song too short")
    stereo = is_stereo(mix)
    frames = (n + N) // HOP + 1
    left, right = (np.pad(mix[:, c], (N, N + HOP)) for c in (0, 1))
    tilt = _position(left, right, frames) ** 0.5 if stereo else 1.0
    chunks = [(a, min(frames, a + CHUNK)) for a in range(0, frames, CHUNK)]

    dry = np.ones((TOP, frames), np.float32)  # share of the side sound that is music and not echo of the singer

    def look(a: int, b: int):
        """Middle and side of frames a..b, seen from where the singer stands."""
        a0, b0 = max(0, a - MARGIN), min(frames, b + MARGIN)
        l, r = _spectrum(left, a0, b0)[:TOP] / tilt, _spectrum(right, a0, b0)[:TOP] * tilt
        mid, side = (l + r) / 2, (l - r) / 2
        core, spill = _lean(mid, side * clean[:, a0:b0]) if stereo else (mid, np.zeros(mid.shape, np.float32))
        cut = np.s_[:, a - a0: a - a0 + b - a]
        return mid[cut], side[cut], core[cut], spill[cut]

    clean = dry

    # First listen: what is in the middle, and what the music around it looks like.
    core, spill, sides = (np.empty((TOP, frames), np.float32) for _ in range(3))
    bands = np.unique(np.geomspace(4, TOP, 90).astype(int))
    looks = np.empty((len(bands) - 1 + 12, frames), np.float32)
    for i, (a, b) in enumerate(chunks):
        mid, side, c, s = look(a, b)
        core[:, a:b], spill[:, a:b], sides[:, a:b] = np.abs(c), s, np.abs(side) ** 2
        seen = np.abs(side) if stereo else np.abs(mid)
        looks[:-12, a:b] = np.log(np.add.reduceat(seen, bands[:-1], axis=0) + 1e-3)
        looks[-12:, a:b] = np.log(np.abs(mid[1:13]) + 1e-3)  # below any voice: bass and kick drum
        progress(0.3 * (i + 1) / len(chunks))

    steady = _background(core, looks)
    progress(0.6)
    power = core ** 2 + EPS
    melody = 1.0 if stereo else _pitch(np.maximum(power - steady ** 2, 0))
    for again in (True, False):  # the echo hides at the sides; without it the middle is seen more clearly
        gain = np.clip(1 - (spill + steady ** 2) / power, 0, 1) * VOICE_BAND[:, None] * melody
        if not stereo:
            break
        dry = 1 - ECHO_FORCE * _echo(power * gain ** 2, sides) / (uniform_filter(sides, (3, 3)) + EPS)
        dry = np.clip(dry, ECHO_FLOOR, 1)
        if again:
            clean = dry
            for a, b in chunks:
                _, _, c, spill[:, a:b] = look(a, b)
                power[:, a:b] = np.abs(c) ** 2 + EPS
    progress(0.75)

    # Drums are in the middle too: they are wide in pitch and short in time, a voice is the opposite.
    held, struck = median_filter(core[:430], (1, 17)), median_filter(core[:430], (17, 1))
    sung = np.zeros((TOP, frames), np.float32)
    sung[:430] = held ** 2 / (held ** 2 + struck ** 2 + EPS)
    sung *= WORDS_BAND[:, None]

    out = np.zeros((len(left), 3), np.float32)  # taken from the left, taken from the right, words
    weight = np.zeros(len(left), np.float32)
    for i, (a, b) in enumerate(chunks):
        mid, side, c, s = look(a, b)
        singer = c * gain[:, a:b]
        lost_side = side * (1 - dry[:, a:b]) * VOICE_BAND[:, None] if stereo else np.zeros_like(side)
        full = np.zeros((3, N // 2 + 1, b - a), np.complex64)
        full[0, :TOP] = (singer + lost_side) * tilt
        full[1, :TOP] = (singer - lost_side) / tilt
        full[2, :TOP] = singer * sung[:, a:b]
        blocks = irfft(full, N, axis=1, workers=2) * WINDOW[None, :, None]
        for t in range(b - a):
            at = (a + t) * HOP
            out[at: at + N] += blocks[:, :, t].T
            weight[at: at + N] += WINDOW ** 2
        progress(0.75 + 0.24 * (i + 1) / len(chunks))
    out = (out / np.maximum(weight, 1e-3)[:, None])[N: N + n]
    return {"backing": mix - out[:, :2], "vocals": out[:, :2].copy(), "words": out[:, 2].copy(), "stereo": stereo}

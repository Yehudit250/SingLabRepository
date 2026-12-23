"""Pitch tracking (YIN), key/chord-aware correction planning, and formant-preserving
pitch shifting (TD-PSOLA). Classic correction first, as decided in the spec."""

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d
from scipy.signal import resample_poly

from . import SR
from .analysis import chord_at

TRACK_SR = 16000
HOP_S = 0.01


def _midi(f: np.ndarray) -> np.ndarray:
    return 69 + 12 * np.log2(np.maximum(f, 1e-6) / 440.0)


def track_pitch(x: np.ndarray, sr: int = SR, fmin: float = 70, fmax: float = 1000,
                threshold: float = 0.15) -> tuple[np.ndarray, np.ndarray]:
    """YIN. Returns (times[s], f0[Hz], 0 where unvoiced)."""
    assert sr == SR
    xs = resample_poly(x, 160, 441).astype(np.float64)  # 44100 -> 16000
    W = 512
    tau_max = int(TRACK_SR / fmin)
    tau_min = int(TRACK_SR / fmax)
    L = W + tau_max
    hop = int(TRACK_SR * HOP_S)
    if len(xs) < L:
        xs = np.pad(xs, (0, L - len(xs)))
    frames = np.lib.stride_tricks.sliding_window_view(xs, L)[::hop]
    n_fft = 1 << int(np.ceil(np.log2(L + W)))
    rms = np.sqrt((frames[:, :W] ** 2).mean(axis=1))
    gate = max(float(rms.max()) * 10 ** (-40 / 20), 1e-4)
    f0 = np.zeros(len(frames))
    taus = np.arange(tau_max + 1)
    for c in range(0, len(frames), 1024):
        F = frames[c: c + 1024]
        A = np.fft.rfft(F[:, :W], n_fft)
        B = np.fft.rfft(F, n_fft)
        r = np.fft.irfft(np.conj(A) * B, n_fft)[:, : tau_max + 1]
        cs = np.concatenate([np.zeros((len(F), 1)), np.cumsum(F ** 2, axis=1)], axis=1)
        e0 = cs[:, W:W + 1]
        e = cs[:, taus + W] - cs[:, taus]
        d = np.maximum(e0 + e - 2 * r, 0)
        d[:, 0] = 0
        cum = np.cumsum(d[:, 1:], axis=1)
        cmnd = np.ones_like(d)
        cmnd[:, 1:] = d[:, 1:] * taus[1:] / np.maximum(cum, 1e-12)
        for i in range(len(F)):
            if rms[c + i] < gate:
                continue
            row = cmnd[i]
            below = np.nonzero(row[tau_min:] < threshold)[0]
            if len(below):
                t = below[0] + tau_min
                while t + 1 <= tau_max and row[t + 1] < row[t]:
                    t += 1
            else:
                t = int(np.argmin(row[tau_min:]) + tau_min)
                if row[t] > 0.3:
                    continue
            if 0 < t < tau_max:  # parabolic interpolation
                a, b, cc = row[t - 1], row[t], row[t + 1]
                denom = a - 2 * b + cc
                t = t + (0.5 * (a - cc) / denom if abs(denom) > 1e-12 else 0)
            f0[c + i] = TRACK_SR / t
    # Clean up: median smoothing on voiced runs, octave-jump fixing, drop tiny islands.
    voiced = f0 > 0
    if voiced.any():
        med = median_filter(np.where(voiced, f0, 0), size=5)
        safe = np.where(voiced, f0, 1.0)
        for factor in (2.0, 0.5):
            jump = voiced & (med > 0) & (np.abs(np.log2(safe * factor / np.maximum(med, 1e-6))) < 0.1)
            f0[jump] *= factor
        # Longer slips to the octave below / above: compare with the notes around (0.6 s of singing). Shifting a
        # voice whose pitch was taken an octave too low makes it sound deep and rough.
        around = median_filter(f0[voiced], size=61, mode="nearest")
        octaves = np.log2(f0[voiced] / around)
        slip = np.abs(np.abs(octaves) - 1) < 0.12
        f0[voiced] = np.where(slip, f0[voiced] * 2.0 ** -np.sign(octaves), f0[voiced])
    voiced = f0 > 0
    edges = np.diff(np.concatenate([[0], voiced.astype(int), [0]]))
    for s, e in zip(np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]):
        if e - s < 4:
            f0[s:e] = 0
    times = np.arange(len(f0)) * HOP_S + (W / 2) / TRACK_SR
    return times, f0


def _voiced_runs(voiced: np.ndarray) -> list[tuple[int, int]]:
    edges = np.diff(np.concatenate([[0], voiced.astype(int), [0]]))
    return list(zip(np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]))


def plan_correction(times: np.ndarray, f0: np.ndarray, analysis: dict, strength: float, speed: float) -> dict:
    """Decide per-frame pitch shift (semitones). Keeps vibrato: only the slow pitch component is corrected.

    Targets are notes of the detected key, preferring tones of the chord playing at that moment.
    """
    key = analysis["key"]
    chords = analysis["chords"]
    scale = set(key["scale"])
    voiced = f0 > 0
    # Measured against the song's own tuning: a backing 30 cents above A=440 needs a voice 30 cents above it too.
    midi = np.where(voiced, _midi(f0) - key.get("tuning", 0.0), 0.0)
    slow = np.zeros_like(midi)
    target = np.zeros_like(midi)
    for s, e in _voiced_runs(voiced):
        slow[s:e] = uniform_filter1d(midi[s:e], size=min(15, e - s), mode="nearest")
    current_note = None
    for i in np.nonzero(voiced)[0]:
        p = slow[i]
        chord = chord_at(chords, float(times[i]))
        tones = set(chord["tones"]) if chord else set()
        base = int(np.floor(p))
        candidates = [m for m in range(base - 2, base + 3) if m % 12 in scale or m % 12 in tones]
        best = min(candidates, key=lambda m: abs(m - p))
        chord_cands = [m for m in candidates if m % 12 in tones]
        if chord_cands:
            cbest = min(chord_cands, key=lambda m: abs(m - p))
            if abs(cbest - p) < abs(best - p) + 0.2:
                best = cbest
        # Hysteresis: keep the current note unless the singer clearly moved.
        if i > 0 and voiced[i - 1] and current_note is not None and abs(p - current_note) < 0.65:
            best = current_note
        current_note = best
        target[i] = best
    deviation = np.where(voiced, target - slow, 0.0)
    correction = deviation * strength
    # Retune speed: smoothing window 20 ms (fast, robotic) .. 160 ms (slow, natural).
    size = max(1, int(round((0.16 - 0.14 * speed) / HOP_S)))
    correction = uniform_filter1d(correction, size=size, mode="nearest")
    correction[~voiced] = 0.0
    cents_before = np.abs(midi - target)[voiced] * 100
    cents_after = np.abs(midi + correction - target)[voiced] * 100
    signed = (slow - target)[voiced] * 100
    notes_total, notes_off_before, notes_off_after = 0, 0, 0
    for s, e in _voiced_runs(voiced):
        if e - s < 8:
            continue
        notes_total += 1
        if np.median(np.abs(slow[s:e] - target[s:e])) > 0.3:
            notes_off_before += 1
        if np.median(np.abs(slow[s:e] + correction[s:e] - target[s:e])) > 0.3:
            notes_off_after += 1
    return {
        "shift": correction,
        "target": target,
        "voiced": voiced,
        "stats": {
            "avg_cents_off_before": round(float(np.mean(cents_before)), 1) if cents_before.size else None,
            "avg_cents_off_after": round(float(np.mean(cents_after)), 1) if cents_after.size else None,
            "tendency_cents": round(float(np.mean(signed)), 1) if signed.size else None,  # <0 flat, >0 sharp
            "phrases": notes_total,
            "phrases_off_before": notes_off_before,
            "phrases_off_after": notes_off_after,
            "voiced_ratio": round(float(voiced.mean()), 3),
        },
    }


_windows: dict[int, np.ndarray] = {}


def _hann(half: int) -> np.ndarray:
    w = _windows.get(half)
    if w is None:
        w = np.hanning(2 * half + 1).astype(np.float32)
        _windows[half] = w
    return w


def psola_shift(x: np.ndarray, times: np.ndarray, f0: np.ndarray, shift: np.ndarray, sr: int = SR,
                formant: float = 1.0) -> np.ndarray:
    """Time-varying pitch shift by TD-PSOLA. Preserves duration and formants (voice timbre).

    formant: below 1 sounds like a bigger person, above 1 like a smaller one.
    """
    n = len(x)
    if n == 0:
        return x
    frame_idx = lambda t: min(len(f0) - 1, max(0, int(round((t / sr - times[0]) / HOP_S))))
    unvoiced_period = sr * 0.01
    # Analysis marks: one per pitch period, snapped to local signal peaks for phase consistency.
    marks, periods = [], []
    t = 0.0
    while t < n:
        fi = frame_idx(t)
        P = sr / f0[fi] if f0[fi] > 0 else unvoiced_period
        ti = int(t)
        if f0[fi] > 0:
            r = int(P * 0.2)
            lo, hi = max(0, ti - r), min(n, ti + r + 1)
            if hi > lo:
                ti = lo + int(np.argmax(x[lo:hi]))
        if marks and ti <= marks[-1]:
            ti = marks[-1] + 1
        marks.append(ti)
        periods.append(P)
        t = ti + P
    marks_arr = np.array(marks)
    y = np.zeros(n + 4096, dtype=np.float64)
    w = np.zeros(n + 4096, dtype=np.float64)
    ts = 0.0
    while ts < n:
        k = int(np.searchsorted(marks_arr, ts))
        if k >= len(marks_arr) or (k > 0 and ts - marks_arr[k - 1] < marks_arr[k] - ts):
            k -= 1
        k = max(k, 0)
        mk, P = marks_arr[k], periods[k]
        fi = frame_idx(ts)
        ratio = 2 ** (shift[fi] / 12) if f0[fi] > 0 else 1.0
        half = int(P)
        win = _hann(half)
        a0, a1 = mk - half, mk + half + 1
        grain = np.zeros(2 * half + 1)
        s0, s1 = max(0, a0), min(n, a1)
        if formant == 1.0:
            grain[s0 - a0: s1 - a0] = x[s0:s1]
        else:  # read the same pulse slower or faster: moves the resonances and not the pitch
            at = np.arange(-half, half + 1) * formant + mk
            lo, hi = max(0, int(at[0])), min(n, int(at[-1]) + 2)
            if hi - lo > 1:
                grain = np.interp(at, np.arange(lo, hi), x[lo:hi], left=0.0, right=0.0)
        center = int(round(ts))
        o0 = center - half
        g0 = max(0, -o0)
        o0 = max(0, o0)
        o1 = min(len(y), center + half + 1)
        if o1 > o0:
            seg = slice(g0, g0 + (o1 - o0))
            y[o0:o1] += grain[seg] * win[seg]
            w[o0:o1] += win[seg]
        ts += P / ratio
    y = np.where(w > 1e-3, y / np.maximum(w, 1e-3), 0.0)[:n]
    return y.astype(np.float32)

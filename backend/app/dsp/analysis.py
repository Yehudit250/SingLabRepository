"""Key, chord and tempo detection from the backing track (SingLab's own component)."""

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import resample_poly

from . import SR

NOTE_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MAJOR_SCALE = [0, 2, 4, 5, 7, 9, 11]
MINOR_SCALE = [0, 2, 3, 5, 7, 8, 10]  # natural minor
# Krumhansl-Kessler key profiles
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

ANALYSIS_SR = 22050


def _stft_mag(x: np.ndarray, n_fft: int, hop: int) -> np.ndarray:
    """Magnitude spectrogram, shape (frames, bins). Computed in chunks to bound memory."""
    if len(x) < n_fft:
        x = np.pad(x, (0, n_fft - len(x)))
    window = np.hanning(n_fft).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, n_fft)[::hop]
    out = []
    for start in range(0, len(frames), 512):
        out.append(np.abs(np.fft.rfft(frames[start:start + 512] * window, axis=1)).astype(np.float32))
    return np.concatenate(out, axis=0)


def chromagram(x: np.ndarray, sr: int, n_fft: int = 4096, hop: int = 2048) -> tuple[np.ndarray, np.ndarray, float]:
    """Return (chroma[frames, 12], frame_energy[frames], frame_duration)."""
    mag = _stft_mag(x, n_fft, hop)
    freqs = np.fft.rfftfreq(n_fft, 1 / sr)
    valid = (freqs >= 55) & (freqs <= 4200)
    pcs = (np.round(12 * np.log2(freqs[valid] / 440.0) + 69).astype(int)) % 12
    mapping = np.zeros((valid.sum(), 12), dtype=np.float32)
    mapping[np.arange(len(pcs)), pcs] = 1.0
    spec = np.log1p(100 * mag[:, valid])
    chroma = spec @ mapping
    energy = (mag ** 2).mean(axis=1)
    return chroma, energy, hop / sr


def _scale(root: int, mode: str) -> list[int]:
    return [(root + step) % 12 for step in (MAJOR_SCALE if mode == "major" else MINOR_SCALE)]


def detect_key(chroma: np.ndarray, energy: np.ndarray) -> dict:
    weights = energy / (energy.max() + 1e-12)
    profile = (chroma * weights[:, None]).sum(axis=0)
    scores = []
    for mode, template in (("major", MAJOR_PROFILE), ("minor", MINOR_PROFILE)):
        for root in range(12):
            scores.append((float(np.corrcoef(profile, np.roll(template, root))[0, 1]), root, mode))
    scores.sort(reverse=True)
    best, second = scores[0], scores[1]
    return {
        "root": best[1],
        "mode": best[2],
        "name": f"{NOTE_NAMES[best[1]]} {'major' if best[2] == 'major' else 'minor'}",
        "scale": _scale(best[1], best[2]),
        "confidence": round(max(0.0, min(1.0, (best[0] - second[0]) * 5 + best[0] * 0.5)), 2),
    }


def _chord_templates() -> tuple[np.ndarray, list[tuple[int, str]]]:
    templates, labels = [], []
    for quality, intervals in (("maj", (0, 4, 7)), ("min", (0, 3, 7))):
        for root in range(12):
            t = np.zeros(12)
            t[[(root + i) % 12 for i in intervals]] = 1.0
            templates.append(t / np.linalg.norm(t))
            labels.append((root, quality))
    return np.array(templates), labels


def chord_tones(root: int, quality: str) -> list[int]:
    third = 4 if quality == "maj" else 3
    return [root % 12, (root + third) % 12, (root + 7) % 12]


def detect_chords(chroma: np.ndarray, energy: np.ndarray, frame_dur: float, key: dict) -> list[dict]:
    smoothed = uniform_filter1d(chroma, size=5, axis=0)
    norm = smoothed - smoothed.mean(axis=1, keepdims=True)
    norm /= np.linalg.norm(norm, axis=1, keepdims=True) + 1e-9
    templates, labels = _chord_templates()
    centered = templates - templates.mean(axis=1, keepdims=True)
    centered /= np.linalg.norm(centered, axis=1, keepdims=True)
    scores = norm @ centered.T
    # Prefer chords that belong to the detected key.
    scale = set(key["scale"])
    bonus = np.array([0.06 if all(pc in scale for pc in chord_tones(r, q)) else 0.0 for r, q in labels])
    choice = np.argmax(scores + bonus, axis=1)
    silent = energy < energy.max() * 1e-4
    choice[silent] = -1
    # Mode filter to remove flicker.
    half = 4
    filtered = choice.copy()
    for i in range(len(choice)):
        window = choice[max(0, i - half): i + half + 1]
        values, counts = np.unique(window, return_counts=True)
        filtered[i] = values[np.argmax(counts)]
    segments: list[dict] = []
    for i, c in enumerate(filtered):
        start = i * frame_dur
        if segments and segments[-1]["_id"] == c:
            segments[-1]["end"] = start + frame_dur
        else:
            segments.append({"_id": int(c), "start": start, "end": start + frame_dur})
    # Absorb very short segments into their predecessor.
    merged: list[dict] = []
    for seg in segments:
        if merged and (seg["end"] - seg["start"] < 0.4 or merged[-1]["_id"] == seg["_id"]):
            merged[-1]["end"] = seg["end"]
        else:
            merged.append(seg)
    result = []
    for seg in merged:
        if seg["_id"] < 0:
            result.append({"start": round(seg["start"], 3), "end": round(seg["end"], 3), "name": "N",
                           "root": None, "quality": None, "tones": []})
            continue
        root, quality = labels[seg["_id"]]
        result.append({"start": round(seg["start"], 3), "end": round(seg["end"], 3),
                       "name": NOTE_NAMES[root] + ("m" if quality == "min" else ""),
                       "root": root, "quality": quality, "tones": chord_tones(root, quality)})
    return result


def _dp_beats(env: np.ndarray, period: float, tightness: float = 100.0) -> np.ndarray:
    """Dynamic-programming beat tracker (Ellis 2007): every beat is placed individually,
    so small tempo errors and live tempo drift never accumulate."""
    n = len(env)
    score = env.copy()
    back = np.full(n, -1)
    lo, hi = int(round(period / 2)), int(round(period * 2))
    offsets = np.arange(lo, hi + 1)
    penalty = -tightness * np.log(offsets / period) ** 2
    for t in range(lo, n):
        prev = t - offsets
        ok = prev >= 0
        cand = score[prev[ok]] + penalty[ok]
        k = int(np.argmax(cand))
        score[t] = env[t] + cand[k]
        back[t] = prev[ok][k]
    # Start from the best-scoring frame among the last beat period.
    tail = np.arange(max(0, n - int(period)), n)
    t = int(tail[np.argmax(score[tail])])
    beats = []
    while t >= 0:
        beats.append(t)
        t = back[t]
    return np.array(beats[::-1])


def detect_tempo(x: np.ndarray, sr: int) -> dict:
    hop, n_fft = 256, 1024
    mag = _stft_mag(x, n_fft, hop)
    flux = np.maximum(np.diff(np.log1p(mag), axis=0), 0).sum(axis=1)
    flux = flux - uniform_filter1d(flux, 32)
    flux = np.maximum(flux, 0)
    fps = sr / hop
    if len(flux) < fps * 4:
        return {"bpm": None, "beats": [], "confidence": 0.0}
    ac = np.correlate(flux, flux, mode="full")[len(flux) - 1:]
    lags = np.arange(len(ac))
    bpm_of_lag = 60 * fps / np.maximum(lags, 1)
    valid = (bpm_of_lag >= 60) & (bpm_of_lag <= 190)
    prior = np.exp(-0.5 * (np.log2(np.maximum(bpm_of_lag, 1) / 115) / 0.9) ** 2)
    score = np.where(valid, ac * prior, 0)
    lag = int(np.argmax(score))
    # Sub-frame period by parabolic interpolation of the autocorrelation peak.
    period = float(lag)
    if 0 < lag < len(ac) - 1:
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        denom = a - 2 * b + c
        if abs(denom) > 1e-12:
            period = lag + 0.5 * (a - c) / denom
    env = flux / (flux.std() + 1e-9)
    beat_frames = _dp_beats(env, period)
    # A frame reacts to a transient around the centre of its window: shift by hop + n_fft/2.
    beats = ((beat_frames + 1) / fps + (n_fft / 2) / sr).round(3)
    if len(beats) > 2:
        period = float(np.median(np.diff(beat_frames)))
        bpm = 60 * len(beats[1:]) / float(beats[-1] - beats[0])
    else:
        bpm = 60 * fps / period
    confidence = float(score[lag] / (ac[0] + 1e-9))
    return {"bpm": round(float(bpm), 1), "beats": [float(b) for b in beats], "confidence": round(min(1.0, confidence * 2), 2)}


def _resolve_relative(key: dict, chords: list[dict]) -> dict:
    """Major and its relative minor share a scale; decide by which tonic chord sounds longer."""
    root, mode = key["root"], key["mode"]
    rel_root, rel_mode = ((root + 9) % 12, "minor") if mode == "major" else ((root + 3) % 12, "major")
    def held(r, m):
        q = "maj" if m == "major" else "min"
        return sum(c["end"] - c["start"] for c in chords if c["root"] == r and c["quality"] == q)
    first = next((c for c in chords if c["root"] is not None), None)
    last = next((c for c in reversed(chords) if c["root"] is not None), None)
    def score(r, m):
        q = "maj" if m == "major" else "min"
        bonus = sum(2.0 for c in (first, last) if c and c["root"] == r and c["quality"] == q)
        return held(r, m) + bonus
    if score(rel_root, rel_mode) > score(root, mode) * 1.15:
        return {**key, "root": rel_root, "mode": rel_mode,
                "name": f"{NOTE_NAMES[rel_root]} {rel_mode}", "scale": _scale(rel_root, rel_mode)}
    return key


def analyze_backing(backing_mono: np.ndarray, sr: int = SR) -> dict:
    x = resample_poly(backing_mono, ANALYSIS_SR, sr).astype(np.float32) if sr != ANALYSIS_SR else backing_mono
    chroma, energy, frame_dur = chromagram(x, ANALYSIS_SR)
    key = detect_key(chroma, energy)
    chords = detect_chords(chroma, energy, frame_dur, key)
    key = _resolve_relative(key, chords)
    tempo = detect_tempo(x, ANALYSIS_SR)
    return {"key": key, "chords": chords, "tempo": tempo, "duration": round(len(backing_mono) / sr, 2)}


def chord_at(chords: list[dict], t: float) -> dict | None:
    for chord in chords:
        if chord["start"] <= t < chord["end"]:
            return chord if chord["root"] is not None else None
    return None

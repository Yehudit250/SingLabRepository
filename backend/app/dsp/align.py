"""Timing: latency compensation and gentle phrase alignment to the beat grid."""

import numpy as np
from scipy.signal import butter, resample_poly, sosfiltfilt

from . import SR
from .quality import frame_rms_db

CORR_SR = 8000


def _band(x: np.ndarray) -> np.ndarray:
    y = resample_poly(x, CORR_SR // 100, SR // 100).astype(np.float32)
    sos = butter(4, [150, 3000], "bandpass", fs=CORR_SR, output="sos")
    return sosfiltfilt(sos, y)


def find_offset(recording: np.ndarray, backing: np.ndarray, hint_ms: float) -> dict:
    """Locate where backing sample 0 sits inside the recording.

    The browser tells us roughly where (hint_ms: backing start + estimated round-trip latency).
    If the backing leaked into the mic we can measure it exactly by cross-correlation.
    """
    hint = int(hint_ms * CORR_SR / 1000)
    rec = _band(recording)
    ref = _band(backing)[: CORR_SR * 30]
    if np.abs(ref).max() < 1e-5 or len(rec) < CORR_SR:
        return {"offset_ms": hint_ms, "method": "browser", "confidence": 0.0}
    # GCC-PHAT: whitened cross-correlation, sharp even when the voice is much louder than the bleed.
    size = 1 << int(np.ceil(np.log2(len(rec) + len(ref))))
    G = np.fft.rfft(rec, size) * np.conj(np.fft.rfft(ref, size))
    cc = np.fft.irfft(G / (np.abs(G) + 1e-9), size)
    lo = max(0, hint - int(0.15 * CORR_SR))
    hi = min(len(cc) // 2, hint + int(0.6 * CORR_SR))
    if hi <= lo + 10:
        return {"offset_ms": hint_ms, "method": "browser", "confidence": 0.0}
    seg = cc[lo:hi]
    best = int(np.argmax(seg))
    guard = int(0.005 * CORR_SR)
    rest = np.concatenate([seg[: max(0, best - guard)], seg[best + guard + 1:]])
    second = float(rest.max()) if rest.size else 0.0
    ratio = float(seg[best] / (second + 1e-9))
    if ratio > 1.6 and seg[best] > 8 * np.median(np.abs(seg)):
        return {"offset_ms": round((lo + best) * 1000 / CORR_SR, 1), "method": "bleed",
                "confidence": round(min(1.0, (ratio - 1) / 2), 2)}
    return {"offset_ms": hint_ms, "method": "browser", "confidence": 0.3}


def crop_to_backing(recording: np.ndarray, offset_ms: float, length: int, sr: int = SR) -> np.ndarray:
    start = int(round(offset_ms * sr / 1000))
    if start >= 0:
        out = recording[start: start + length]
    else:
        out = np.concatenate([np.zeros(-start, dtype=np.float32), recording[: max(0, length + start)]])[:length]
    if len(out) < length:
        out = np.pad(out, (0, length - len(out)))
    return out.astype(np.float32)


def _phrases(x: np.ndarray, sr: int) -> list[tuple[int, int]]:
    hop = int(0.01 * sr)
    db = frame_rms_db(x, sr, 0.01)
    threshold = max(float(np.percentile(db, 15)) + 10, float(db.max()) - 40, -55)
    active = db > threshold
    phrases, start, gap = [], None, 0
    min_gap = 15  # 150 ms
    for i, a in enumerate(active):
        if a:
            if start is None:
                start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap >= min_gap:
                phrases.append((start, i - gap + 1))
                start, gap = None, 0
    if start is not None:
        phrases.append((start, len(active)))
    return [(s * hop, e * hop) for s, e in phrases if e - s >= 12]


def tighten_timing(vocal: np.ndarray, beats: list[float], strength: float, sr: int = SR,
                   max_shift_ms: float = 90) -> tuple[np.ndarray, dict]:
    """Move whole phrases (cut in the silences between them) toward the nearest 1/8 grid point."""
    phrases = _phrases(vocal, sr)
    if not beats or len(beats) < 2 or strength <= 0 or not phrases:
        return vocal, {"phrases": len(phrases), "moved": 0, "avg_offset_before_ms": None, "avg_offset_after_ms": None, "tendency_ms": None}
    beats_arr = np.array(beats)
    period = float(np.median(np.diff(beats_arr)))
    grid = np.sort(np.concatenate([beats_arr, beats_arr + period / 2]))
    out = np.zeros_like(vocal)
    pad, fade = int(0.03 * sr), int(0.01 * sr)
    prev_end = 0
    before, after, signed, moved = [], [], [], 0
    for start, end in phrases:
        onset = start / sr
        target = grid[np.argmin(np.abs(grid - onset))]
        delta = target - onset
        shift = 0
        if abs(delta) * 1000 <= max_shift_ms:
            shift = int(round(delta * strength * sr))
            before.append(abs(delta) * 1000)
            signed.append(-delta * 1000)
            after.append(abs(delta - shift / sr) * 1000)
        seg_start = max(0, start - pad)
        seg_end = min(len(vocal), end + pad)
        dst = seg_start + shift
        if dst < prev_end:  # never overlap the previous phrase
            shift += prev_end - dst
            dst = prev_end
        if shift:
            moved += 1
        segment = vocal[seg_start:seg_end].copy()
        f = min(fade, len(segment) // 2)
        if f:
            ramp = np.linspace(0, 1, f, dtype=np.float32)
            segment[:f] *= ramp
            segment[-f:] *= ramp[::-1]
        dst_end = min(len(out), dst + len(segment))
        if dst_end > dst:
            out[dst:dst_end] += segment[: dst_end - dst]
        prev_end = dst_end
    return out, {
        "phrases": len(phrases),
        "moved": moved,
        "avg_offset_before_ms": round(float(np.mean(before)), 1) if before else None,
        "avg_offset_after_ms": round(float(np.mean(after)), 1) if after else None,
        "tendency_ms": round(float(np.mean(signed)), 1) if signed else None,  # >0: tends to come in late
    }

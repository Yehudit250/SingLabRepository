"""Song structure: intro / verse / chorus / bridge / outro, on bar boundaries.

Works on the backing track, and uses the guide vocal (when the backing was made from a song)
both for melody and to know where singing happens.
"""

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import find_peaks, resample_poly

from . import SR
from .analysis import ANALYSIS_SR, _stft_mag

KINDS = ("intro", "verse", "chorus", "bridge", "instrumental", "outro")


def _downbeat_phase(beats: np.ndarray, chords: list[dict]) -> int:
    """Chords usually change on the first beat of a bar: pick the phase that explains most changes."""
    changes = np.array([c["start"] for c in chords[1:]])
    if len(beats) < 8 or not len(changes):
        return 0
    scores = []
    for phase in range(4):
        downbeats = beats[phase::4]
        d = np.abs(changes[:, None] - downbeats[None, :]).min(axis=1)
        scores.append(int((d < 0.15).sum()))
    return int(np.argmax(scores))


def bar_grid(analysis: dict, duration: float) -> np.ndarray:
    """Bar start times, covering the whole song (first bar may be a partial pickup)."""
    beats = np.array(analysis["tempo"].get("beats") or [])
    if len(beats) < 8:
        step = 2.0
        return np.arange(0, duration, step)
    period = float(np.median(np.diff(beats)))
    phase = _downbeat_phase(beats, analysis.get("chords", []))
    bars = beats[phase::4]
    # extend the grid to cover the whole song
    bar_len = period * 4
    before = np.arange(bars[0] - bar_len, -bar_len * 0.5, -bar_len)[::-1]
    after = np.arange(bars[-1] + bar_len, duration - bar_len * 0.25, bar_len)
    grid = np.concatenate([before, bars, after])
    grid = grid[grid > 0.3]
    return np.concatenate([[0.0], grid])


def _bar_chroma(x: np.ndarray, sr: int, n_fft: int = 4096, hop: int = 2048) -> tuple[np.ndarray, np.ndarray, float]:
    """(chroma[frames, 12], frame_energy[frames], frame_duration): simple bin sums. Comparing bars with each other
    does not need the balanced notes of analysis.chromagram, and the thresholds here are tuned to this one."""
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


def _bar_features(x: np.ndarray, bars: np.ndarray, duration: float, guide: np.ndarray | None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    xs = resample_poly(x, 1, 2).astype(np.float32)
    chroma, energy, frame_dur = _bar_chroma(xs, ANALYSIS_SR, n_fft=4096, hop=1024)
    gchroma = gpresence = None
    if guide is not None:
        gs = resample_poly(guide, 1, 2).astype(np.float32)
        gchroma, genergy, _ = _bar_chroma(gs, ANALYSIS_SR, n_fft=4096, hop=1024)
        gdb = 10 * np.log10(genergy + 1e-12)
        gpresence = (gdb > np.percentile(gdb, 95) - 24).astype(float)
    edges = np.append(bars, duration)
    feats, energies, presence = [], [], []
    for a, b in zip(edges[:-1], edges[1:]):
        i0, i1 = int(a / frame_dur), max(int(a / frame_dur) + 1, int(b / frame_dur))
        c = chroma[i0:i1].mean(axis=0) if i1 <= len(chroma) and i0 < len(chroma) else np.zeros(12)
        c = c / (np.linalg.norm(c) + 1e-9)
        e = 10 * np.log10(energy[i0:i1].mean() + 1e-12) if i0 < len(energy) else -120
        parts = [c]
        if gchroma is not None:
            g = gchroma[i0:i1].mean(axis=0) if i0 < len(gchroma) else np.zeros(12)
            parts.append(0.8 * g / (np.linalg.norm(g) + 1e-9))
            presence.append(float(gpresence[i0:i1].mean()) if i0 < len(gpresence) else 0.0)
        feats.append(np.concatenate(parts))
        energies.append(e)
    F = np.array(feats)
    E = np.array(energies)
    ez = (E - E.mean()) / (E.std() + 1e-6)
    F = np.concatenate([F, 0.6 * ez[:, None]], axis=1)
    F = F - F.mean(axis=0)
    F /= np.linalg.norm(F, axis=1, keepdims=True) + 1e-9
    return F, E, np.array(presence) if presence else np.full(len(F), np.nan)


def _novelty(ssm: np.ndarray, k: int) -> np.ndarray:
    n = len(ssm)
    sign = np.ones((2 * k, 2 * k))
    sign[:k, k:] = -1
    sign[k:, :k] = -1
    taper = np.outer(np.hanning(2 * k), np.hanning(2 * k))
    kernel = sign * taper
    padded = np.pad(ssm, k, mode="edge")
    nov = np.array([np.sum(padded[i:i + 2 * k, i:i + 2 * k] * kernel) for i in range(n)])
    return np.maximum(nov, 0)


def _segment_similarity(ssm: np.ndarray, a: tuple[int, int], b: tuple[int, int]) -> float:
    la, lb = a[1] - a[0], b[1] - b[0]
    L = min(la, lb)
    if L == 0:
        return -1.0
    diag = np.mean([ssm[a[0] + i, b[0] + i] for i in range(L)])
    return float(diag - 0.15 * abs(la - lb) / max(la, lb))


def _phrase_letters(ssm: np.ndarray, blocks: list[tuple[int, int]], threshold: float = 0.5) -> list[int]:
    letters: list[int] = []
    for i, blk in enumerate(blocks):
        best, best_j = -1.0, -1
        for j in range(i):
            sim = _segment_similarity(ssm, blk, blocks[j])
            if sim > best:
                best, best_j = sim, j
        letters.append(letters[best_j] if best >= threshold else (max(letters) + 1 if letters else 0))
    return letters


def _merge_pairs(units: list[dict]) -> list[dict]:
    """Merge letter pairs that always occur together (e.g. two different lines of the same verse)."""
    changed = True
    while changed:
        changed = False
        seq = [u["letter"] for u in units]
        for a in sorted(set(seq)):
            idx = [i for i, l in enumerate(seq) if l == a]
            if len(idx) < 2 or idx[-1] + 1 >= len(seq):
                continue
            followers = {seq[i + 1] for i in idx if i + 1 < len(seq)}
            if len(followers) != 1:
                continue
            b = followers.pop()
            if b == a or seq.count(b) != len(idx) or any(i + 1 >= len(seq) or seq[i + 1] != b for i in idx):
                continue
            if any(units[i]["sung"] != units[i + 1]["sung"] for i in idx):
                continue
            new_letter = max(seq) + 1
            merged = []
            i = 0
            while i < len(units):
                if i in idx:
                    u, v = units[i], units[i + 1]
                    merged.append({"s": u["s"], "e": v["e"], "letter": new_letter, "sung": u["sung"]})
                    i += 2
                else:
                    merged.append(units[i])
                    i += 1
            units = merged
            changed = True
            break
    return units


def detect(backing_mono: np.ndarray, analysis: dict, guide_mono: np.ndarray | None = None, sr: int = SR) -> list[dict]:
    duration = len(backing_mono) / sr
    bars = bar_grid(analysis, duration)
    if len(bars) < 6:
        return [{"start": 0.0, "end": round(duration, 3), "kind": "verse", "group": "A"}]
    F, E, presence = _bar_features(backing_mono, bars, duration, guide_mono)
    n = len(bars)
    ssm = F @ F.T
    has_vocals = not np.isnan(presence).all()

    # 1. Phrase grid (4 bars), aligned where the music changes most.
    nov = np.zeros(n)
    if n >= 10:
        for k in (2, 4):
            part = _novelty(ssm, k)
            nov += part / (part.max() + 1e-9)
    phase = int(np.argmax([nov[p::4].sum() for p in range(4)])) if n >= 10 else 0
    starts = sorted({0, *range(phase, n, 4)})
    # Singing starting/stopping mid-phrase also opens a new phrase.
    if has_vocals:
        sung_bar = uniform_filter1d((presence > 0.3).astype(float), 2) > 0.5
        starts = sorted(set(starts) | {i for i in range(1, n) if sung_bar[i] != sung_bar[i - 1]})
    starts = [b for i, b in enumerate(starts) if i == 0 or b - starts[i - 1] >= 2]
    blocks = list(zip(starts, starts[1:] + [n]))
    if len(blocks) > 1 and blocks[-1][1] - blocks[-1][0] < 2:
        blocks[-2] = (blocks[-2][0], n)
        blocks.pop()

    # 2. Letters per phrase, then merge into sections.
    letters = _phrase_letters(ssm, blocks)
    units = [{"s": s_, "e": e_, "letter": l, "sung": (float(np.mean(presence[s_:e_])) > 0.3) if has_vocals else True}
             for (s_, e_), l in zip(blocks, letters)]
    merged: list[dict] = []
    for u in units:
        if merged and merged[-1]["letter"] == u["letter"] and merged[-1]["sung"] == u["sung"]:
            merged[-1]["e"] = u["e"]
        else:
            merged.append(dict(u))
    units = _merge_pairs(merged)
    # Re-letter merged sections by similarity (different lengths of the same part still match).
    segs = [(u["s"], u["e"]) for u in units]
    groups = _phrase_letters(ssm, segs, threshold=0.45)

    # 3. Names.
    seg_energy = [float(np.mean(E[s_:e_])) for s_, e_ in segs]
    seg_sung = [u["sung"] for u in units]
    counts = {g: groups.count(g) for g in set(groups)}
    sung_groups = {g for g, sg in zip(groups, seg_sung) if sg}
    repeated = [g for g in sung_groups if counts[g] > 1]
    group_energy = {g: np.mean([e for e, gg in zip(seg_energy, groups) if gg == g]) for g in set(groups)}
    chorus = max(repeated, key=lambda g: (group_energy[g], counts[g])) if repeated else None
    others = [g for g in repeated if g != chorus]
    verse = max(others, key=lambda g: (counts[g], -min(i for i, gg in enumerate(groups) if gg == g))) if others else None
    median_energy = float(np.median(seg_energy))

    sections = []
    last = len(segs) - 1
    for i, ((s_, e_), g) in enumerate(zip(segs, groups)):
        if has_vocals and not seg_sung[i]:
            kind = "intro" if i == 0 else "outro" if i == last else "instrumental"
        elif not has_vocals and i in (0, last) and counts[g] == 1 and seg_energy[i] < median_energy - 2:
            kind = "intro" if i == 0 else "outro"
        elif g == chorus:
            kind = "chorus"
        elif g == verse:
            kind = "verse"
        else:
            kind = "bridge" if 0 < i < last else ("intro" if i == 0 else "outro")
        end = bars[e_] if e_ < n else duration
        sections.append({"start": round(float(bars[s_]), 3), "end": round(float(end), 3), "kind": kind,
                         "group": chr(ord("A") + g % 26)})
    if not any(sec["kind"] in ("verse", "chorus", "bridge") for sec in sections):
        for sec in sections:
            sec["kind"] = "verse"
    return sections


def bars_in(sections: list[dict], analysis: dict) -> list[int]:
    beats = analysis["tempo"].get("beats") or []
    if len(beats) < 2:
        return [0 for _ in sections]
    bar = float(np.median(np.diff(beats))) * 4
    return [max(1, int(round((s["end"] - s["start"]) / bar))) for s in sections]

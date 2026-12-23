"""When should the singer come in? Finds the vocal entries in the voice taken out of a song."""

import numpy as np

from scipy.ndimage import uniform_filter1d

from . import SR
from .quality import frame_rms_db

FRAME_S = 0.05


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    edges = np.diff(np.concatenate([[0], mask.astype(int), [0]]))
    return list(zip(np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]))


def _loud_part(db: np.ndarray) -> np.ndarray:
    """The voice still carries traces of the music, so silence is relative: split the song's levels into two groups."""
    level = uniform_filter1d(db, max(1, round(1 / FRAME_S)))
    lo, hi = np.percentile(level, [2, 98])
    if hi - lo < 6:
        return np.ones(len(level), dtype=bool)  # no quiet part at all
    def apart(t: float) -> float:
        up = level >= t
        return up.mean() * (~up).mean() * (level[up].mean() - level[~up].mean()) ** 2 if 0 < up.mean() < 1 else 0.0
    return level >= max(np.linspace(lo, hi, 80)[1:-1], key=apart)


def find_entries(vocals: np.ndarray, beats: list[float], sr: int = SR) -> dict | None:
    """Return the first entry plus every sung section (entries after instrumental breaks)."""
    mono = vocals.mean(axis=1) if vocals.ndim == 2 else vocals
    db = frame_rms_db(mono, sr, FRAME_S)
    loud = float(np.percentile(db, 95))
    if loud < -45:
        return None  # no real vocals in this song
    active = _loud_part(db) & (db > -60)
    # Close short gaps (breaths), then drop blips shorter than 0.4 s.
    for s, e in _runs(~active):
        if s > 0 and e < len(active) and (e - s) * FRAME_S < 0.6:
            active[s:e] = True
    for s, e in _runs(active):
        if (e - s) * FRAME_S < 0.4:
            active[s:e] = False
    runs = _runs(active)
    if not runs:
        return None
    # Group into sections separated by an instrumental break of 3 s or more.
    sections: list[list[float]] = []
    for s, e in runs:
        start, end = s * FRAME_S, e * FRAME_S
        if sections and start - sections[-1][1] < 3.0:
            sections[-1][1] = end
        else:
            sections.append([start, end])
    sections = [sec for sec in sections if sec[1] - sec[0] >= 1.5] or sections[:1]

    beats_arr = np.array(beats or [])
    out = []
    for start, end in sections:
        entry = {"start": round(float(start), 2), "end": round(float(end), 2)}
        if beats_arr.size:
            # A singer counts beats: snap to the nearest beat when it is close (pickup notes stay as is).
            nearest = float(beats_arr[np.argmin(np.abs(beats_arr - start))])
            if abs(nearest - start) < 0.12:
                entry["start"] = round(float(nearest), 2)
        out.append(entry)
    first = out[0]["start"]
    result = {"start": first, "sections": out}
    if beats_arr.size >= 2:
        period = float(np.median(np.diff(beats_arr)))
        before = int(np.sum(beats_arr < first - 0.05))
        result["beats_before"] = before
        result["beat_seconds"] = round(period, 3)
    return result

"""Another key for a finished backing track: every note moves, the tempo and all timings stay."""

import numpy as np

from . import SR
from .analysis import NOTE_NAMES

LIMIT = 6  # semitones up or down; beyond half an octave the other direction is closer


def audio(x: np.ndarray, semitones: float) -> np.ndarray:
    """(n,) or (n, 2) -> the same shape."""
    if not semitones:
        return x
    from python_stretch import Signalsmith

    channels = np.ascontiguousarray(np.atleast_2d(x.T), dtype=np.float32)
    stretch = Signalsmith.Stretch()
    stretch.preset(len(channels), SR)
    stretch.setTransposeSemitones(semitones)
    y = np.asarray(stretch.process(channels), dtype=np.float32).T
    if len(y) < len(x):
        y = np.pad(y, ((0, len(x) - len(y)), (0, 0)))
    y = y[: len(x)]
    # Moving partials changes how they add up: keep the loudness, without clipping.
    gain = float(x.std()) / (float(y.std()) + 1e-9) if x.any() else 1.0
    y *= min(gain, 0.99 / (float(np.abs(y).max()) + 1e-9))
    return y if x.ndim == 2 else y[:, 0]


def _chord(chord: dict, by: int) -> dict:
    if chord.get("root") is None:
        return chord
    root = (chord["root"] + by) % 12
    return {**chord, "root": root, "name": NOTE_NAMES[root] + ("m" if chord.get("quality") == "min" else ""),
            "tones": [(t + by) % 12 for t in chord["tones"]]}


def song(analysis: dict, by: int) -> dict:
    """The song's analysis after its audio moved by `by` more semitones."""
    out = dict(analysis)
    key = analysis["key"]
    root = (key["root"] + by) % 12
    out["key"] = {**key, "root": root, "name": f"{NOTE_NAMES[root]} {key['mode']}",
                  "scale": [(n + by) % 12 for n in key["scale"]]}
    out["chords"] = [_chord(c, by) for c in analysis.get("chords") or []]
    if analysis.get("original"):
        out["original"] = {**analysis["original"], "chords": [_chord(c, by) for c in analysis["original"].get("chords") or []]}
    out["transpose"] = analysis.get("transpose", 0) + by
    return out

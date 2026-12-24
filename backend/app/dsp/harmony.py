"""Harmony voices generated from the user's own (corrected) voice, following the song's chords."""

import numpy as np

from . import SR
from .analysis import chord_at
from .pitch import HOP_S, _voiced_runs, psola_shift

VOICES = {
    "above": (3, 9),    # a chord tone 3..9 semitones above the melody (usually a third)
    "below": (-9, -3),  # a chord tone 3..9 semitones below
    "sixth": (-9, -8),  # only as an idea for a second singer
}


def plan_harmony(times: np.ndarray, target: np.ndarray, voiced: np.ndarray, analysis: dict, voice: str) -> np.ndarray:
    """Integer semitone shift per frame, constant within each sung note."""
    lo, hi = VOICES[voice]
    scale = set(analysis["key"]["scale"])
    shift = np.zeros_like(target)
    for s, e in _voiced_runs(voiced):
        # split runs further where the target note changes
        cuts = [s] + [i for i in range(s + 1, e) if target[i] != target[i - 1]] + [e]
        for a, b in zip(cuts[:-1], cuts[1:]):
            note = int(target[a])
            mid_t = float(times[(a + b) // 2])
            chord = chord_at(analysis["chords"], mid_t)
            tones = set(chord["tones"]) if chord else set()
            pool = tones or scale
            options = [note + d for d in range(lo, hi + 1) if (note + d) % 12 in pool]
            if not options:
                options = [note + d for d in range(lo, hi + 1) if (note + d) % 12 in scale]
            if not options:
                continue
            # closest to the melody = a third when possible
            choice = min(options, key=lambda m: abs(m - note))
            shift[a:b] = choice - note
    return shift


def harmony_voice(tuned: np.ndarray, times: np.ndarray, f0_tuned: np.ndarray, target: np.ndarray,
                  voiced: np.ndarray, analysis: dict, voice: str, sr: int = SR) -> tuple[np.ndarray, np.ndarray]:
    """(harmony audio, its pitch track) - not yet humanised, so it can also feed the choir."""
    shift = plan_harmony(times, target, voiced, analysis, voice)
    return psola_shift(tuned, times, f0_tuned, shift, sr), f0_tuned * 2 ** (shift / 12)


def humanise(voice_audio: np.ndarray, voice: str, sr: int = SR) -> np.ndarray:
    """Slight delay, so it sounds like a second singer and not a pitch effect."""
    delay = int((0.018 if voice == "above" else 0.026) * sr)
    return np.concatenate([np.zeros(delay, dtype=np.float32), voice_audio[:-delay]])


def render_harmony(tuned: np.ndarray, times: np.ndarray, f0_tuned: np.ndarray, target: np.ndarray,
                   voiced: np.ndarray, analysis: dict, voice: str, sr: int = SR) -> np.ndarray:
    audio, _ = harmony_voice(tuned, times, f0_tuned, target, voiced, analysis, voice, sr)
    return humanise(audio, voice, sr)


__all__ = ["plan_harmony", "harmony_voice", "humanise", "render_harmony", "HOP_S"]

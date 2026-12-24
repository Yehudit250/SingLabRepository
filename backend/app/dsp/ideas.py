"""Ideas for a second voice: what one could sing next to the melody, made from the voice that is already there."""

import numpy as np

from . import harmony
from .analysis import NOTE_NAMES, chord_at
from .pitch import HOP_S, plan_correction, psola_shift, track_pitch

IDEAS = {
    "above": ("טרצה מעל", "הקול השני הנפוץ ביותר. אותן מילים, צליל אחד מעל המנגינה. מרים את הפזמון."),
    "below": ("טרצה מתחת", "קול חם ושקט מתחת למנגינה. טוב לבית, או כשהמנגינה כבר גבוהה."),
    "sixth": ("סקסטה מתחת", "רחוק יותר מהמנגינה, ולכן נשמע רחב ומלא. מתאים לקול נמוך."),
    "hold": ("קול יציב", "נשארים על צליל אחד כל עוד האקורד לא מתחלף. קל ללמוד, ונותן רקע רגוע."),
}
LONGEST = 60.0  # seconds; an idea is for one part of the song


class NoSinging(Exception):
    pass


def listen(voice: np.ndarray, start: float, song_analysis: dict, strength: float) -> dict:
    """The melody of a piece of singing that begins `start` seconds into the song."""
    times, f0 = track_pitch(voice)
    if (f0 > 0).sum() * HOP_S < 1.0:
        raise NoSinging
    plan = plan_correction(times + start, f0, song_analysis, strength, 0.5)
    return {"audio": psola_shift(voice, times, f0, plan["shift"]), "times": times, "start": start,
            "f0": f0 * 2 ** (plan["shift"] / 12), "target": plan["target"], "voiced": plan["voiced"]}


def _hold(melody: dict, song_analysis: dict) -> np.ndarray:
    """One chord tone for as long as the chord lasts, a little below the melody, moving as little as possible."""
    target, voiced = melody["target"], melody["voiced"]
    shift = np.zeros_like(target)
    centre = float(np.median(target[voiced])) - 5
    scale = song_analysis["key"]["scale"]
    last = centre
    # By chord: a held note must not change in the middle of one.
    chords = [chord_at(song_analysis["chords"], float(t)) for t in melody["times"] + melody["start"]]
    starts = [i for i in range(len(chords)) if i == 0 or chords[i] is not chords[i - 1]] + [len(chords)]
    for a, b in zip(starts, starts[1:]):
        if not voiced[a:b].any():
            continue
        tones = set(chords[a]["tones"] if chords[a] else scale)
        options = [m for m in range(int(centre) - 6, int(centre) + 7) if m % 12 in tones]
        last = min(options, key=lambda m: abs(m - last) + 0.5 * abs(m - centre))
        shift[a:b] = np.where(voiced[a:b], np.clip(last - target[a:b], -12, 12), 0)
    return shift


def plan(melody: dict, song_analysis: dict, key: str) -> np.ndarray:
    if key == "hold":
        return _hold(melody, song_analysis)
    return harmony.plan_harmony(melody["times"] + melody["start"], melody["target"], melody["voiced"], song_analysis, key)


def render(melody: dict, song_analysis: dict, key: str) -> np.ndarray:
    return psola_shift(melody["audio"], melody["times"], melody["f0"], plan(melody, song_analysis, key))


def note_name(midi: float) -> str:
    n = int(round(midi))
    return f"{NOTE_NAMES[n % 12]}{n // 12 - 1}"


def describe(melody: dict, song_analysis: dict) -> list[dict]:
    """Every idea with its lowest and highest note (notes of a moment do not count)."""
    out = []
    for key, (name, text) in IDEAS.items():
        notes = (melody["target"] + plan(melody, song_analysis, key))[melody["voiced"]]
        low, high = np.percentile(notes, [3, 97])
        out.append({"key": key, "name": name, "text": text, "low": note_name(low), "high": note_name(high),
                    "low_midi": round(float(low)), "high_midi": round(float(high))})
    return out


def vocal_range(voice: np.ndarray) -> dict | None:
    """The notes (MIDI) a song is sung in, for choosing a key that suits the singer."""
    _, f0 = track_pitch(voice)
    f0 = f0[f0 > 0]
    if len(f0) * HOP_S < 3:
        return None
    low, high = np.percentile(69 + 12 * np.log2(f0 / 440), [4, 97])
    return {"low": round(float(low), 1), "high": round(float(high), 1)}



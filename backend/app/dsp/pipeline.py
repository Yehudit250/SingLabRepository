"""Connects every stage into one process: backing + recording(s) in, finished song out."""

import json
import time
from itertools import groupby
from pathlib import Path
from typing import Callable

import numpy as np

from . import SR, align, analysis, arrange, audio_io, choir, cleanup, harmony, mix, pitch, quality, structure

DEFAULT_SETTINGS = {
    "tune_strength": 0.7,      # 0..1  how much of the pitch error to fix
    "tune_speed": 0.5,         # 0..1  0 natural/slow, 1 fast/robotic
    "timing_strength": 0.6,    # 0..1  phrase alignment to the beat grid
    "noise_reduction": 0.7,    # 0..1
    "harmony_voices": 1,       # 0, 1 or 2
    "harmony_volume": 0.45,    # 0..1
    "harmony_ranges": [],      # [[start, end]] seconds where the automatic harmony sings; [] = the whole song
    "vocal_db": 1.0,           # vocal level relative to the backing
    "backing_volume": 1.0,
    "reverb": 0.3,
    "fill_sections": "all",    # "all" verses+choruses, "chorus" only, "off"
    "fill_overrides": [],      # the user's own decisions: [[section start, start of the section to copy or -1]]
    "choir_voices": 0,         # 0 = off, otherwise copies of each voice (choir / doubling)
    "choir_volume": 0.5,       # 0..1
    "choir_ranges": [],        # the same, for the automatic choir
    # vocal effects (effects.py)
    "compressor": 0.5,         # 0..1  gentle .. firm
    "warmth": 0.3,             # 0..1  analogue saturation + body
    "eq_low": 0.0,             # dB -6..+6 at 160 Hz
    "eq_mid": 1.5,             # dB -6..+6 at 3 kHz (presence)
    "eq_high": 1.5,            # dB -6..+6 at 10 kHz (air)
    "reverb_type": "plate",    # room | plate | hall
    "delay": 0.0,              # 0..1
    "delay_time": "1/8",       # slap | 1/8 | 1/8. | 1/4
}

# Settings that only change the final mix: changing just these re-mixes the saved stems (fast).
MIX_KEYS = {"harmony_volume", "vocal_db", "backing_volume", "reverb", "reverb_type", "delay", "delay_time",
            "compressor", "warmth", "eq_low", "eq_mid", "eq_high", "choir_volume",
            "harmony_ranges", "choir_ranges"}


def needs_full_process(old: dict, new: dict) -> bool:
    o, n = {**DEFAULT_SETTINGS, **(old or {})}, {**DEFAULT_SETTINGS, **(new or {})}
    return any(o[k] != n[k] for k in DEFAULT_SETTINGS if k not in MIX_KEYS)

KIND_HE = {"verse": "בית", "chorus": "פזמון", "bridge": "גשר", "intro": "פתיחה", "instrumental": "קטע נגינה", "outro": "סיום"}


class QualityError(Exception):
    def __init__(self, report: dict):
        super().__init__("; ".join(report["problems"]))
        self.report = report


Progress = Callable[[float, str], None]


def analyze(backing_path: Path) -> dict:
    mono = audio_io.load(backing_path, mono=True)
    result = analysis.analyze_backing(mono)
    result["structure"] = structure.detect(mono, result)
    return result


def _tips(q: dict, timing: dict, tune: dict, offset: dict) -> list[str]:
    tips = list(q.get("tips", []))
    cents = tune.get("tendency_cents")
    if cents is not None and tune.get("avg_cents_off_before", 0) and tune["avg_cents_off_before"] > 20:
        if cents < -12:
            tips.append("נטית לשיר מעט נמוך מהצליל. נסו לחשוב על הצליל \"מלמעלה\" ולתמוך יותר בנשימה.")
        elif cents > 12:
            tips.append("נטית לשיר מעט גבוה מהצליל. נסו להרפות את הגרון בצלילים הגבוהים.")
    lag = timing.get("tendency_ms")
    if lag is not None:
        if lag > 25:
            tips.append("נטית להיכנס מעט אחרי הקצב. נסו לנשום לפני תחילת המשפט ולהיכנס בדיוק על הפעמה.")
        elif lag < -25:
            tips.append("נטית להקדים את הכניסות. הקשיבו לתופים ונסו להמתין לפעמה.")
    if offset.get("method") == "bleed":
        tips.append("הפלייבק נשמע בהקלטה, כנראה כי לא השתמשתם באוזניות. ניקינו אותו, אבל באוזניות התוצאה טובה יותר.")
    if not tips:
        tips.append("הקלטה מצוינת! המשיכו כך.")
    return tips


def _fixes(q: dict, clean: dict, timing: dict, tune: dict, offset: dict, voices: int,
           filled: list[dict] | None = None, choir_voices: int = 0, channels: int = 1) -> list[str]:
    fixes = [f"יישרנו את ההקלטה לפלייבק (השהיה של {offset['offset_ms']:.0f} מילישניות)."]
    if channels > 1:
        fixes.append(f"שילבנו {channels} ערוצים שהוקלטו, כל אחד עם עיבוד ועוצמה משלו.")
    for f in filled or []:
        fixes.append(f"השלמנו את {KIND_HE[f['kind']]} {f['occurrence']} מתוך "
                     f"{KIND_HE[f['from_kind']]} {f['from_occurrence']} שהקלטת.")
    if clean.get("noise_reduction_db", 0) > 1:
        fixes.append(f"הפחתנו רעשי רקע בכ־{clean['noise_reduction_db']:.0f} dB.")
    if clean.get("bleed_reduced"):
        fixes.append("הסרנו את הפלייבק שדלף למיקרופון.")
    if timing.get("moved"):
        fixes.append(f"הזזנו {timing['moved']} משפטים כדי שיישבו על הקצב "
                     f"(סטייה ממוצעת {timing['avg_offset_before_ms']} → {timing['avg_offset_after_ms']} מילישניות).")
    if tune.get("avg_cents_off_before") is not None:
        fixes.append(f"תיקנו זיופים: סטייה ממוצעת של {tune['avg_cents_off_before']:.0f} סנט ירדה ל־"
                     f"{tune['avg_cents_off_after']:.0f} סנט ({tune['phrases_off_before']} → {tune['phrases_off_after']} "
                     f"צלילים מזויפים מתוך {tune['phrases']}).")
    if voices:
        fixes.append(f"הוספנו {'קול שני' if voices == 1 else 'שני קולות'} מהקול שלך, לפי אקורדי השיר.")
    if choir_voices:
        fixes.append(f"הכפלנו את הקול ל־{choir_voices} קולות, כמו מקהלה.")
    return fixes


# ---------- stems: the processed voices before effects, for fast re-mixing ----------

def _save_stems(out_dir: Path, tracks: list[dict], harmonies: list[tuple[np.ndarray, float]],
                choir_bus: np.ndarray | None, bpm: float | None) -> None:
    def put(name: str, x: np.ndarray) -> float:
        peak = float(np.abs(x).max()) or 1.0
        audio_io.save_flac(out_dir / f"stem-{name}.flac", x / peak * 0.98)
        return peak / 0.98

    meta = {"bpm": bpm, "tracks": [], "harmonies": [], "choir": None}
    for i, t in enumerate(tracks):
        meta["tracks"].append({"id": t["id"], "role": t["role"], "anchor": t["anchor"], "name": f"track{i + 1}",
                               "gain": put(f"track{i + 1}", t["audio"]), "raw_gain": put(f"raw{i + 1}", t["raw"]),
                               "raw_name": f"raw{i + 1}"})
    for i, (voice, position) in enumerate(harmonies):
        meta["harmonies"].append({"name": f"harmony{i + 1}", "gain": put(f"harmony{i + 1}", voice),
                                  "position": position})
    if choir_bus is not None:
        meta["choir"] = put("choir", choir_bus)
    (out_dir / "stems.json").write_text(json.dumps(meta), encoding="utf-8")


def has_stems(out_dir: Path) -> bool:
    try:  # songs processed before there were channels have other stems: they need one full run
        return "tracks" in json.loads((out_dir / "stems.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False


def remix(backing_path: Path, stems_dir: Path, settings: dict, channels: list[dict], progress: Progress) -> dict:
    """Only the effects / levels changed: re-mix the saved stems (seconds instead of a full run).

    channels: the current volume, pan and mute of every channel.
    """
    s = {**DEFAULT_SETTINGS, **(settings or {})}
    t0 = time.perf_counter()
    progress(0.05, "טעינת הקולות המעובדים")
    meta = json.loads((stems_dir / "stems.json").read_text(encoding="utf-8"))
    backing = audio_io.load(backing_path, mono=False)
    n = len(backing)

    def get(name: str, gain: float, mono: bool = True) -> np.ndarray:
        return audio_io.fit_length(audio_io.load(stems_dir / f"stem-{name}.flac", mono=mono) * gain, n)

    levels = {c["id"]: c for c in channels}
    tracks, raws = [], []
    for t in meta["tracks"]:
        if t["id"] not in levels:
            continue
        strip = {**{k: levels[t["id"]][k] for k in ("volume", "pan", "muted")}, "role": t["role"], "anchor": t["anchor"]}
        tracks.append({**strip, "audio": get(t["name"], t["gain"])})
        raws.append({**strip, "audio": get(t["raw_name"], t["raw_gain"])})
    harmonies = [(get(h["name"], h["gain"]), h["position"]) for h in meta["harmonies"]]
    bus = get("choir", meta["choir"], mono=False) if meta.get("choir") else None
    progress(0.35, "קומפרסור, חום ואיקולייזר")
    final = mix.mix_song(backing, tracks, harmonies, s, choir=bus, bpm=meta.get("bpm"))
    progress(0.8, "ריברב, דילי ומיקס")
    before = mix.mix_song(backing, raws, [], s, process_vocal=False)
    stamp = int(time.time() * 1000)
    outputs = {"mix": stems_dir / f"mix-{stamp}.flac", "before": stems_dir / f"before-{stamp}.flac"}
    audio_io.save_flac(outputs["mix"], final)
    audio_io.save_flac(outputs["before"], before)
    total = time.perf_counter() - t0
    progress(1.0, "הסתיים")
    return {"outputs": outputs, "settings": s,
            "cost": {"compute_seconds": round(total, 2), "song_seconds": round(n / SR, 1),
                     "realtime_factor": round(total / max(n / SR, 1e-6), 3)}}


def _place_clip(track: np.ndarray, audio: np.ndarray, zero: int, clip: dict, sr: int = SR) -> None:
    """Write the clip's range into the channel (in place), replacing what an older take had there.

    zero: the sample of `audio` that belongs to the start of the song (negative when recording began later).
    """
    a, b = int(round(clip["start"] * sr)), min(len(track), int(round(clip["end"] * sr)))
    b = min(b, len(audio) - zero)
    a = max(a, -zero, 0)
    if b <= a:
        return
    fade = min(int(0.012 * sr), (b - a) // 2)
    weight = np.ones(b - a, dtype=np.float32)
    if fade:
        ramp = np.linspace(0, 1, fade, dtype=np.float32)
        weight[:fade] = ramp
        weight[-fade:] = ramp[::-1]
    track[a:b] = track[a:b] * (1 - weight) + audio[a + zero: b + zero] * weight


def _time(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def _joined(clips: list[dict]) -> list[dict]:
    """A recording that was cut without taking anything out is heard in one piece, with no fade at the cut."""
    out: list[dict] = []
    # Pieces of one take follow each other here (they are equally old), but not always in the order they are sung.
    for (source, _), group in groupby(clips, key=lambda c: (c.get("source"), round(c.get("moved", 0), 4))):
        if source is None:
            out += group
            continue
        run: list[dict] = []
        for clip in sorted(group, key=lambda c: c["start"]):
            if run and abs(run[-1]["end"] - clip["start"]) < 1e-3:
                run[-1] = {**run[-1], "end": clip["end"]}
            else:
                run.append(clip)
        out += run
    return out


def _build_track(channel: dict, backing_mono: np.ndarray, strength: float) -> tuple[np.ndarray, dict]:
    """All the takes of one channel, each checked, aligned and cleaned on its own, joined on the song's timeline."""
    track = np.zeros(len(backing_mono), dtype=np.float32)
    report: dict = {}
    ready: dict[str, tuple] = {}
    for clip in _joined(channel["clips"]):
        source = clip.get("source")
        if source in ready:
            raw, zero = ready[source]
            _place_clip(track, raw, zero - int(round(clip.get("moved", 0) * SR)), clip)
            continue
        raw = audio_io.load(clip["path"], mono=True)
        q = quality.assess(raw, role=channel["role"])
        if q["level"] == "reject":
            where = f"{channel['name']}, {_time(clip['start'])} עד {_time(clip['end'])}"
            raise QualityError({**q, "problems": [f"{where}: {p}" for p in q["problems"]]})
        first = int(round(clip["play_from"] * SR))
        if first > len(backing_mono) - SR:  # outside the song
            continue
        offset = align.find_offset(raw, backing_mono[first:], clip["hint_ms"])
        played_at = int(round(offset["offset_ms"] * SR / 1000))
        clean: dict = {}
        if channel["role"] != "accompaniment":  # the voice clean-up would damage an instrument
            heard = align.crop_to_backing(backing_mono[first:], -played_at * 1000 / SR, len(raw))
            raw, clean = cleanup.clean_vocal(raw, heard, strength)
        if source:
            ready[source] = raw, played_at - first
        # A copy is aligned and cleaned against the music it was sung to, and only then put in its new place.
        _place_clip(track, raw, played_at - first - int(round(clip.get("moved", 0) * SR)), clip)
        if not report or len(q["problems"]) > len(report["quality"]["problems"]):
            report = {"quality": q, "offset": offset, "cleanup": clean}
    return track, report


def excerpt(channel: dict, backing_path: Path, start: float, end: float) -> np.ndarray:
    """What one channel sings between two moments of the song: aligned and cleaned, without effects."""
    clips = [c for c in channel["clips"] if c["start"] < end and c["end"] > start]
    backing = audio_io.load(backing_path, mono=True)
    voice, _ = _build_track({**channel, "clips": clips}, backing, DEFAULT_SETTINGS["noise_reduction"])
    return voice[int(start * SR): int(end * SR)]


def _chosen_copies(overrides: list, sections: list[dict], leads: list[np.ndarray]) -> tuple[dict, set, list[str]]:
    """({section: section to copy}, sections where every lead is replaced, messages about copies that are impossible)."""
    def at(start: float) -> int | None:
        return next((i for i, sec in enumerate(sections) if abs(sec["start"] - start) < 0.05), None)

    pairs = {at(target): at(source) for target, source in overrides if source >= 0}
    chosen = {t: src for t, src in pairs.items() if t is not None and src is not None and t != src}
    if not chosen or not leads:
        return chosen, set(), []
    activity = np.max([arrange.section_activity(v, sections) for v in leads], axis=0)
    messages = []
    for target, source in chosen.items():
        if activity[source] <= 0.12:
            messages.append(f"לא העתקנו אל {_time(sections[target]['start'])}: בחלק שנבחר, "
                            f"{_time(sections[source]['start'])}, לא הוקלטה שירה.")
    return chosen, {t for t, src in chosen.items() if activity[src] > 0.12}, messages


def process(backing_path: Path, channels: list[dict], song_analysis: dict | None, settings: dict,
            out_dir: Path, progress: Progress) -> dict:
    """channels: [{id, name, role, volume, pan, muted, tune, clips: [{path, hint_ms, play_from, start, end}]}].

    The first lead channel is the one that automatic harmonies and choir are made from.
    """
    s = {**DEFAULT_SETTINGS, **(settings or {})}
    t0 = time.perf_counter()
    timings: dict[str, float] = {}

    def lap(name: str, t: float) -> float:
        now = time.perf_counter()
        timings[name] = round(timings.get(name, 0) + now - t, 2)
        return now

    progress(0.03, "טעינת הפלייבק")
    backing = audio_io.load(backing_path, mono=False)
    backing_mono = backing.mean(axis=1)
    n = len(backing)
    t = lap("load", t0)
    if song_analysis is None:
        progress(0.08, "זיהוי סולם, אקורדים וקצב")
        song_analysis = analysis.analyze_backing(backing_mono)
        t = lap("analysis", t)
    elif song_analysis.get("key_version") != analysis.KEY_VERSION:
        progress(0.08, "זיהוי סולם ואקורדים")
        song_analysis = analysis.refresh_key(song_analysis, backing_mono)
        t = lap("analysis", t)

    voices_in, reports = [], []
    share = 0.6 / len(channels)
    for idx, channel in enumerate(channels):
        base = 0.12 + idx * share * 0.5
        name = channel["name"]
        progress(base, f"בדיקת איכות, יישור לפלייבק וניקוי: {name}")
        vocal, report = _build_track(channel, backing_mono, s["noise_reduction"])
        t = lap("cleanup", t)
        timing: dict = {}
        if channel["role"] != "accompaniment":
            progress(base + share * 0.35, f"יישור תזמון: {name}")
            vocal, timing = align.tighten_timing(vocal, song_analysis["tempo"]["beats"], s["timing_strength"])
            t = lap("timing", t)
        voices_in.append(vocal)
        reports.append({"name": name, **report, "timing": timing, "tuning": {}, "filled": []})

    # A part is completed only where no lead singer sang: a verse left to another singer is not a gap.
    sections = song_analysis.get("structure") or []
    leads = [v for v, c in zip(voices_in, channels) if c["role"] == "lead"]
    gaps: set[int] = set()
    if s["fill_sections"] != "off" and sections and leads:
        activity = np.max([arrange.section_activity(v, sections) for v in leads], axis=0)
        gaps = {i for i, a in enumerate(activity) if a <= 0.12}
    # What the user decided for single sections comes before the automatic completion.
    chosen, wipe, missing = _chosen_copies(s["fill_overrides"], sections, leads)
    gaps -= {i for i in range(len(sections)) if any(abs(sections[i]["start"] - t) < 0.05 for t, _ in s["fill_overrides"])}
    beats = song_analysis["tempo"].get("beats") or []
    beat_s = float(np.median(np.diff(beats))) if len(beats) > 2 else None
    kinds = ("verse", "chorus") if s["fill_sections"] == "all" else ("chorus",)

    tracks: list[dict] = []
    lead_track = None
    for idx, (channel, vocal, report) in enumerate(zip(channels, voices_in, reports)):
        base = 0.42 + idx * share * 0.5
        name = channel["name"]
        if gaps or chosen:
            progress(base, f"השלמת בתים ופזמונים: {name}")
            vocal, report["filled"] = arrange.fill_missing(vocal, sections, beat_s, kinds, targets=gaps, chosen=chosen,
                                                            wipe=wipe if channel["role"] == "lead" else frozenset())
            t = lap("fill", t)
        anchor = channel["role"] == "lead" and lead_track is None
        tuned = vocal
        tune = channel["tune"] and channel["role"] != "accompaniment" and s["tune_strength"] > 0
        if tune or (anchor and (s["harmony_voices"] or s["choir_voices"])):
            progress(base + share * 0.15, f"זיהוי גובה צליל: {name}")
            times, f0 = pitch.track_pitch(vocal)
            plan = pitch.plan_correction(times, f0, song_analysis, s["tune_strength"], s["tune_speed"])
            t = lap("pitch_tracking", t)
            f0_tuned = f0
            if tune:
                progress(base + share * 0.35, f"תיקון זיופים: {name}")
                tuned = pitch.psola_shift(vocal, times, f0, plan["shift"])
                f0_tuned = f0 * 2 ** (plan["shift"] / 12)
                report["tuning"] = plan["stats"]
                t = lap("pitch_correction", t)
            if anchor:
                lead_track = (tuned, times, f0_tuned, plan)
        tracks.append({**{k: channel[k] for k in ("id", "role", "volume", "pan", "muted")},
                       "anchor": anchor, "audio": tuned, "raw": vocal})

    harmonies: list[tuple[np.ndarray, float]] = []
    raw_harmonies: list[tuple[np.ndarray, np.ndarray]] = []
    voices = int(s["harmony_voices"])
    if voices and lead_track is not None:
        tuned, times, f0_tuned, plan = lead_track
        for i, (voice, position) in enumerate((("above", -0.45), ("below", 0.45))[:voices]):
            progress(0.75 + i * 0.05, "יצירת הרמוניה" + (" שנייה" if i else ""))
            audio, f0h = harmony.harmony_voice(tuned, times, f0_tuned, plan["target"], plan["voiced"],
                                               song_analysis, voice)
            harmonies.append((harmony.humanise(audio, voice), position))
            raw_harmonies.append((audio, f0h))
        t = lap("harmony", t)

    choir_parts: list[tuple[np.ndarray, float]] = []
    bpm = (song_analysis.get("tempo") or {}).get("bpm")
    choir_voices = int(s["choir_voices"])
    if choir_voices and lead_track is not None:
        progress(0.86, "יצירת מקהלה")
        tuned, times, f0_tuned, _ = lead_track
        choir_parts += choir.render_choir(tuned, times, f0_tuned, choir_voices, seed=11)
        for k, (audio, f0h) in enumerate(raw_harmonies):
            choir_parts += choir.render_choir(audio, times, f0h, max(2, choir_voices // 2), seed=23 + k)
        t = lap("choir", t)

    progress(0.92, "מיקס סופי")
    bus = mix.choir_bus(choir_parts)
    final = mix.mix_song(backing, tracks, harmonies, s, choir=bus, bpm=bpm)
    before = mix.mix_song(backing, [{**x, "audio": x["raw"]} for x in tracks], [], s, process_vocal=False)
    t = lap("mix", t)

    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {"mix": out_dir / "mix.flac", "before": out_dir / "before.flac"}
    audio_io.save_flac(outputs["mix"], final)
    audio_io.save_flac(outputs["before"], before)
    _save_stems(out_dir, tracks, harmonies, bus, bpm)
    lap("save", t)

    lead = reports[0]
    filled = {f["start"]: f for r in reports for f in r["filled"]}  # once per section, whoever sang it
    total = time.perf_counter() - t0
    report = {
        "settings": s,
        "analysis": song_analysis,
        "singers": reports,
        "fixes": _fixes(lead["quality"], lead["cleanup"], lead["timing"], lead["tuning"], lead["offset"], len(harmonies),
                        [filled[k] for k in sorted(filled)], choir_voices if choir_parts else 0, len(channels)),
        "tips": missing + _tips(lead["quality"], lead["timing"], lead["tuning"], lead["offset"]),
        "cost": {
            "compute_seconds": round(total, 2),
            "song_seconds": round(n / SR, 1),
            "realtime_factor": round(total / max(n / SR, 1e-6), 3),
            "stages": timings,
        },
    }
    progress(1.0, "הסתיים")
    return {"outputs": outputs, "report": report, "analysis": song_analysis}

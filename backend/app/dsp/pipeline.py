"""Connects every stage into one process: backing + recording(s) in, finished song out."""

import json
import time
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
    "vocal_db": 1.0,           # vocal level relative to the backing
    "backing_volume": 1.0,
    "reverb": 0.3,
    "fill_sections": "all",    # "all" verses+choruses, "chorus" only, "off"
    "choir_voices": 0,         # 0 = off, otherwise copies of each voice (choir / doubling)
    "choir_volume": 0.5,       # 0..1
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
            "compressor", "warmth", "eq_low", "eq_mid", "eq_high", "choir_volume"}


def needs_full_process(old: dict, new: dict) -> bool:
    o, n = {**DEFAULT_SETTINGS, **(old or {})}, {**DEFAULT_SETTINGS, **(new or {})}
    return any(o[k] != n[k] for k in DEFAULT_SETTINGS if k not in MIX_KEYS)

KIND_HE = {"verse": "בית", "chorus": "פזמון", "bridge": "גשר"}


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
           filled: list[dict] | None = None, choir_voices: int = 0) -> list[str]:
    fixes = [f"יישרנו את ההקלטה לפלייבק (השהיה של {offset['offset_ms']:.0f} מילישניות)."]
    for f in filled or []:
        name = KIND_HE.get(f["kind"], f["kind"])
        fixes.append(f"השלמנו את {name} {f['occurrence']} מתוך {name} {f['from_occurrence']} שהקלטת.")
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

def _save_stems(out_dir: Path, lead: np.ndarray, raw: np.ndarray, harmonies: list[tuple[np.ndarray, float]],
                choir_bus: np.ndarray | None, bpm: float | None) -> None:
    def put(name: str, x: np.ndarray) -> float:
        peak = float(np.abs(x).max()) or 1.0
        audio_io.save_flac(out_dir / f"stem-{name}.flac", x / peak * 0.98)
        return peak / 0.98

    meta = {"bpm": bpm, "lead": put("lead", lead), "raw": put("raw", raw), "harmonies": [], "choir": None}
    for i, (voice, position) in enumerate(harmonies):
        meta["harmonies"].append({"name": f"harmony{i + 1}", "gain": put(f"harmony{i + 1}", voice),
                                  "position": position})
    if choir_bus is not None:
        meta["choir"] = put("choir", choir_bus)
    (out_dir / "stems.json").write_text(json.dumps(meta), encoding="utf-8")


def has_stems(out_dir: Path) -> bool:
    return (out_dir / "stems.json").is_file()


def remix(backing_path: Path, stems_dir: Path, settings: dict, progress: Progress) -> dict:
    """Only the effects / levels changed: re-mix the saved stems (seconds instead of a full run)."""
    s = {**DEFAULT_SETTINGS, **(settings or {})}
    t0 = time.perf_counter()
    progress(0.05, "טעינת הקולות המעובדים")
    meta = json.loads((stems_dir / "stems.json").read_text(encoding="utf-8"))
    backing = audio_io.load(backing_path, mono=False)
    n = len(backing)

    def get(name: str, gain: float, mono: bool = True) -> np.ndarray:
        return audio_io.fit_length(audio_io.load(stems_dir / f"stem-{name}.flac", mono=mono) * gain, n)

    lead = get("lead", meta["lead"])
    raw = get("raw", meta["raw"])
    harmonies = [(get(h["name"], h["gain"]), h["position"]) for h in meta["harmonies"]]
    bus = get("choir", meta["choir"], mono=False) if meta.get("choir") else None
    progress(0.35, "קומפרסור, חום ואיקולייזר")
    final = mix.mix_song(backing, lead, harmonies, s, choir=bus, bpm=meta.get("bpm"))
    progress(0.8, "ריברב, דילי ומיקס")
    before = mix.mix_song(backing, raw, [], s, process_vocal=False)
    stamp = int(time.time() * 1000)
    outputs = {"mix": stems_dir / f"mix-{stamp}.flac", "before": stems_dir / f"before-{stamp}.flac"}
    audio_io.save_flac(outputs["mix"], final)
    audio_io.save_flac(outputs["before"], before)
    total = time.perf_counter() - t0
    progress(1.0, "הסתיים")
    return {"outputs": outputs, "settings": s,
            "cost": {"compute_seconds": round(total, 2), "song_seconds": round(n / SR, 1),
                     "realtime_factor": round(total / max(n / SR, 1e-6), 3)}}


def process(backing_path: Path, recordings: list[dict], song_analysis: dict | None, settings: dict,
            out_dir: Path, progress: Progress) -> dict:
    """recordings: [{"path": Path, "hint_ms": float, "name": str}]; the first one is the lead singer."""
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

    leads, reports = [], []
    lead_track = None
    for idx, rec in enumerate(recordings):
        share = 0.6 / len(recordings)
        base = 0.12 + idx * share
        name = rec.get("name") or ("הקול הראשי" if idx == 0 else f"קול {idx + 1}")
        progress(base, f"בדיקת איכות: {name}")
        raw = audio_io.load(rec["path"], mono=True)
        q = quality.assess(raw)
        if q["level"] == "reject":
            raise QualityError(q)
        progress(base + share * 0.1, f"יישור לפלייבק: {name}")
        offset = align.find_offset(raw, backing_mono, rec.get("hint_ms", 0.0))
        vocal = align.crop_to_backing(raw, offset["offset_ms"], n)
        t = lap("align", t)
        progress(base + share * 0.25, f"ניקוי רעשים והד: {name}")
        vocal, clean_report = cleanup.clean_vocal(vocal, backing_mono, s["noise_reduction"])
        t = lap("cleanup", t)
        progress(base + share * 0.45, f"יישור תזמון: {name}")
        vocal, timing = align.tighten_timing(vocal, song_analysis["tempo"]["beats"], s["timing_strength"])
        t = lap("timing", t)
        filled: list[dict] = []
        sections = song_analysis.get("structure") or []
        if s["fill_sections"] != "off" and sections:
            progress(base + share * 0.52, f"השלמת בתים ופזמונים: {name}")
            kinds = ("verse", "chorus") if s["fill_sections"] == "all" else ("chorus",)
            beats = song_analysis["tempo"].get("beats") or []
            beat_s = float(np.median(np.diff(beats))) if len(beats) > 2 else None
            vocal, filled = arrange.fill_missing(vocal, sections, beat_s, kinds)
            t = lap("fill", t)
        progress(base + share * 0.6, f"זיהוי גובה צליל: {name}")
        times, f0 = pitch.track_pitch(vocal)
        plan = pitch.plan_correction(times, f0, song_analysis, s["tune_strength"], s["tune_speed"])
        t = lap("pitch_tracking", t)
        progress(base + share * 0.8, f"תיקון זיופים: {name}")
        tuned = pitch.psola_shift(vocal, times, f0, plan["shift"]) if s["tune_strength"] > 0 else vocal
        t = lap("pitch_correction", t)
        leads.append((vocal, tuned))
        if lead_track is None:
            f0_tuned = f0 * 2 ** (plan["shift"] / 12)
            lead_track = (tuned, times, f0_tuned, plan)
        reports.append({
            "name": name, "quality": q, "offset": offset, "cleanup": clean_report,
            "timing": timing, "tuning": plan["stats"], "filled": filled,
        })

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
    lead_mix = np.sum([tuned for _, tuned in leads], axis=0) / max(1, len(leads)) ** 0.5
    raw_mix = np.sum([raw for raw, _ in leads], axis=0) / max(1, len(leads)) ** 0.5
    bus = mix.choir_bus(choir_parts)
    final = mix.mix_song(backing, lead_mix, harmonies, s, choir=bus, bpm=bpm)
    before = mix.mix_song(backing, raw_mix, [], s, process_vocal=False)
    t = lap("mix", t)

    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {"mix": out_dir / "mix.flac", "before": out_dir / "before.flac"}
    audio_io.save_flac(outputs["mix"], final)
    audio_io.save_flac(outputs["before"], before)
    _save_stems(out_dir, lead_mix, raw_mix, harmonies, bus, bpm)
    lap("save", t)

    lead = reports[0]
    total = time.perf_counter() - t0
    report = {
        "settings": s,
        "analysis": song_analysis,
        "singers": reports,
        "fixes": _fixes(lead["quality"], lead["cleanup"], lead["timing"], lead["tuning"], lead["offset"], voices,
                        lead["filled"], choir_voices),
        "tips": _tips(lead["quality"], lead["timing"], lead["tuning"], lead["offset"]),
        "cost": {
            "compute_seconds": round(total, 2),
            "song_seconds": round(n / SR, 1),
            "realtime_factor": round(total / max(n / SR, 1e-6), 3),
            "stages": timings,
        },
    }
    progress(1.0, "הסתיים")
    return {"outputs": outputs, "report": report, "analysis": song_analysis}

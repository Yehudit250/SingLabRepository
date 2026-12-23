"""Narration: recorded speech in, finished programme out (no backing track, no pitch correction to a key)."""

import time
from pathlib import Path
from typing import Callable

import numpy as np
from scipy.ndimage import maximum_filter1d, minimum_filter1d, uniform_filter1d
from scipy.signal import butter, sosfilt

from . import SR, audio_io, cleanup, effects, mix, pitch, quality, sounds

DEFAULTS = {
    "script": "",
    "words_per_minute": 130,
    "cues": [],              # [{id, sound, start, length, volume, fade_in, fade_out, duck}]
    "noise_reduction": 0.6,  # 0..1
    "longest_pause": 1.2,    # seconds; longer silences are shortened to this. 0 = leave them
    "ducking": 0.7,          # 0..1 how far the background steps back while someone speaks
    "sounds_volume": 1.0,    # 0..2 all the added sounds together
    "loudness": "podcast",
}
LOUDNESS = {"calm": -19.0, "podcast": -16.0, "loud": -14.0}
VOICE_DB = -20.0
# quality.py speaks to singers.
SPOKEN = {"לא נמצאה שירה בהקלטה, או שהיא שקטה מאוד.": "לא נמצא דיבור בהקלטה, או שהוא שקט מאוד.",
          "רעשי הרקע כמעט חזקים כמו השירה.": "רעשי הרקע כמעט חזקים כמו הדיבור.",
          "השירה מוקלטת חלשה.": "הדיבור מוקלט חלש."}

_FX = {"compressor": 0.5, "warmth": 0.25, "eq_low": 0.0, "eq_mid": 1.0, "eq_high": 1.0}
# Every voice character: tone settings, and what makes it special.
STYLES: dict[str, dict] = {
    "natural": {},
    "story": {"compressor": 0.45, "warmth": 0.6, "eq_low": 2.0, "eq_mid": 0.5, "eq_high": 0.5, "room": ("room", 0.12)},
    "radio": {"compressor": 0.9, "warmth": 0.5, "eq_low": 3.5, "eq_mid": 2.0, "eq_high": 2.5},
    "bright": {"compressor": 0.8, "warmth": 0.1, "eq_low": -1.0, "eq_mid": 3.0, "eq_high": 3.5},
    "deep": {"pitch": -3.5, "formant": 0.86, "warmth": 0.5, "eq_low": 2.0, "room": ("hall", 0.12)},
    "young": {"pitch": 4.0, "formant": 1.16, "eq_low": -2.0},
    "robot": {"flat": 110.0, "compressor": 0.9, "warmth": 0.0},
    "phone": {"compressor": 0.9, "band": (380, 3100), "drive": 2.5},
    "oldradio": {"compressor": 0.9, "warmth": 0.8, "band": (220, 4200), "drive": 3.5, "room": ("room", 0.2)},
    "hall": {"room": ("hall", 0.55)},
    "thoughts": {"compressor": 0.4, "eq_low": -2.0, "eq_high": 3.0, "room": ("plate", 0.6), "delay": 0.35},
    "far": {"compressor": 0.3, "band": (250, 2600), "room": ("hall", 0.7), "level": -7.0},
}


class NoSpeech(Exception):
    pass


Progress = Callable[[float, str], None]


def apply_style(x: np.ndarray, style: str) -> np.ndarray:
    """Mono voice -> stereo voice with the chosen character, at one common loudness."""
    s = STYLES.get(style, {})
    if "pitch" in s or "flat" in s:
        times, f0 = pitch.track_pitch(x)
        shift = np.full(len(f0), s.get("pitch", 0.0))
        if "flat" in s:
            shift = np.where(f0 > 0, 12 * np.log2(s["flat"] / np.maximum(f0, 1.0)), 0.0)
        x = pitch.psola_shift(x, times, f0, shift, formant=s.get("formant", 1.0))
    y = effects.vocal_chain(x, {**_FX, **s})
    if "band" in s:
        y = sosfilt(butter(4, s["band"], "bandpass", fs=SR, output="sos"), y).astype(np.float32)
    level = mix.active_rms_db(y)
    if level < -100:
        return np.zeros((len(x), 2), dtype=np.float32)
    if "drive" in s:
        y = np.tanh(y * 10 ** ((-16 - level) / 20) * s["drive"])
        level = mix.active_rms_db(y)
    y = (y * 10 ** ((VOICE_DB + s.get("level", 0.0) - level) / 20)).astype(np.float32)
    out = np.stack([y, y], axis=1)
    if "room" in s:
        out += effects.reverb(y, s["room"][1], s["room"][0])
    if "delay" in s:
        out += effects.delay(y, s["delay"], "slap")
    return out


def _speaking(x: np.ndarray, hop: int) -> np.ndarray:
    db = quality.frame_rms_db(x, SR, hop / SR)
    return db > max(float(np.percentile(db, 98)) - 32, -58)


def _kept_parts(active: np.ndarray, hop: int, n: int, longest: float) -> list[tuple[int, int]]:
    """Sample ranges that stay when every silence is limited to `longest` seconds."""
    limit = int(longest * SR / hop)
    if longest <= 0 or not active.any():
        return [(0, n)]
    parts, start, silent = [], 0, 0
    edges = np.flatnonzero(np.diff(np.concatenate([[1], active.astype(int), [1]])))
    for a, b in zip(edges[::2], edges[1::2]):
        if b - a > limit:
            parts.append((start * hop, (a + limit // 2) * hop))
            start = b - (limit - limit // 2)
    parts.append((start * hop, n))
    return [(a, min(b, n)) for a, b in parts if min(b, n) > a]


def _cut(x: np.ndarray, parts: list[tuple[int, int]]) -> np.ndarray:
    if len(parts) == 1:
        return x[parts[0][0]: parts[0][1]]
    fade = int(0.008 * SR)
    pieces = []
    for a, b in parts:
        p = x[a:b].copy()
        f = min(fade, len(p) // 2)
        if f:
            ramp = np.linspace(0, 1, f, dtype=np.float32)
            ramp = ramp[:, None] if p.ndim == 2 else ramp
            p[:f] *= ramp
            p[-f:] *= ramp[::-1]
        pieces.append(p)
    return np.concatenate(pieces)


def _moved(t: float, parts: list[tuple[int, int]]) -> float:
    """Where a moment of the recording is after the silences were shortened."""
    i, done = t * SR, 0
    for a, b in parts:
        if i < b:
            return (done + max(0.0, i - a)) / SR
        done += b - a
    return (done + i - parts[-1][1]) / SR


def loudness(x: np.ndarray) -> float:
    """Programme loudness in LUFS (ITU-R BS.1770: K-weighting, 400 ms blocks, two gates)."""
    y = effects._apply(x, effects._shelf(1500, 4.0, SR, True))
    y = sosfilt(butter(2, 38, "highpass", fs=SR, output="sos"), y, axis=0)
    hop = int(0.1 * SR)
    count = len(y) // hop
    if count < 4:
        return -70.0
    power = (y[: count * hop].reshape(count, hop, 2) ** 2).mean(axis=1).sum(axis=1)
    blocks = np.convolve(power, np.ones(4) / 4, mode="valid")
    lufs = lambda p: -0.691 + 10 * np.log10(p + 1e-12)
    heard = blocks[lufs(blocks) > -70]
    if not heard.size:
        return -70.0
    heard = heard[lufs(heard) > lufs(heard.mean()) - 10]
    return float(lufs(heard.mean()))


def finish(x: np.ndarray, target: float, ceiling_db: float = -1.0) -> np.ndarray:
    """Bring the programme to its loudness, with a transparent look-ahead limiter for the peaks."""
    current = loudness(x)
    if current <= -69:
        return x.astype(np.float32)
    ceiling = 10 ** (ceiling_db / 20)
    y = x * 10 ** (min(30.0, target - current) / 20)
    window = int(0.006 * SR) | 1
    need = np.minimum(1.0, ceiling / (maximum_filter1d(np.abs(y).max(axis=1), window) + 1e-9))
    gain = uniform_filter1d(minimum_filter1d(need, window), window)
    return np.clip(y * gain[:, None], -ceiling, ceiling).astype(np.float32)


def sample(path: Path, clip: dict, style: str, seconds: float = 7.0) -> np.ndarray:
    """The beginning of a take in the given voice, to choose by ear."""
    raw = audio_io.load(path, mono=True)
    a = max(0, int((clip["hint_ms"] / 1000 + clip["start"] - clip["play_from"]) * SR))
    x = raw[a: a + int((clip["end"] - clip["start"]) * SR)]
    hop = int(0.02 * SR)
    if len(x) > hop * 10:
        first = max(0, int(np.argmax(_speaking(x, hop))) * hop - int(0.2 * SR))
        x = x[first: first + int(seconds * SR)]
    x, _ = cleanup.clean_vocal(x, None, DEFAULTS["noise_reduction"])
    return finish(apply_style(x, style), LOUDNESS["podcast"])


def _speech_curve(speech: np.ndarray, hop: int) -> np.ndarray:
    """0..1 per sample: the background starts to step back before the words and returns slowly after them."""
    before, after = int(0.3 * SR / hop), int(0.7 * SR / hop)
    padded = np.pad(speech.astype(np.float32), (after, before))
    held = np.array([padded[i: i + before + after + 1].max() for i in range(len(speech))], dtype=np.float32)
    smooth = uniform_filter1d(held, max(1, int(0.35 * SR / hop)), mode="nearest")
    return smooth


def _add_cue(bed: np.ndarray, sound: np.ndarray, start: float, end: float, cue: dict, gain: np.ndarray | float) -> None:
    a, b = int(start * SR), min(len(bed), int(end * SR))
    if b <= a:
        return
    piece = sound[np.arange(b - a) % len(sound)].copy()
    for seconds, side in ((cue["fade_in"], 0), (cue["fade_out"], 1)):
        f = min(int(max(seconds, 0.005) * SR), b - a)
        ramp = np.sin(np.linspace(0, np.pi / 2, f, dtype=np.float32))[:, None] ** 2
        if side == 0:
            piece[:f] *= ramp
        else:
            piece[-f:] *= ramp[::-1]
    level = gain[a:b, None] if isinstance(gain, np.ndarray) else gain
    bed[a:b] += piece * level


def process(channels: list[dict], doc: dict, own_sounds: dict[str, Path], out_dir: Path, progress: Progress,
            place: Callable, max_seconds: float) -> dict:
    """channels: as in pipeline.process, plus `voice` (a key of STYLES). own_sounds: uploaded files by asset id.

    place(track, audio, zero, clip) writes one take into its channel.
    """
    doc = {**DEFAULTS, **(doc or {})}
    t0 = time.perf_counter()
    live = [c for c in channels if not c["muted"] and c["volume"] > 0 and c["clips"]]
    if not live:
        raise NoSpeech("כל הקולות מושתקים או ריקים. יש להשמיע לפחות קול אחד")
    n = int(min(max(k["end"] for c in live for k in c["clips"]) + 0.3, max_seconds) * SR)
    tips: list[str] = []
    clean_mono, raw_sum = [], np.zeros(n, dtype=np.float32)
    noise_removed: list[float] = []
    for i, c in enumerate(live):
        progress(0.05 + 0.35 * i / len(live), f"ניקוי ההקלטה: {c['name']}")
        takes = []
        track, raw_track = np.zeros(n, dtype=np.float32), np.zeros(n, dtype=np.float32)
        for k in c["clips"]:
            raw = audio_io.load(k["path"], mono=True)
            zero = int(round((k["hint_ms"] / 1000 - k["play_from"]) * SR))
            q = quality.assess(raw, role="accompaniment")
            where = f"{c['name']}, {int(k['start'] // 60)}:{int(k['start'] % 60):02d}"
            for problem in q["problems"] if len(raw) > 4 * SR else []:  # too little to judge in a shorter one
                tips.append(f"{where}: {SPOKEN.get(problem, problem)}")
            if q["snr_db"] < 18 and len(raw) > 8 * SR:
                tips.append(f"{where}: יש רעש רקע מורגש. כדאי להקליט בחדר שקט, עם שטיח ווילונות.")
            done, report = cleanup.clean_vocal(raw, None, doc["noise_reduction"])
            noise_removed.append(report["noise_reduction_db"])
            takes.append((done, zero, k, mix.active_rms_db(done[max(0, int(k["start"] * SR) + zero): max(0, int(k["end"] * SR) + zero)])))
            place(raw_track, raw, zero, k)
        # Many short takes are never equally loud: bring each to the narrator's usual level, so they sound like one.
        usual = float(np.median([level for *_, level in takes if level > -60] or [0]))
        for done, zero, k, level in takes:
            gain = float(np.clip(usual - level, -9, 9)) if level > -60 else 0.0
            place(track, done * 10 ** (gain / 20), zero, k)
        clean_mono.append(track)
        raw_sum += raw_track * c["volume"]
    hop = int(0.02 * SR)
    speech = np.any([_speaking(x, hop) for x in clean_mono], axis=0)
    if not speech.any() or max(float(np.abs(x).max()) for x in clean_mono) < 0.003:
        raise NoSpeech("לא נמצא דיבור בהקלטה. ודאו שנבחר המיקרופון הנכון ודברו קרוב יותר אליו")

    # Sounds: what each cue plays, and from when to when on the recording's time line.
    speech_end = n / SR
    cues = []
    for cue in doc["cues"]:
        key = cue["sound"]
        if key in sounds.LIBRARY:
            _, category, loops = sounds.LIBRARY[key]
            sound = sounds.render(key)
        elif key.startswith("asset:") and key[6:] in own_sounds:
            category, loops = "own", False
            sound = audio_io.load(own_sounds[key[6:]], mono=False)
            sound = sound * 10 ** ((VOICE_DB - mix.active_rms_db(sound)) / 20)
        else:
            tips.append("אחד הצלילים שהוספת כבר לא קיים, ולכן דילגנו עליו.")
            continue
        natural = len(sound) / SR
        end = cue["start"] + (cue["length"] or natural) if cue["length"] or not loops else max(speech_end + 2.5, cue["start"] + 4)
        cues.append((cue, category, sound, cue["start"], min(end, max_seconds), loops))

    active = speech.copy()
    for cue, category, sound, start, end, loops in cues:
        if not loops and end - start < 12:  # a short effect placed in a pause needs that pause
            active[int(start * SR / hop): int(end * SR / hop) + 1] = True
    parts = _kept_parts(active, hop, n, doc["longest_pause"])
    saved = (n - sum(b - a for a, b in parts)) / SR

    last = max([_moved(speech_end, parts)] + [_moved(e, parts) for *_, e, _ in cues])
    total = int(min(last, max_seconds) * SR)
    voice = np.zeros((total, 2), dtype=np.float32)
    for i, (c, x) in enumerate(zip(live, clean_mono)):
        progress(0.42 + 0.33 * i / len(live), f"עיצוב הקול: {c['name']}")
        styled = apply_style(_cut(x, parts), c.get("voice") or "natural")
        m = min(total, len(styled))
        voice[:m] += styled[:m] * mix.pan(np.ones(1, dtype=np.float32), c["pan"])[0] * np.sqrt(2) * c["volume"]

    progress(0.78, "הוספת מוזיקה ואפקטים")
    spoken = np.zeros(total // hop + 1, dtype=bool)
    level = _speaking(voice.mean(axis=1), hop)
    spoken[: len(level)] = level
    curve = np.interp(np.arange(total), np.arange(len(spoken)) * hop + hop / 2, _speech_curve(spoken, hop)).astype(np.float32)
    duck = 10 ** (-16 * float(doc["ducking"]) * curve / 20)
    bed = np.zeros((total, 2), dtype=np.float32)
    for cue, category, sound, start, end, _ in cues:
        gain = sounds.gain(category) * cue["volume"] * doc["sounds_volume"]
        _add_cue(bed, sound, _moved(start, parts), _moved(end, parts), cue, duck * gain if cue["duck"] else gain)

    progress(0.88, "עוצמה אחידה וסיום")
    target = LOUDNESS[doc["loudness"]]
    final = finish(voice + bed, target)
    before = np.zeros((total, 2), dtype=np.float32)
    raw_cut = _cut(raw_sum, parts)[:total]
    before[: len(raw_cut)] = raw_cut[:, None]
    before = finish(before, target)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {"mix": out_dir / "mix.flac", "before": out_dir / "before.flac"}
    audio_io.save_flac(outputs["mix"], final)
    audio_io.save_flac(outputs["before"], before)

    fixes = []
    if max(noise_removed) > 1:
        fixes.append(f"הפחתנו רעשי רקע בכ־{max(noise_removed):.0f} dB.")
    if saved > 0.5:
        fixes.append(f"קיצרנו שתיקות ארוכות: הקובץ קצר יותר ב־{saved:.0f} שניות.")
    fixes.append("איזנו את עוצמת הדיבור, כך שכל המילים נשמעות." if len(live) == 1 else f"איזנו {len(live)} קולות לעוצמה אחת.")
    if cues:
        fixes.append(f"שילבנו {len(cues)} צלילים" + (", שנחלשים בזמן הדיבור." if doc["ducking"] and any(c[0]["duck"] for c in cues) else "."))
    fixes.append(f"כיוונו את הקובץ לעוצמה מקובלת ({target:.0f} LUFS).")
    progress(1.0, "הסתיים")
    return {"outputs": outputs, "report": {
        "fixes": fixes, "tips": list(dict.fromkeys(tips))[:6] or ["הקלטה נקייה וברורה. המשיכו כך."],
        "cost": {"compute_seconds": round(time.perf_counter() - t0, 2), "song_seconds": round(total / SR, 1)}}}

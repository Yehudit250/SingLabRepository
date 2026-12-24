"""Arrangement tools.

- fill_missing: the user sings one verse and one chorus; copy them to every other verse/chorus.
- render: build a shorter/longer backing track from a sequence of sections (cuts on bar lines).
- remap: move chords, beats, vocal entries and sections onto the new timeline.
"""

import numpy as np

from . import SR
from .quality import frame_rms_db

FRAME_S = 0.05


def _activity(vocal: np.ndarray, sr: int) -> tuple[np.ndarray, float]:
    db = frame_rms_db(vocal, sr, FRAME_S)
    loud = float(np.percentile(db, 97))
    threshold = max(loud - 26, -55)
    return db > threshold, threshold


def section_activity(vocal: np.ndarray, sections: list[dict], sr: int = SR) -> list[float]:
    active, _ = _activity(vocal, sr)
    out = []
    for sec in sections:
        a, b = int(sec["start"] / FRAME_S), max(int(sec["start"] / FRAME_S) + 1, int(sec["end"] / FRAME_S))
        out.append(float(active[a:b].mean()) if a < len(active) else 0.0)
    return out


def _fade(seg: np.ndarray, n_in: int, n_out: int) -> np.ndarray:
    seg = seg.copy()
    if n_in:
        seg[:n_in] *= np.sin(np.linspace(0, np.pi / 2, n_in)) ** 2
    if n_out:
        seg[-n_out:] *= np.cos(np.linspace(0, np.pi / 2, n_out)) ** 2
    return seg


def fill_missing(vocal: np.ndarray, sections: list[dict], beat_seconds: float | None,
                 kinds: tuple[str, ...] = ("verse", "chorus"), sr: int = SR,
                 targets: set[int] | None = None, chosen: dict[int, int] | None = None,
                 wipe: set[int] = frozenset()) -> tuple[np.ndarray, list[dict]]:
    """Copy a sung occurrence of each kind into the occurrences that were left silent.

    targets: section indexes that may be filled automatically (None: all).
    chosen: {section: section to copy from}, decided by the user. Replaces whatever was sung there.
    wipe: chosen sections to empty even when this voice has nothing to copy (another singer's copy goes there).
    """
    if not sections:
        return vocal, []
    activity = section_activity(vocal, sections, sr)
    active, _ = _activity(vocal, sr)
    out = vocal.copy()
    filled = []
    pad = int((beat_seconds or 0.5) * sr)  # pickup notes before / held notes after a section
    fade = int(0.015 * sr)

    def silent(a: int, b: int) -> bool:
        a, b = max(0, a), min(len(out), b)
        if b <= a:
            return True
        fa, fb = int(a / sr / FRAME_S), max(int(a / sr / FRAME_S) + 1, int(b / sr / FRAME_S))
        return not active[fa:fb].any()

    def copy(source: int, target: int) -> None:
        src, tgt = sections[source], sections[target]
        s0, s1 = int(src["start"] * sr), int(src["end"] * sr)
        t0, t1 = int(tgt["start"] * sr), int(tgt["end"] * sr)
        length = min(s1 - s0, t1 - t0)
        pre = pad if (not silent(s0 - pad, s0) and silent(t0 - pad, t0) and s0 - pad >= 0 and t0 - pad >= 0) else 0
        post = pad if (not silent(s0 + length, s0 + length + pad) and silent(t0 + length, t0 + length + pad)) else 0
        a, b = s0 - pre, min(len(vocal), s0 + length + post)
        seg = _fade(vocal[a:b], fade, int(0.06 * sr))
        dst = t0 - pre
        end = min(len(out), dst + len(seg))
        out[dst:end] += seg[: end - dst]
        filled.append({"kind": tgt["kind"], "occurrence": occurrence(target), "start": tgt["start"],
                       "from_kind": src["kind"], "from_occurrence": occurrence(source), "from_start": src["start"]})

    def occurrence(i: int) -> int:
        return sum(1 for sec in sections[: i + 1] if sec["kind"] == sections[i]["kind"])

    chosen = chosen or {}
    for i in chosen:  # empty every replaced section before anything is copied into the song
        if activity[chosen[i]] > 0.12 or i in wipe:
            a, b = int(sections[i]["start"] * sr), min(len(out), int(sections[i]["end"] * sr))
            f = min(fade, max(0, b - a) // 2)
            keep = np.zeros(max(0, b - a), dtype=np.float32)
            if f:
                keep[:f], keep[-f:] = np.linspace(1, 0, f), np.linspace(0, 1, f)
            out[a:b] *= keep
    for kind in kinds:
        idx = [i for i, sec in enumerate(sections) if sec["kind"] == kind]
        sung = [i for i in idx if activity[i] > 0.12]
        if not sung or len(idx) < 2:
            continue
        for i in idx:
            if i not in sung and i not in chosen and (targets is None or i in targets):
                copy(sung[0], i)
    for target, source in chosen.items():
        if activity[source] > 0.12:
            copy(source, target)
    return out, filled


# ---------- arrangement ----------

def render(audio: np.ndarray, sections: list[dict], order: list[int], sr: int = SR,
           crossfade_s: float = 0.03) -> tuple[np.ndarray, list[tuple[float, float, float]]]:
    """Concatenate sections (bar-aligned) with short equal-power crossfades. Timing stays exact.

    Returns (audio, mapping) where mapping = [(src_start, src_end, dst_start)] in seconds.
    """
    xf = int(crossfade_s * sr)
    lengths = [int(round(sections[i]["end"] * sr)) - int(round(sections[i]["start"] * sr)) for i in order]
    total = sum(lengths) + xf
    out = np.zeros((total,) + audio.shape[1:], dtype=np.float32)
    shape = (-1,) + (1,) * (audio.ndim - 1)
    mapping = []
    pos = 0
    for k, (i, length) in enumerate(zip(order, lengths)):
        s0 = int(round(sections[i]["start"] * sr))
        chunk = audio[s0: min(len(audio), s0 + length + xf)].astype(np.float32).copy()
        if k > 0:  # fade in over the previous chunk's tail
            chunk[:xf] *= (np.sin(np.linspace(0, np.pi / 2, xf)) ** 2).reshape(shape)[: len(chunk[:xf])]
        tail = chunk[length:]
        if len(tail):
            chunk[length:] *= (np.cos(np.linspace(0, np.pi / 2, len(tail))) ** 2).reshape(shape)
        end = min(total, pos + len(chunk))
        out[pos:end] += chunk[: end - pos]
        mapping.append((sections[i]["start"], sections[i]["end"], pos / sr))
        pos += length
    return out[: pos + xf], mapping


def _map_spans(spans: list[dict], mapping, extra=lambda s: {}) -> list[dict]:
    out = []
    for s0, s1, d0 in mapping:
        for sp in spans:
            a, b = max(sp["start"], s0), min(sp["end"], s1)
            if b - a > 0.05:
                out.append({**sp, "start": round(a - s0 + d0, 3), "end": round(b - s0 + d0, 3), **extra(sp)})
    return out


def remap(original: dict, sections: list[dict], order: list[int], mapping) -> dict:
    """Original-timeline analysis -> arranged-timeline chords, beats, vocal entries and sections."""
    chords = _map_spans(original.get("chords", []), mapping)
    merged: list[dict] = []
    for c in chords:
        if merged and merged[-1]["name"] == c["name"] and abs(merged[-1]["end"] - c["start"]) < 0.05:
            merged[-1]["end"] = c["end"]
        else:
            merged.append(c)
    beats = []
    for s0, s1, d0 in mapping:
        beats += [round(b - s0 + d0, 3) for b in original.get("tempo", {}).get("beats", []) if s0 <= b < s1]
    tempo = {**original.get("tempo", {}), "beats": beats}

    vocal_entry = None
    ve = original.get("vocal_entry")
    if ve:
        secs = _map_spans(ve.get("sections", []), mapping)
        joined: list[dict] = []
        for s in secs:
            if joined and s["start"] - joined[-1]["end"] < 0.3:
                joined[-1]["end"] = s["end"]
            else:
                joined.append({"start": s["start"], "end": s["end"]})
        if joined:
            first = joined[0]["start"]
            vocal_entry = {"start": first, "sections": joined,
                           "beats_before": int(sum(1 for b in beats if b < first - 0.05)),
                           "beat_seconds": ve.get("beat_seconds")}
    structure = []
    for (s0, s1, d0), i in zip(mapping, order):
        structure.append({**sections[i], "start": round(d0, 3), "end": round(d0 + s1 - s0, 3), "source": i})
    duration = round(mapping[-1][2] + mapping[-1][1] - mapping[-1][0], 2) if mapping else 0.0
    return {"chords": merged, "tempo": tempo, "vocal_entry": vocal_entry, "structure": structure, "duration": duration}


SHORT_REST = 4.0  # seconds; what is left of a part next to a marked one, and is too short to be a part itself


def mark(sections: list[dict], order: list[int], start: float, end: float, kind: str) -> tuple[list[dict], list[int]]:
    """The user says what start..end of the song is. -> (sections, order), playing exactly the same music.

    Sections are places in the original song and may be played more than once: a repeat gets the same name.
    """
    sections = [dict(s) for s in sections]
    order = list(order)

    def places() -> list[tuple[int, float, float]]:
        out, at = [], 0.0
        for i in order:
            length = sections[i]["end"] - sections[i]["start"]
            out.append((i, at, at + length))
            at += length
        return out

    def cut(t: float) -> None:
        for i, a, b in places():
            if a + 0.5 <= t <= b - 0.5:
                middle = round(sections[i]["start"] + t - a, 3)
                sections.insert(i + 1, {**sections[i], "start": middle})
                sections[i] = {**sections[i], "end": middle}
                moved = [k + 1 if k > i else k for k in order]
                order[:] = [n for k in moved for n in ((k, k + 1) if k == i else (k,))]
                return

    def join(i: int) -> bool:
        """Section i and the one after it become one, when they are always played one after the other."""
        if i + 1 >= len(sections):
            return False
        pairs = [k + 1 < len(order) and order[k + 1] == i + 1 for k, n in enumerate(order) if n == i]
        if not pairs or not all(pairs) or order.count(i + 1) != len(pairs):
            return False
        sections[i] = {**sections[i], "end": sections[i + 1]["end"]}
        del sections[i + 1]
        order[:] = [n - 1 if n > i else n for n in order if n != i + 1]
        return True

    cut(start)
    cut(end)
    chosen = {i for i, a, b in places() if start <= (a + b) / 2 <= end}
    for i in chosen:
        sections[i] = {**sections[i], "kind": kind, "group": None, "marked": True}
    i = 0
    while i < len(sections) - 1:
        if not (sections[i].get("marked") and sections[i + 1].get("marked") and join(i)):
            i += 1
    # Crumbs on both sides go to the part beyond them.
    i = 0
    while i < len(sections):
        s = sections[i]
        crumb = not s.get("marked") and s["end"] - s["start"] < SHORT_REST
        if crumb and i > 0 and i + 1 < len(sections) and sections[i + 1].get("marked") and not sections[i - 1].get("marked") and join(i - 1):
            continue
        if crumb and i > 0 and i + 1 < len(sections) and sections[i - 1].get("marked") and not sections[i + 1].get("marked"):
            name = {k: sections[i + 1].get(k) for k in ("kind", "group")}
            if join(i):
                sections[i].update(name)
        i += 1
    for s in sections:
        s.pop("marked", None)
    return sections, order


def timeline(sections: list[dict], order: list[int]) -> list[dict]:
    """The parts in the order they are heard."""
    out, at = [], 0.0
    for i in order:
        length = sections[i]["end"] - sections[i]["start"]
        out.append({**sections[i], "start": round(at, 3), "end": round(at + length, 3), "source": i})
        at += length
    return out

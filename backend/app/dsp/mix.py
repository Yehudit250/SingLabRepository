"""Levels, panning and the final stereo mix (the vocal effects live in effects.py)."""

from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import SR, effects
from .quality import frame_rms_db


def active_rms_db(x: np.ndarray, sr: int = SR) -> float:
    db = frame_rms_db(x if x.ndim == 1 else x.mean(axis=1), sr, 0.05)
    loud = db[db > db.max() - 30]
    return float(np.mean(loud)) if loud.size else -120.0


def pan(x: np.ndarray, position: float) -> np.ndarray:
    """position -1 (left) .. 1 (right), constant power."""
    angle = (position + 1) * np.pi / 4
    return np.stack([x * np.cos(angle), x * np.sin(angle)], axis=1).astype(np.float32)


def master(mix: np.ndarray, ceiling_db: float = -1.0) -> np.ndarray:
    peak = np.abs(mix).max()
    ceiling = 10 ** (ceiling_db / 20)
    if peak > ceiling:
        # soft-knee: compress only the top, then normalise
        knee = ceiling * 0.8
        mag = np.abs(mix)
        over = mag > knee
        mix = mix.copy()
        mix[over] = np.sign(mix[over]) * (knee + (ceiling - knee) * np.tanh((mag[over] - knee) / (ceiling - knee)))
        peak = np.abs(mix).max()
        if peak > ceiling:
            mix *= ceiling / peak
    return mix.astype(np.float32)


def choir_bus(parts: list[tuple[np.ndarray, float]]) -> np.ndarray | None:
    """All choir copies panned into one stereo track (processed once by the vocal chain)."""
    if not parts:
        return None
    bus = np.sum([pan(v, position) for v, position in parts], axis=0)
    return (bus / np.sqrt(len(parts))).astype(np.float32)


# Per role: level under the lead (dB), and how much goes to the reverb and to the delay.
ROLE_MIX = {"lead": (0.0, 1.0, 1.0), "harmony": (-5.0, 0.7, 0.35), "choir": (-5.0, 1.1, 0.0),
            "accompaniment": (-4.0, 0.3, 0.0)}


def range_gain(n: int, ranges: list, sr: int = SR, fade_s: float = 0.08) -> np.ndarray | None:
    """1 inside the chosen parts of the song and 0 outside, with short fades. None: no parts chosen, all of it."""
    if not ranges:
        return None
    gain = np.zeros(n, dtype=np.float32)
    joined: list[list[float]] = []
    for start, end in sorted(ranges):
        if joined and start <= joined[-1][1] + 0.05:  # neighbouring parts are one: no dip between them
            joined[-1][1] = max(joined[-1][1], end)
        else:
            joined.append([start, end])
    for start, end in joined:
        a, b = max(0, int(start * sr)), min(n, int(end * sr))
        if b <= a:
            continue
        piece = np.ones(b - a, dtype=np.float32)
        fade = min(int(fade_s * sr), (b - a) // 2)
        if fade:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)
            piece[:fade] = ramp if a else 1
            piece[-fade:] = ramp[::-1] if b < n else 1
        gain[a:b] = np.maximum(gain[a:b], piece)
    return gain


def mix_song(backing: np.ndarray, tracks: list[dict], harmonies: list[tuple[np.ndarray, float]],
             settings: dict, sr: int = SR, process_vocal: bool = True,
             choir: np.ndarray | None = None, bpm: float | None = None) -> np.ndarray:
    """backing: (n, 2). tracks: recorded channels {audio (n,), role, volume, pan, muted, anchor}.

    harmonies (mono) and choir (stereo bus from choir_bus()) were made from the voice of the `anchor` channel,
    and follow its level. process_vocal=False gives the honest "before" version: the raw voices, no effects at all.
    """
    n = len(backing)
    live = [t for t in tracks if not t["muted"] and t["volume"] > 0]
    if not any(t.get("anchor") for t in live):
        harmonies, choir = [], None
    voices = [t["audio"] for t in live] + [voice for voice, _ in harmonies] + ([choir] if choir is not None else [])
    dry = [t["role"] == "accompaniment" for t in live] + [False] * (len(voices) - len(live))
    if process_vocal and voices:
        # The voices are independent: run their effect chains in parallel (numpy / scipy release the GIL).
        with ThreadPoolExecutor(max_workers=min(4, len(voices))) as pool:
            done = list(pool.map(lambda v, d: v if d else effects.vocal_chain(v, settings, sr), voices, dry))
    else:
        done = voices
    harm_proc = done[len(live): len(live) + len(harmonies)]
    target = active_rms_db(backing, sr) + settings.get("vocal_db", 1.0)

    # Every channel is matched to the same loudness, so its volume control means the same for every singer.
    gains = []
    for t, audio in zip(live, done):
        level = active_rms_db(audio, sr)
        gains.append(10 ** ((target + ROLE_MIX[t["role"]][0] - level) / 20) if level > -100 else 1.0)
    leads = [i for i, t in enumerate(live) if t["role"] == "lead"]
    if len(leads) > 1:  # singing together must not be louder than singing alone
        together = active_rms_db(np.sum([done[i] * gains[i] for i in leads], axis=0), sr)
        for i in leads:
            gains[i] *= min(1.0, 10 ** ((target - together) / 20))

    vocal_bus = np.zeros((n, 2), dtype=np.float32)
    send = np.zeros(n, dtype=np.float32)        # what feeds the reverb
    echo_send = np.zeros(n, dtype=np.float32)   # what feeds the delay (mostly the lead: clearer)
    anchor_gain = 1.0
    for t, audio, gain in zip(live, done, gains):
        if t.get("anchor"):
            anchor_gain = gain
        v = audio * gain * t["volume"]
        _, to_reverb, to_delay = ROLE_MIX[t["role"]]
        vocal_bus += pan(v, t["pan"])
        send += v * to_reverb
        echo_send += v * to_delay
    only_harmony = range_gain(n, settings.get("harmony_ranges") or [], sr)
    only_choir = range_gain(n, settings.get("choir_ranges") or [], sr)
    for v, (_, position) in zip(harm_proc, harmonies):
        if only_harmony is not None:
            v = v[:n] * only_harmony
        v = v * anchor_gain * settings.get("harmony_volume", 0.45)
        vocal_bus += pan(v, position)
        send += v * 0.7
        echo_send += v * 0.35
    if choir is not None:
        # Together the copies sit just under the lead. More reverb = more "hall".
        c = done[-1] * anchor_gain * settings.get("choir_volume", 0.5) * 1.3
        if only_choir is not None:
            c = c[:n] * only_choir[:, None]
        vocal_bus += c[:n]
        send += c[:n].mean(axis=1) * 1.6
    if process_vocal and voices:
        space = effects.reverb(send, settings.get("reverb", 0.3), settings.get("reverb_type", "plate"), sr)
        echoes = effects.delay(echo_send, settings.get("delay", 0.0), settings.get("delay_time", "1/8"), bpm, sr)
        vocal_bus = vocal_bus + space[:n] + echoes[:n]
    out = backing * settings.get("backing_volume", 1.0) + vocal_bus[:n]
    return master(out)

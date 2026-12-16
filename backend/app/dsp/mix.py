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


def mix_song(backing: np.ndarray, lead: np.ndarray, harmonies: list[tuple[np.ndarray, float]],
             settings: dict, sr: int = SR, process_vocal: bool = True,
             choir: np.ndarray | None = None, bpm: float | None = None) -> np.ndarray:
    """backing: (n, 2). lead / harmonies: mono (n,). choir: stereo bus (n, 2) from choir_bus().

    process_vocal=False gives the honest "before" version: the raw voice, no effects at all.
    """
    n = len(backing)
    # The voices are independent: run their effect chains in parallel (numpy / scipy release the GIL).
    jobs = [lead] + [voice for voice, _ in harmonies] + ([choir] if choir is not None else [])
    if process_vocal:
        with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
            done = list(pool.map(lambda v: effects.vocal_chain(v, settings, sr), jobs))
    else:
        done = jobs
    lead_proc, harm_proc = done[0], done[1: 1 + len(harmonies)]
    choir_proc = done[-1] if choir is not None else None
    backing_db = active_rms_db(backing, sr)
    lead_db = active_rms_db(lead_proc, sr)
    lead_gain = 10 ** ((backing_db + settings.get("vocal_db", 1.0) - lead_db) / 20) if lead_db > -100 else 1.0
    dry_lead = lead_proc * lead_gain
    vocal_bus = pan(dry_lead, 0)
    send = dry_lead.copy()          # what feeds the reverb
    echo_send = dry_lead.copy()     # what feeds the delay (mostly the lead: clearer)
    for v, (_, position) in zip(harm_proc, harmonies):
        v = v * lead_gain * settings.get("harmony_volume", 0.45)
        vocal_bus += pan(v, position)
        send = send + v * 0.7
        echo_send = echo_send + v * 0.35
    if choir_proc is not None:
        # Together the copies sit just under the lead. More reverb = more "hall".
        c = choir_proc * lead_gain * settings.get("choir_volume", 0.5) * 1.3
        vocal_bus += c[:n]
        send = send + c[:n].mean(axis=1) * 1.6
    if process_vocal:
        space = effects.reverb(send, settings.get("reverb", 0.3), settings.get("reverb_type", "plate"), sr)
        echoes = effects.delay(echo_send, settings.get("delay", 0.0), settings.get("delay_time", "1/8"), bpm, sr)
        vocal_bus = vocal_bus + space[:n] + echoes[:n]
    out = backing * settings.get("backing_volume", 1.0) + vocal_bus[:n]
    return master(out)

"""Backing-track creation: split a full song into accompaniment and vocals.

Uses Demucs (Meta, MIT licence - commercial use allowed) through its Python API.
Kept behind this module so the model can be swapped without touching the rest.
"""

import os
import threading
from pathlib import Path
from typing import Callable

import numpy as np

from . import SR, audio_io

QUALITY_MODELS = {
    "high": "htdemucs",        # hybrid transformer, ~1x real time on a laptop CPU
    "max": "htdemucs_ft",      # 4 fine-tuned models, cleanest result, ~4x slower
}

_models: dict = {}
_lock = threading.Lock()


class SeparationUnavailable(RuntimeError):
    pass


def available() -> bool:
    """Cheap check (does not import PyTorch)."""
    from importlib.util import find_spec
    return find_spec("demucs") is not None and find_spec("torch") is not None


def _model(name: str):
    with _lock:
        if name not in _models:
            try:
                import torch
                from demucs.pretrained import get_model
            except ImportError as exc:
                raise SeparationUnavailable("רכיב יצירת הפלייבק אינו מותקן בשרת (demucs)") from exc
            torch.set_num_threads(max(1, os.cpu_count() or 1))
            model = get_model(name)
            model.eval()
            _models[name] = model
        return _models[name]


def separate(path: Path, quality: str, progress: Callable[[float], None]) -> dict:
    """Return {"backing": (n,2), "vocals": (n,2)} at SR."""
    import torch
    from demucs.apply import apply_model

    model = _model(QUALITY_MODELS.get(quality, QUALITY_MODELS["high"]))
    mix = audio_io.load(path, sr=model.samplerate, mono=False)
    n = len(mix)
    wav = torch.from_numpy(np.ascontiguousarray(mix.T))
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8

    def on_chunk(d: dict) -> None:
        if d.get("state") != "end":
            return
        models = max(1, d.get("models", 1))
        done = (d.get("model_idx_in_bag", 0) + min(1.0, (d.get("segment_offset", 0) + 1) / n)) / models
        progress(min(0.99, done))

    with torch.no_grad():
        sources = apply_model(model, ((wav - mean) / std)[None], shifts=1, split=True, overlap=0.25,
                              device="cpu", callback=on_chunk)[0]
    sources = (sources * std + mean).numpy()
    v = model.sources.index("vocals")
    vocals = sources[v].T
    backing = np.sum([sources[i] for i in range(len(model.sources)) if i != v], axis=0).T
    if model.samplerate != SR:
        raise SeparationUnavailable("Unexpected model sample rate")
    return {"backing": backing.astype(np.float32), "vocals": vocals.astype(np.float32)}

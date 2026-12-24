"""Backing-track creation with a trained model (Demucs, open source, MIT licence), running on this computer.

The songs are never sent anywhere. The model file (about 80 MB) is downloaded once and kept with the server's data;
after that no internet is needed. `separation.py` does the same job with plain signal processing and is the backup.

Only the network that was tuned for vocals is used. The backing track is the song minus that voice, so the
instruments themselves are not rebuilt by the model.
"""

import hashlib
import threading
import urllib.request
from pathlib import Path
from typing import Callable

import numpy as np

from . import SR, audio_io
from .separation import is_stereo

SIGNATURE, CHECKSUM = "04573f0d", "f3cf25b2"  # the vocals network of "htdemucs_ft"
FILE = f"{SIGNATURE}-{CHECKSUM}.th"
URL = f"https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/{FILE}"
OVERLAP = 0.25

_model = None
_lock = threading.Lock()


def _intact(path: Path) -> bool:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest().startswith(CHECKSUM)


def _load(folder: Path):
    """The network, ready to use. Raises when it is missing and cannot be downloaded."""
    global _model
    with _lock:
        if _model is None:
            from demucs.pretrained import get_model

            folder.mkdir(parents=True, exist_ok=True)
            path = folder / FILE
            if not path.exists():
                part = path.with_suffix(".part")
                with urllib.request.urlopen(URL, timeout=60) as source, part.open("wb") as target:
                    while block := source.read(1 << 20):
                        target.write(block)
                if not _intact(part):
                    part.unlink()
                    raise RuntimeError("the downloaded separation model is damaged")
                part.replace(path)
            _model = get_model(SIGNATURE, repo=folder)
        return _model


def separate(path: Path, progress: Callable[[float], None], folder: Path) -> dict:
    """Same result as separation.separate. `folder` is where the model file is kept."""
    import torch
    from demucs.apply import apply_model

    model = _load(folder)
    mix = audio_io.load(path, mono=False)
    if not np.any(mix):
        raise ValueError("הקובץ שקט לגמרי")
    assert model.samplerate == SR
    middle = mix.mean(axis=1)
    offset, scale = float(middle.mean()), float(middle.std()) + 1e-8
    step = (1 - OVERLAP) * float(model.segment) * SR
    parts, done = max(1, int(np.ceil(len(mix) / step))), 0

    def tick(state: dict) -> None:
        nonlocal done
        if state.get("state") == "end":
            done += 1
            progress(min(0.99, done / parts))

    song = torch.from_numpy((mix.T - offset) / scale).float()[None]
    with torch.inference_mode():
        out = apply_model(model, song, shifts=0, split=True, overlap=OVERLAP, callback=tick)
    vocals = (out[0, model.sources.index("vocals")].numpy().T * scale).astype(np.float32)
    return {"backing": mix - vocals, "vocals": vocals, "words": vocals.mean(axis=1), "stereo": is_stereo(mix)}

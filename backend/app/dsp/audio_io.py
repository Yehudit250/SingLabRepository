from math import gcd
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from . import SR


def load(path: Path, sr: int = SR, mono: bool = True) -> np.ndarray:
    """Load any supported file (WAV/MP3/FLAC/OGG) as float32 at `sr`.

    mono=True -> shape (n,), otherwise shape (n, 2).
    """
    data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    if rate != sr:
        g = gcd(int(rate), sr)
        data = resample_poly(data, sr // g, int(rate) // g, axis=0).astype(np.float32)
    if mono:
        return data.mean(axis=1).astype(np.float32)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    return np.ascontiguousarray(data[:, :2], dtype=np.float32)


def duration(path: Path) -> float:
    return float(sf.info(str(path)).duration)


def save_wav(path: Path, data: np.ndarray, sr: int = SR) -> None:
    sf.write(str(path), np.clip(data, -1.0, 1.0), sr, format="WAV", subtype="PCM_16")


def save_flac(path: Path, data: np.ndarray, sr: int = SR) -> None:
    """Lossless and about half the size of WAV: keeps storage (and the user's disk quota) small."""
    sf.write(str(path), np.clip(data, -1.0, 1.0), sr, format="FLAC", subtype="PCM_16")


def flac_bytes(data: np.ndarray, sr: int = SR) -> bytes:
    import io

    buf = io.BytesIO()
    sf.write(buf, np.clip(data, -1.0, 1.0), sr, format="FLAC", subtype="PCM_16")
    return buf.getvalue()


def to_wav_bytes(path: Path) -> bytes:
    """Any stored audio file as WAV bytes (for the WAV export)."""
    if path.suffix.lower() == ".wav":
        return path.read_bytes()
    import io

    data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    buf = io.BytesIO()
    sf.write(buf, data, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def encode_mp3(data: np.ndarray, sr: int = SR, bitrate: int = 192) -> bytes:
    import lameenc

    if data.ndim == 1:
        data = np.stack([data, data], axis=1)
    pcm = (np.clip(data, -1.0, 1.0) * 32767).astype("<i2")
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(bitrate)
    encoder.set_in_sample_rate(sr)
    encoder.set_channels(2)
    encoder.set_quality(2)
    return bytes(encoder.encode(pcm.tobytes()) + encoder.flush())


def fit_length(x: np.ndarray, n: int) -> np.ndarray:
    if len(x) >= n:
        return x[:n]
    pad = [(0, n - len(x))] + [(0, 0)] * (x.ndim - 1)
    return np.pad(x, pad)


def id3_tag(title: str, cover: bytes | None = None, cover_mime: str = "image/jpeg") -> bytes:
    """A minimal ID3v2.3 tag: song title and (optionally) the cover picture, shown by music players."""
    import struct

    def frame(frame_id: str, data: bytes) -> bytes:
        return frame_id.encode("ascii") + struct.pack(">I", len(data)) + b"\x00\x00" + data

    frames = frame("TIT2", b"\x01" + title.encode("utf-16"))  # 1 = UTF-16 with BOM (Hebrew)
    frames += frame("TSSE", b"\x00SingLab")
    if cover:
        # encoding 0, MIME, picture type 3 (front cover), empty description, image data
        frames += frame("APIC", b"\x00" + cover_mime.encode("ascii") + b"\x00\x03\x00" + cover)
    n = len(frames)
    size = bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])  # syncsafe
    return b"ID3\x03\x00\x00" + size + frames

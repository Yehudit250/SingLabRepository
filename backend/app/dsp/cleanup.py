"""Noise, reverb and playback-bleed reduction (spectral, single STFT pass)."""

import numpy as np
from scipy.ndimage import uniform_filter
from scipy.signal import butter, istft, sosfiltfilt, stft

from . import SR

N_FFT = 2048
HOP = 512


def highpass(x: np.ndarray, sr: int = SR, cutoff: float = 80.0) -> np.ndarray:
    sos = butter(4, cutoff, "highpass", fs=sr, output="sos")
    return sosfiltfilt(sos, x).astype(np.float32)


def _stft(x: np.ndarray, sr: int) -> np.ndarray:
    return stft(x, fs=sr, nperseg=N_FFT, noverlap=N_FFT - HOP)[2]


def clean_vocal(vocal: np.ndarray, backing: np.ndarray | None, strength: float, sr: int = SR) -> tuple[np.ndarray, dict]:
    """Return (cleaned vocal, report). `backing` must already be time-aligned to `vocal`."""
    n = len(vocal)
    x = highpass(vocal, sr)
    if strength <= 0:
        return x, {"noise_reduction_db": 0.0, "bleed_reduced": False, "dereverb": False}
    Z = _stft(x, sr)
    mag = np.abs(Z) + 1e-9
    power = mag ** 2
    gain = np.ones_like(mag)

    # 1. Stationary noise: profile from the quietest frames.
    frame_power = power.mean(axis=0)
    quiet = frame_power <= np.percentile(frame_power, 10)
    if quiet.sum() < 3:
        quiet = np.argsort(frame_power)[:3]
    noise_mag = np.median(mag[:, quiet], axis=1, keepdims=True)
    gain *= np.maximum(1 - strength * 1.6 * noise_mag / mag, 0.06 + 0.3 * (1 - strength))

    # 2. Playback bleed (when the user recorded without headphones).
    bleed_reduced = False
    if backing is not None and np.abs(backing).max() > 1e-4:
        B = np.abs(_stft(highpass(backing[:n], sr), sr))[:, : mag.shape[1]]
        if B.shape[1] < mag.shape[1]:
            B = np.pad(B, ((0, 0), (0, mag.shape[1] - B.shape[1])))
        significant = B > np.percentile(B, 60)
        ratio = np.where(significant, mag / (B + 1e-9), np.nan)
        with np.errstate(all="ignore"):
            alpha = np.nanpercentile(ratio, 15, axis=1)
        alpha = np.nan_to_num(np.clip(alpha, 0, 0.5), nan=0.0)[:, None]
        if float(np.median(alpha)) > 0.002:
            gain *= np.maximum(1 - strength * 1.3 * alpha * B / mag, 0.12)
            bleed_reduced = True

    # 3. Late reverberation (Lebart-style): late power predicted from 50 ms ago.
    delay = max(1, int(0.05 * sr / HOP))
    t60 = 0.35
    decay = np.exp(-2 * (3 * np.log(10) / t60) * delay * HOP / sr)
    late = np.zeros_like(power)
    late[:, delay:] = decay * power[:, :-delay]
    gain *= np.sqrt(np.maximum(1 - strength * 0.7 * late / power, 0.25))

    # Smooth the gain mask to avoid "musical noise".
    gain = uniform_filter(gain, size=(3, 3))
    y = istft(Z * gain, fs=sr, nperseg=N_FFT, noverlap=N_FFT - HOP)[1][:n].astype(np.float32)
    if len(y) < n:
        y = np.pad(y, (0, n - len(y)))

    def floor_db(sig):
        return 10 * np.log10(np.percentile(np.abs(_stft(sig, sr)).mean(axis=0) ** 2, 10) + 1e-12)

    return y, {
        "noise_reduction_db": round(float(floor_db(x) - floor_db(y)), 1),
        "bleed_reduced": bleed_reduced,
        "dereverb": True,
    }

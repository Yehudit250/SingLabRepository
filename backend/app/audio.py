import json
import shutil
import subprocess
from pathlib import Path


class AudioBackendUnavailable(RuntimeError):
    pass


def probe_audio(path: Path) -> dict:
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        command = [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                   "stream=sample_rate,channels,duration", "-of", "json", str(path)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
            if result.returncode == 0:
                streams = json.loads(result.stdout).get("streams", [])
                if streams:
                    stream = streams[0]
                    return {
                        "duration_seconds": float(stream["duration"]) if stream.get("duration") else None,
                        "sample_rate": int(stream["sample_rate"]) if stream.get("sample_rate") else None,
                        "channels": int(stream["channels"]) if stream.get("channels") else None,
                    }
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            pass
    try:
        import soundfile as sf
        info = sf.info(str(path))
        return {
            "duration_seconds": float(info.duration),
            "sample_rate": int(info.samplerate),
            "channels": int(info.channels),
        }
    except (ImportError, RuntimeError, OSError, ValueError) as exc:
        raise AudioBackendUnavailable(f"Unable to inspect audio file: {exc}") from exc


def _mix_with_ffmpeg(paths: list[Path], output: Path, gains: list[float], offsets: list[int]) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AudioBackendUnavailable("FFmpeg is not installed")
    command = [ffmpeg, "-y", "-v", "error"]
    for path in paths:
        command.extend(["-i", str(path)])
    filters = []
    labels = []
    for index, (gain, offset) in enumerate(zip(gains, offsets)):
        label = f"a{index}"
        filters.append(f"[{index}:a]volume={gain:.8f},adelay={offset}:all=1[{label}]")
        labels.append(f"[{label}]")
    filters.append("".join(labels) + f"amix=inputs={len(paths)}:duration=longest:normalize=0[out]")
    command.extend(["-filter_complex", ";".join(filters), "-map", "[out]", "-c:a", "pcm_s16le", str(output)])
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
    except subprocess.SubprocessError as exc:
        raise RuntimeError(f"FFmpeg render failed: {exc}") from exc
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "FFmpeg could not render the mix")


def _mix_with_soundfile(paths: list[Path], output: Path, gains: list[float], offsets: list[int]) -> None:
    try:
        import numpy as np
        import soundfile as sf
    except ImportError as exc:
        raise AudioBackendUnavailable("Mixing requires FFmpeg or both soundfile and numpy") from exc

    clips = []
    rates = []
    for path, gain in zip(paths, gains):
        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
        clips.append(data * gain)
        rates.append(int(rate))
    target_rate = max(rates)
    for index, rate in enumerate(rates):
        if rate != target_rate:
            try:
                import librosa
            except ImportError as exc:
                raise AudioBackendUnavailable("Different sample rates require librosa or FFmpeg") from exc
            clips[index] = librosa.resample(clips[index].T, orig_sr=rate, target_sr=target_rate).T

    channels = max(clip.shape[1] for clip in clips)
    converted = []
    for clip in clips:
        if clip.shape[1] != channels:
            mono = clip.mean(axis=1, keepdims=True)
            clip = np.repeat(mono, channels, axis=1)
        converted.append(clip)
    lengths = [clip.shape[0] + round(offset * target_rate / 1000) for clip, offset in zip(converted, offsets)]
    mix = np.zeros((max(lengths), channels), dtype=np.float32)
    for clip, offset in zip(converted, offsets):
        start = round(offset * target_rate / 1000)
        mix[start:start + len(clip)] += clip
    np.clip(mix, -1.0, 1.0, out=mix)
    sf.write(str(output), mix, target_rate, format="WAV", subtype="PCM_16")


def render_mix(paths: list[Path], output: Path, gains: list[float], offsets: list[int]) -> None:
    if shutil.which("ffmpeg"):
        try:
            _mix_with_ffmpeg(paths, output, gains, offsets)
            return
        except RuntimeError as ffmpeg_error:
            try:
                _mix_with_soundfile(paths, output, gains, offsets)
                return
            except (AudioBackendUnavailable, RuntimeError, OSError, ValueError) as fallback_error:
                raise RuntimeError(f"FFmpeg render failed ({ffmpeg_error}); fallback failed ({fallback_error})") from fallback_error
    _mix_with_soundfile(paths, output, gains, offsets)

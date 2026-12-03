"""Loading call recordings into per-channel float arrays.

Order of preference:
1. soundfile (if installed): WAV, FLAC, OGG, and MP3 on recent libsndfile
2. Python's built-in ``wave`` module: PCM WAV only
3. ffmpeg on PATH: anything ffmpeg can decode
"""

from __future__ import annotations

import io
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np


class AudioError(RuntimeError):
    """Raised when a recording can't be read or doesn't fit the expected shape."""


@dataclass
class Audio:
    """Decoded audio: ``samples`` has shape (frames, channels), float32 in [-1, 1]."""

    samples: np.ndarray
    sample_rate: int
    source: str

    @property
    def channels(self) -> int:
        return self.samples.shape[1]

    @property
    def duration(self) -> float:
        return self.samples.shape[0] / float(self.sample_rate)

    def channel(self, index: int) -> np.ndarray:
        if not 0 <= index < self.channels:
            raise AudioError(
                f"{self.source} has {self.channels} channel(s); channel {index} does not exist"
            )
        return self.samples[:, index]


def _read_with_soundfile(path: Path) -> Audio | None:
    try:
        import soundfile as sf  # type: ignore
    except ImportError:
        return None
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception:  # noqa: BLE001 - fall through to the next reader
        return None
    return Audio(data, int(sr), str(path))


def _pcm_to_float(raw: bytes, sample_width: int, channels: int) -> np.ndarray:
    if sample_width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sample_width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sample_width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        ints = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        ints = np.where(ints & 0x800000, ints - 0x1000000, ints)
        data = ints.astype(np.float32) / 8388608.0
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise AudioError(f"unsupported WAV sample width: {sample_width} bytes")
    return data.reshape(-1, channels)


def _read_with_wave(path: Path) -> Audio | None:
    try:
        with wave.open(str(path), "rb") as w:
            channels = w.getnchannels()
            width = w.getsampwidth()
            sr = w.getframerate()
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError, OSError):
        return None
    return Audio(_pcm_to_float(raw, width, channels), sr, str(path))


def _read_with_ffmpeg(path: Path) -> Audio | None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    probe = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path), "-f", "wav", "-acodec", "pcm_s16le", "-"],
        capture_output=True,
        check=False,
    )
    if probe.returncode != 0 or not probe.stdout:
        return None
    with wave.open(io.BytesIO(probe.stdout), "rb") as w:
        channels = w.getnchannels()
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
    return Audio(_pcm_to_float(raw, 2, channels), sr, str(path))


def load_audio(path: str | Path) -> Audio:
    """Load a recording. Raises AudioError if no available reader can decode it."""
    p = Path(path)
    if not p.exists():
        raise AudioError(f"file not found: {p}")
    for reader in (_read_with_soundfile, _read_with_wave, _read_with_ffmpeg):
        audio = reader(p)
        if audio is not None and audio.samples.size:
            return audio
    raise AudioError(
        f"could not decode {p}. Use a PCM WAV file, or install ffmpeg or the 'soundfile' package."
    )


def _resample_linear(x: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr:
        return x
    n_out = int(round(len(x) * dst_sr / src_sr))
    t_src = np.arange(len(x)) / src_sr
    t_dst = np.arange(n_out) / dst_sr
    return np.interp(t_dst, t_src, x).astype(np.float32)


def _mono(audio: Audio) -> np.ndarray:
    return audio.samples.mean(axis=1).astype(np.float32)


def load_pair(caller_path: str | Path, agent_path: str | Path) -> tuple[np.ndarray, np.ndarray, int]:
    """Load two mono recordings (one per side) and align them to a common sample rate.

    Both files must start at the same moment of the call. Returns (caller, agent, sample_rate).
    """
    caller = load_audio(caller_path)
    agent = load_audio(agent_path)
    sr = max(caller.sample_rate, agent.sample_rate)
    c = _resample_linear(_mono(caller), caller.sample_rate, sr)
    a = _resample_linear(_mono(agent), agent.sample_rate, sr)
    n = max(len(c), len(a))
    c = np.pad(c, (0, n - len(c)))
    a = np.pad(a, (0, n - len(a)))
    return c, a, sr

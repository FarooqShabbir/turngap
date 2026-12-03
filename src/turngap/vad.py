"""Speech detection on a single channel.

The default detector is energy-based: it measures loudness in short frames, estimates the
channel's noise floor, and marks frames well above it as speech. It needs nothing beyond
numpy and works well on call recordings where each side is on its own channel.

If the optional ``webrtcvad`` package is installed, ``method="webrtc"`` uses Google's
WebRTC voice activity detector instead, which is more robust to steady background noise.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Segment:
    """A stretch of speech, in seconds from the start of the recording."""

    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class VadSettings:
    frame_ms: float = 20.0          # analysis window
    hop_ms: float = 10.0            # step between windows (sets timing resolution)
    margin_db: float = 15.0         # how far above the noise floor counts as speech
    min_level_db: float = -50.0     # never treat anything quieter than this as speech
    floor_percentile: float = 10.0  # loudness percentile used as the noise floor
    min_speech_s: float = 0.08      # drop blips shorter than this
    min_silence_s: float = 0.25     # bridge pauses shorter than this inside one utterance


def _frames_db(x: np.ndarray, sr: int, frame: int, hop: int) -> np.ndarray:
    if len(x) < frame:
        x = np.pad(x, (0, frame - len(x)))
    n = 1 + (len(x) - frame) // hop
    idx = np.arange(frame)[None, :] + hop * np.arange(n)[:, None]
    win = x[idx].astype(np.float64)
    rms = np.sqrt(np.mean(win * win, axis=1) + 1e-12)
    return 20.0 * np.log10(rms + 1e-12)


def _energy_mask(x: np.ndarray, sr: int, s: VadSettings) -> tuple[np.ndarray, float]:
    frame = max(1, int(sr * s.frame_ms / 1000))
    hop = max(1, int(sr * s.hop_ms / 1000))
    db = _frames_db(x, sr, frame, hop)
    floor = float(np.percentile(db, s.floor_percentile))
    loud = float(np.percentile(db, 95))
    spread = loud - floor
    # On clean lines use the full margin. On noisy lines, where speech is less than
    # 2 x margin above the noise, put the threshold halfway between noise and speech so
    # quieter syllables aren't lost. Below 10 dB of spread there's no clear speech at all.
    margin = s.margin_db if spread >= 2 * s.margin_db or spread < 10 else max(6.0, spread / 2)
    threshold = max(floor + margin, s.min_level_db)
    return db > threshold, hop / sr


def _webrtc_mask(x: np.ndarray, sr: int, aggressiveness: int) -> tuple[np.ndarray, float]:
    try:
        import webrtcvad  # type: ignore
    except ImportError as exc:  # pragma: no cover - depends on optional package
        raise RuntimeError("method='webrtc' needs the optional 'webrtcvad' package") from exc
    target_sr = 16000
    if sr != target_sr:
        n_out = int(round(len(x) * target_sr / sr))
        x = np.interp(np.arange(n_out) / target_sr, np.arange(len(x)) / sr, x)
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    frame_bytes = int(target_sr * 0.01) * 2  # 10 ms frames
    vad = webrtcvad.Vad(aggressiveness)
    flags = [
        vad.is_speech(pcm[i : i + frame_bytes], target_sr)
        for i in range(0, len(pcm) - frame_bytes + 1, frame_bytes)
    ]
    return np.array(flags, dtype=bool), 0.01


def _mask_to_segments(mask: np.ndarray, step: float, frame_s: float) -> list[Segment]:
    # Each frame is timed at its centre, so a segment starts at the centre of its first
    # speech frame and ends at the centre of its last one. Timing from window edges would
    # bias every gap short by roughly one window length.
    centre = frame_s / 2.0
    segments: list[Segment] = []
    start = None
    for i, active in enumerate(mask):
        if active and start is None:
            start = i
        elif not active and start is not None:
            segments.append(Segment(start * step + centre, (i - 1) * step + centre))
            start = None
    if start is not None:
        segments.append(Segment(start * step + centre, (len(mask) - 1) * step + centre))
    return segments


def _merge(segments: list[Segment], min_silence: float, min_speech: float) -> list[Segment]:
    merged: list[Segment] = []
    for seg in segments:
        if merged and seg.start - merged[-1].end < min_silence:
            merged[-1] = Segment(merged[-1].start, max(merged[-1].end, seg.end))
        else:
            merged.append(seg)
    return [s for s in merged if s.duration >= min_speech]


def detect_speech(
    x: np.ndarray,
    sr: int,
    settings: VadSettings | None = None,
    method: str = "energy",
    webrtc_aggressiveness: int = 2,
) -> list[Segment]:
    """Return the speech segments in one channel, sorted by start time."""
    s = settings or VadSettings()
    if method == "energy":
        mask, step = _energy_mask(x, sr, s)
        frame_s = s.frame_ms / 1000
    elif method == "webrtc":
        mask, step = _webrtc_mask(x, sr, webrtc_aggressiveness)
        frame_s = step
    else:
        raise ValueError(f"unknown VAD method: {method!r} (use 'energy' or 'webrtc')")
    return _merge(_mask_to_segments(mask, step, frame_s), s.min_silence_s, s.min_speech_s)

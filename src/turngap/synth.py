"""Generate a synthetic stereo call with known turn gaps.

Used by the test suite to check accuracy, and by ``turngap demo`` so anyone can try the tool
without a real recording. "Speech" is band-limited noise shaped into syllable-like bursts,
which is enough for an energy-based detector and contains no real voices.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class SynthCall:
    stereo: np.ndarray          # shape (frames, 2): channel 0 = caller, channel 1 = agent
    sample_rate: int
    gaps_ms: list[float]        # the true caller→agent gaps, in order


def _utterance(rng: np.random.Generator, seconds: float, sr: int, level: float) -> np.ndarray:
    n = int(seconds * sr)
    noise = rng.standard_normal(n)
    # crude band-limit to speech-ish frequencies with a moving average
    k = max(1, sr // 4000)
    noise = np.convolve(noise, np.ones(k) / k, mode="same")
    # syllable envelope (~4 Hz) that never fully drops to silence inside the utterance
    t = np.arange(n) / sr
    env = 0.6 + 0.4 * np.abs(np.sin(2 * np.pi * 4.0 * t + rng.uniform(0, np.pi)))
    # 10 ms fade in/out
    fade = min(n // 2, int(0.01 * sr))
    if fade:
        ramp = np.linspace(0, 1, fade)
        env[:fade] *= ramp
        env[-fade:] *= ramp[::-1]
    out = noise * env
    return (out / (np.max(np.abs(out)) + 1e-9) * level).astype(np.float32)


def make_call(
    gaps_ms: list[float] | None = None,
    sr: int = 16000,
    seed: int = 7,
    noise_db: float = -60.0,
    lead_in_s: float = 0.5,
) -> SynthCall:
    """Build a call where the agent greets, then answers each caller turn after ``gaps_ms``."""
    gaps = list(gaps_ms) if gaps_ms is not None else [620, 840, 1180, 950, 1600, 760]
    rng = np.random.default_rng(seed)
    noise_amp = 10 ** (noise_db / 20)

    events: list[tuple[int, float, float]] = []  # (channel, start_s, dur_s)
    t = lead_in_s
    greet = rng.uniform(1.2, 2.0)
    events.append((1, t, greet))
    t += greet + rng.uniform(0.6, 1.0)
    for gap in gaps:
        c_dur = rng.uniform(1.0, 3.0)
        events.append((0, t, c_dur))
        t += c_dur + gap / 1000.0
        a_dur = rng.uniform(1.5, 4.0)
        events.append((1, t, a_dur))
        t += a_dur + rng.uniform(0.5, 1.2)
    total = t + 0.5

    n = int(total * sr)
    stereo = (rng.standard_normal((n, 2)) * noise_amp).astype(np.float32)
    for ch, start, dur in events:
        u = _utterance(rng, dur, sr, level=0.5 if ch == 1 else 0.35)
        i = int(round(start * sr))
        stereo[i : i + len(u), ch] += u[: max(0, n - i)]
    return SynthCall(np.clip(stereo, -1, 1), sr, gaps)


def write_wav(path: str | Path, stereo: np.ndarray, sr: int) -> None:
    pcm = (np.clip(stereo, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(pcm.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())

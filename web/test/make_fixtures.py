"""Write synthetic stereo WAVs plus the Python reference results, for web/test/crosscheck.mjs."""

import sys
from pathlib import Path

import numpy as np

from turngap.analyze import analyze_channels
from turngap.audio import load_audio
from turngap.report import json_report
from turngap.synth import make_call, write_wav

out = Path(sys.argv[1] if len(sys.argv) > 1 else "fixtures")
out.mkdir(parents=True, exist_ok=True)
for seed in range(1, 21):
    for noise in (-60, -40):
        gaps = list(np.random.default_rng(seed).uniform(300, 2500, 8).round())
        call = make_call(gaps, seed=seed, noise_db=noise)
        wav = out / f"s{seed}_{abs(noise)}.wav"
        write_wav(wav, call.stereo, call.sample_rate)
        audio = load_audio(wav)  # analyse the 16-bit file exactly as the JS test reads it
        result = analyze_channels(audio.channel(0), audio.channel(1), audio.sample_rate)
        wav.with_suffix(".json").write_text(json_report(result, str(wav)))
print(f"wrote fixtures to {out}")

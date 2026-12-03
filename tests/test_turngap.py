import json
import shutil
import subprocess

import numpy as np
import pytest

from turngap.analyze import analyze_channels, find_interruptions, find_turns, verdict
from turngap.audio import AudioError, load_audio, load_pair
from turngap.cli import main
from turngap.synth import make_call, write_wav
from turngap.vad import Segment, detect_speech

TOLERANCE_MS = 25


@pytest.mark.parametrize("seed", range(1, 11))
def test_measured_gaps_match_truth(seed):
    gaps = list(np.random.default_rng(seed).uniform(300, 2500, 8).round())
    call = make_call(gaps, seed=seed)
    result = analyze_channels(call.stereo[:, 0], call.stereo[:, 1], call.sample_rate)
    assert len(result.turns) == len(gaps)
    for measured, true in zip(result.gaps_ms, gaps):
        assert abs(measured - true) <= TOLERANCE_MS


@pytest.mark.parametrize("noise_db", [-45, -40, -35])
def test_noisier_line_still_accurate(noise_db):
    gaps = [500, 900, 1400, 2000]
    call = make_call(gaps, seed=3, noise_db=noise_db)
    result = analyze_channels(call.stereo[:, 0], call.stereo[:, 1], call.sample_rate)
    assert len(result.turns) == len(gaps)
    assert max(abs(m - t) for m, t in zip(result.gaps_ms, gaps)) <= TOLERANCE_MS


def test_stats_and_verdict():
    gaps = [600, 800, 1000, 1200, 1400]
    call = make_call(gaps, seed=5)
    s = analyze_channels(call.stereo[:, 0], call.stereo[:, 1], call.sample_rate).stats()
    assert s["turns"] == 5
    assert abs(s["median_ms"] - 1000) <= TOLERANCE_MS
    assert s["min_ms"] <= s["median_ms"] <= s["max_ms"]
    assert verdict(500)[0] == "snappy"
    assert verdict(1500)[0] == "slow"
    assert verdict(None)[0] == "n/a"


def test_overlap_and_no_reply_are_separated():
    caller = [Segment(1.0, 3.0), Segment(6.0, 7.0), Segment(9.0, 10.0)]
    agent = [Segment(2.8, 5.0), Segment(7.5, 8.5), Segment(25.0, 26.0)]
    turns, overlaps, no_reply = find_turns(caller, agent, max_gap_s=8.0)
    assert [round(t.gap_ms) for t in turns] == [500]
    assert [round(t.gap_ms) for t in overlaps] == [-200]
    assert no_reply == 1


def test_interruption_yield():
    caller = [Segment(1.0, 2.0), Segment(4.0, 5.0)]
    agent = [Segment(2.5, 4.6)]
    found = find_interruptions(caller, agent)
    assert len(found) == 1
    assert round(found[0].yield_ms) == 600


def test_silence_has_no_speech():
    x = np.zeros(16000 * 2, dtype=np.float32)
    assert detect_speech(x, 16000) == []


def test_wav_roundtrip_and_cli(tmp_path, capsys):
    call = make_call([700, 1300], seed=2)
    wav = tmp_path / "call.wav"
    write_wav(wav, call.stereo, call.sample_rate)
    audio = load_audio(wav)
    assert audio.channels == 2 and audio.sample_rate == call.sample_rate

    assert main([str(wav), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["stats"]["turns"] == 2

    csv_path = tmp_path / "turns.csv"
    assert main([str(wav), "--csv", str(csv_path)]) == 0
    assert csv_path.read_text().count("\n") == 3  # header + 2 turns


def test_swapped_channels(tmp_path):
    call = make_call([800, 1100], seed=4)
    swapped = call.stereo[:, ::-1].copy()
    wav = tmp_path / "swapped.wav"
    write_wav(wav, swapped, call.sample_rate)
    assert main([str(wav), "--caller-channel", "1"]) == 0


def test_two_file_mode(tmp_path, capsys):
    call = make_call([900, 650], seed=6)
    c, a = tmp_path / "caller.wav", tmp_path / "agent.wav"
    write_wav(c, call.stereo[:, :1], call.sample_rate)
    write_wav(a, call.stereo[:, 1:], call.sample_rate)
    caller, agent, sr = load_pair(c, a)
    assert sr == call.sample_rate and len(caller) == len(agent)
    assert main(["--caller", str(c), "--agent", str(a), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["stats"]["turns"] == 2


def test_mono_file_is_rejected(tmp_path, capsys):
    call = make_call([800], seed=1)
    wav = tmp_path / "mono.wav"
    write_wav(wav, call.stereo[:, :1], call.sample_rate)
    assert main([str(wav)]) == 1
    assert "mono" in capsys.readouterr().err


def test_missing_file():
    with pytest.raises(AudioError):
        load_audio("does-not-exist.wav")


def test_summary_ranks_files(tmp_path, capsys):
    fast, slow = tmp_path / "fast.wav", tmp_path / "slow.wav"
    for path, gaps in ((fast, [500, 600, 550]), (slow, [1800, 2100, 1900])):
        call = make_call(gaps, seed=8)
        write_wav(path, call.stereo, call.sample_rate)
    assert main([str(slow), str(fast), "--summary", "--json"]) == 0
    ranking = json.loads(capsys.readouterr().out)
    assert ranking[0]["source"] == str(fast)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_mp3_via_ffmpeg(tmp_path):
    call = make_call([800, 1200], seed=9)
    wav, mp3 = tmp_path / "c.wav", tmp_path / "c.mp3"
    write_wav(wav, call.stereo, call.sample_rate)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-b:a", "128k", str(mp3)], check=True)
    audio = load_audio(mp3)
    result = analyze_channels(audio.channel(0), audio.channel(1), audio.sample_rate)
    assert len(result.turns) == 2
    assert max(abs(m - t) for m, t in zip(result.gaps_ms, [800, 1200])) <= 40


def test_plot(tmp_path):
    pytest.importorskip("matplotlib")
    from turngap.plot import save_timeline

    call = make_call([700, 1000], seed=10)
    result = analyze_channels(call.stereo[:, 0], call.stereo[:, 1], call.sample_rate)
    out = tmp_path / "timeline.png"
    save_timeline(result, out)
    assert out.stat().st_size > 1000

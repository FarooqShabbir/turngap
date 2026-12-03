"""Command-line interface.

    turngap call.wav                       # stereo recording, caller on channel 0
    turngap call.wav --caller-channel 1    # caller on channel 1 instead
    turngap --caller me.wav --agent bot.wav
    turngap calls/*.wav --summary          # rank several agents by median gap
    turngap demo demo.wav                  # make a synthetic call to try it on
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .analyze import Analysis, analyze_channels, verdict
from .audio import AudioError, load_audio, load_pair
from .report import csv_report, json_report, text_report
from .vad import VadSettings


def _settings(args: argparse.Namespace) -> VadSettings:
    return VadSettings(margin_db=args.margin_db, min_silence_s=args.min_silence)


def _analyze_file(path: str, args: argparse.Namespace) -> Analysis:
    audio = load_audio(path)
    if audio.channels < 2:
        raise AudioError(
            f"{path} is mono, so caller and agent can't be told apart. Record in stereo "
            "(dual-channel) or pass two files with --caller and --agent."
        )
    agent_ch = args.agent_channel if args.agent_channel is not None else (1 - args.caller_channel if audio.channels == 2 else 1)
    return analyze_channels(
        audio.channel(args.caller_channel),
        audio.channel(agent_ch),
        audio.sample_rate,
        _settings(args),
        args.vad,
        args.max_gap,
    )


def _emit(a: Analysis, source: str, labels: tuple[str, str], args: argparse.Namespace) -> None:
    if args.json:
        print(json_report(a, source))
    else:
        print(text_report(a, source, labels[0], labels[1], args.turns))
    if args.csv:
        Path(args.csv).write_text(csv_report(a))
    if args.plot:
        from .plot import save_timeline

        save_timeline(a, args.plot)


def _summary(rows: list[tuple[str, Analysis]], as_json: bool) -> None:
    ranked = sorted(rows, key=lambda r: (r[1].stats()["median_ms"] is None, r[1].stats()["median_ms"] or 0))
    if as_json:
        print(json.dumps([{"source": src, **a.stats(), "verdict": verdict(a.stats()["median_ms"])[0]} for src, a in ranked], indent=2))  # type: ignore[arg-type]
        return
    print("\n rank  median     p90        jitter   turns  verdict     file")
    for i, (src, a) in enumerate(ranked, 1):
        s = a.stats()
        fmt = lambda v: "   n/a  " if v is None else f"{v:>6,.0f} ms"  # noqa: E731
        print(f" {i:>4}  {fmt(s['median_ms'])}  {fmt(s['p90_ms'])}  {fmt(s['jitter_ms'])}  {s['turns']:>5}  {verdict(s['median_ms'])[0]:<10}  {src}")  # type: ignore[arg-type]


def _cmd_demo(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="turngap demo", description="Write a synthetic stereo call with known gaps.")
    p.add_argument("output", help="WAV file to write")
    p.add_argument("--gaps", default="620,840,1180,950,1600,760", help="comma-separated gaps in ms")
    p.add_argument("--seed", type=int, default=7)
    a = p.parse_args(argv)
    from .synth import make_call, write_wav

    gaps = [float(g) for g in a.gaps.split(",") if g.strip()]
    call = make_call(gaps, seed=a.seed)
    write_wav(a.output, call.stereo, call.sample_rate)
    print(f"wrote {a.output}: {len(gaps)} turns, true gaps (ms) = {', '.join(f'{g:.0f}' for g in gaps)}")
    print(f"now run: turngap {a.output} --turns")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="turngap",
        description="Measure how long a voice agent leaves callers in silence, from a call recording.",
    )
    p.add_argument("files", nargs="*", help="stereo recording(s): caller on one channel, agent on the other")
    p.add_argument("--caller", help="caller-only recording (use with --agent)")
    p.add_argument("--agent", help="agent-only recording (use with --caller)")
    p.add_argument("--caller-channel", type=int, default=0, help="channel holding the caller (default 0)")
    p.add_argument("--agent-channel", type=int, default=None, help="channel holding the agent (default: the other one)")
    p.add_argument("--vad", choices=["energy", "webrtc"], default="energy", help="speech detector (webrtc needs the 'webrtcvad' package)")
    p.add_argument("--margin-db", type=float, default=15.0, help="dB above the noise floor that counts as speech (default 15)")
    p.add_argument("--min-silence", type=float, default=0.25, help="pauses shorter than this stay inside one utterance (s, default 0.25)")
    p.add_argument("--max-gap", type=float, default=8.0, help="gaps longer than this count as no reply (s, default 8)")
    p.add_argument("--turns", action="store_true", help="list every turn")
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    p.add_argument("--csv", help="write per-turn CSV to this file")
    p.add_argument("--plot", help="save a timeline PNG to this file (needs matplotlib)")
    p.add_argument("--summary", action="store_true", help="with several files, print a ranking table")
    p.add_argument("--version", action="version", version=f"turngap {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "demo":
        return _cmd_demo(argv[1:])
    args = build_parser().parse_args(argv)

    try:
        if args.caller or args.agent:
            if not (args.caller and args.agent):
                raise AudioError("--caller and --agent must be used together")
            c, a, sr = load_pair(args.caller, args.agent)
            result = analyze_channels(c, a, sr, _settings(args), args.vad, args.max_gap)
            _emit(result, f"{args.caller} + {args.agent}", (args.caller, args.agent), args)
            return 0

        if not args.files:
            build_parser().print_help()
            return 2

        rows: list[tuple[str, Analysis]] = []
        for f in args.files:
            result = _analyze_file(f, args)
            rows.append((f, result))
            if not args.summary:
                agent_ch = args.agent_channel if args.agent_channel is not None else 1 - args.caller_channel
                _emit(result, f, (f"channel {args.caller_channel}", f"channel {agent_ch}"), args)
                if len(args.files) > 1 and not args.json:
                    print()
        if args.summary:
            _summary(rows, args.json)
        return 0
    except (AudioError, RuntimeError, ValueError) as exc:
        print(f"turngap: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

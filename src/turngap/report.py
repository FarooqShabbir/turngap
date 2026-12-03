"""Human, JSON and CSV output."""

from __future__ import annotations

import csv
import io
import json

from .analyze import Analysis, verdict


def _ms(v: float | int | None) -> str:
    return "n/a" if v is None else f"{v:,.0f} ms"


def text_report(a: Analysis, source: str, caller_label: str, agent_label: str, show_turns: bool) -> str:
    s = a.stats()
    label, meaning = verdict(s["median_ms"])  # type: ignore[arg-type]
    lines = [
        f"turngap · {source} ({a.duration:.1f} s)",
        f"caller = {caller_label}   agent = {agent_label}",
        "",
        f"Turns measured   {s['turns']}"
        + (f"   (+{s['overlaps']} overlap, {s['no_reply']} no reply)" if s["overlaps"] or s["no_reply"] else ""),
        f"Median gap       {_ms(s['median_ms'])}",
        f"p90 / p95        {_ms(s['p90_ms'])} / {_ms(s['p95_ms'])}",
        f"Fastest/slowest  {_ms(s['min_ms'])} / {_ms(s['max_ms'])}",
        f"Jitter (stdev)   {_ms(s['jitter_ms'])}",
    ]
    if s["interruptions"]:
        lines.append(
            f"Yields after     {_ms(s['interrupt_yield_median_ms'])} median when interrupted "
            f"({s['interruptions']} interruption{'s' if s['interruptions'] != 1 else ''})"
        )
    lines += ["", f"Verdict          {label}: {meaning} (rough guide)"]
    if show_turns and a.turns:
        lines += ["", "  #   caller stops   agent starts      gap"]
        for t in a.turns:
            lines.append(f"{t.index:>3}   {t.caller_end:>10.2f} s   {t.agent_start:>10.2f} s   {t.gap_ms:>6,.0f} ms")
    if not a.turns:
        lines += [
            "",
            "No caller→agent turns found. Check that caller and agent are on different channels",
            "(use --caller-channel), or try --margin-db 10 for quiet recordings.",
        ]
    return "\n".join(lines)


def json_report(a: Analysis, source: str) -> str:
    s = a.stats()
    label, meaning = verdict(s["median_ms"])  # type: ignore[arg-type]
    payload = {
        "source": source,
        "duration_s": round(a.duration, 3),
        "stats": s,
        "verdict": {"label": label, "meaning": meaning},
        "turns": [
            {"index": t.index, "caller_end_s": round(t.caller_end, 3), "agent_start_s": round(t.agent_start, 3), "gap_ms": round(t.gap_ms, 1)}
            for t in a.turns
        ],
        "overlaps": [{"caller_end_s": round(t.caller_end, 3), "agent_start_s": round(t.agent_start, 3), "gap_ms": round(t.gap_ms, 1)} for t in a.overlaps],
        "interruptions": [{"caller_start_s": round(i.caller_start, 3), "agent_end_s": round(i.agent_end, 3), "yield_ms": round(i.yield_ms, 1)} for i in a.interruptions],
    }
    return json.dumps(payload, indent=2)


def csv_report(a: Analysis) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["index", "caller_end_s", "agent_start_s", "gap_ms", "kind"])
    for t in a.turns:
        w.writerow([t.index, f"{t.caller_end:.3f}", f"{t.agent_start:.3f}", f"{t.gap_ms:.1f}", "turn"])
    for t in a.overlaps:
        w.writerow([t.index, f"{t.caller_end:.3f}", f"{t.agent_start:.3f}", f"{t.gap_ms:.1f}", "overlap"])
    return buf.getvalue()

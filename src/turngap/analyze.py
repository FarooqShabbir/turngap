"""Turn detection and statistics.

A *turn gap* is the silence between the caller finishing an utterance and the agent's first
audio in reply. It is measured on the recording's timeline, so it is the delay as heard at
the point where the call was recorded.

Two other events are reported:
- **overlaps**: the agent started talking before the caller had finished (negative gap)
- **interruptions**: the caller started talking while the agent was speaking; we report how
  long the agent kept talking afterwards (how quickly it yields)
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

import numpy as np

from .vad import Segment, VadSettings, detect_speech


@dataclass(frozen=True)
class Turn:
    index: int
    caller_end: float
    agent_start: float

    @property
    def gap_ms(self) -> float:
        return (self.agent_start - self.caller_end) * 1000.0


@dataclass(frozen=True)
class Interruption:
    caller_start: float
    agent_end: float

    @property
    def yield_ms(self) -> float:
        return (self.agent_end - self.caller_start) * 1000.0


@dataclass
class Analysis:
    duration: float
    caller_segments: list[Segment]
    agent_segments: list[Segment]
    turns: list[Turn] = field(default_factory=list)
    overlaps: list[Turn] = field(default_factory=list)
    no_reply: int = 0
    interruptions: list[Interruption] = field(default_factory=list)

    @property
    def gaps_ms(self) -> list[float]:
        return [t.gap_ms for t in self.turns]

    def stats(self) -> dict[str, float | int | None]:
        g = self.gaps_ms
        y = [i.yield_ms for i in self.interruptions]
        out: dict[str, float | int | None] = {
            "turns": len(g),
            "overlaps": len(self.overlaps),
            "no_reply": self.no_reply,
            "interruptions": len(y),
            "median_ms": None,
            "mean_ms": None,
            "p90_ms": None,
            "p95_ms": None,
            "min_ms": None,
            "max_ms": None,
            "jitter_ms": None,
            "interrupt_yield_median_ms": statistics.median(y) if y else None,
        }
        if g:
            arr = np.array(g)
            out.update(
                median_ms=float(np.median(arr)),
                mean_ms=float(arr.mean()),
                p90_ms=float(np.percentile(arr, 90)),
                p95_ms=float(np.percentile(arr, 95)),
                min_ms=float(arr.min()),
                max_ms=float(arr.max()),
                jitter_ms=float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
            )
        return {k: round(v, 1) if isinstance(v, float) else v for k, v in out.items()}


def find_turns(
    caller: list[Segment],
    agent: list[Segment],
    max_gap_s: float = 8.0,
) -> tuple[list[Turn], list[Turn], int]:
    """Pair each caller→agent hand-over. Returns (turns, overlaps, no_reply_count)."""
    turns: list[Turn] = []
    overlaps: list[Turn] = []
    no_reply = 0
    prev_agent_end = float("-inf")
    for a in agent:
        # The caller's latest speech that began before this agent utterance.
        before = [c for c in caller if c.start < a.start]
        if before:
            last = max(before, key=lambda c: c.end)
            # Only a hand-over if the caller spoke after the agent's previous utterance.
            if last.end > prev_agent_end:
                gap = a.start - last.end
                t = Turn(len(turns) + len(overlaps) + 1, last.end, a.start)
                if gap < 0:
                    overlaps.append(t)
                elif gap <= max_gap_s:
                    turns.append(t)
                else:
                    no_reply += 1
        prev_agent_end = max(prev_agent_end, a.end)
    return turns, overlaps, no_reply


def find_interruptions(caller: list[Segment], agent: list[Segment]) -> list[Interruption]:
    """Caller utterances that start while the agent is mid-utterance."""
    found: list[Interruption] = []
    for c in caller:
        for a in agent:
            # Ignore the first 200 ms of an agent utterance: that's a hand-over overlap,
            # not the caller cutting in.
            if a.start + 0.2 < c.start < a.end:
                found.append(Interruption(c.start, a.end))
                break
    return found


def analyze_channels(
    caller: np.ndarray,
    agent: np.ndarray,
    sr: int,
    settings: VadSettings | None = None,
    method: str = "energy",
    max_gap_s: float = 8.0,
) -> Analysis:
    """Detect speech on each side and measure every caller→agent hand-over."""
    c_segs = detect_speech(caller, sr, settings, method)
    a_segs = detect_speech(agent, sr, settings, method)
    turns, overlaps, no_reply = find_turns(c_segs, a_segs, max_gap_s)
    return Analysis(
        duration=max(len(caller), len(agent)) / float(sr),
        caller_segments=c_segs,
        agent_segments=a_segs,
        turns=turns,
        overlaps=overlaps,
        no_reply=no_reply,
        interruptions=find_interruptions(c_segs, a_segs),
    )


# Rough guide only. Human conversation hands over in roughly 200 ms on average
# (Stivers et al., PNAS 2009); these bands are deliberately looser for voice agents.
BANDS = [
    (700.0, "snappy", "feels close to a human conversation"),
    (1200.0, "noticeable", "most callers will notice the pause"),
    (2000.0, "slow", "callers start wondering if anyone is there"),
    (float("inf"), "broken", "callers will talk over it or hang up"),
]


def verdict(median_ms: float | None) -> tuple[str, str]:
    if median_ms is None:
        return "n/a", "no caller→agent turns found"
    for limit, label, meaning in BANDS:
        if median_ms < limit:
            return label, meaning
    return BANDS[-1][1], BANDS[-1][2]

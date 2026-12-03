"""Timeline image of who spoke when, with every turn gap labelled. Needs matplotlib."""

from __future__ import annotations

from pathlib import Path

from .analyze import Analysis, verdict


def save_timeline(a: Analysis, path: str | Path, title: str | None = None) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError("--plot needs matplotlib: pip install 'turngap[plot]'") from exc

    s = a.stats()
    label, _ = verdict(s["median_ms"])  # type: ignore[arg-type]
    fig, ax = plt.subplots(figsize=(12, 3.2), dpi=150)
    grey, blue, ink = "#9aa3ad", "#2f6fdf", "#1f2933"

    for seg in a.caller_segments:
        ax.broken_barh([(seg.start, seg.duration)], (1.15, 0.6), color=grey)
    for seg in a.agent_segments:
        ax.broken_barh([(seg.start, seg.duration)], (0.25, 0.6), color=blue)

    for t in a.turns:
        ax.annotate("", xy=(t.agent_start, 1.0), xytext=(t.caller_end, 1.0),
                    arrowprops=dict(arrowstyle="<->", color=ink, lw=0.8))
        ax.text((t.caller_end + t.agent_start) / 2, 1.04, f"{t.gap_ms:,.0f} ms",
                ha="center", va="bottom", fontsize=7, color=ink)

    ax.set_yticks([0.55, 1.45], ["agent", "caller"])
    ax.set_ylim(0, 2.0)
    ax.set_xlim(0, a.duration)
    ax.set_xlabel("seconds")
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.tick_params(axis="y", length=0)
    median = "n/a" if s["median_ms"] is None else f"{s['median_ms']:,.0f} ms"
    ax.set_title(title or f"Median turn gap {median} ({label}) across {s['turns']} turns",
                 loc="left", fontsize=11, color=ink)
    fig.tight_layout()
    fig.savefig(str(path))
    plt.close(fig)

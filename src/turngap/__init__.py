"""turngap: measure how long a voice agent leaves callers in silence."""

from .analyze import Analysis, Turn, Interruption, analyze_channels
from .audio import Audio, load_audio, load_pair
from .vad import Segment, detect_speech

__all__ = [
    "Analysis",
    "Audio",
    "Interruption",
    "Segment",
    "Turn",
    "analyze_channels",
    "detect_speech",
    "load_audio",
    "load_pair",
]

__version__ = "0.3.0"

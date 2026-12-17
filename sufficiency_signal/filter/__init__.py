"""Keep the texts that touch on a topic: phrases plus closeness in meaning."""
from .gate import Gate, Verdict
from .meaning import CohereEmbedder, Meaning, calibrate, passages
from .phrases import Phrases

__all__ = ["Gate", "Verdict", "CohereEmbedder", "Meaning", "calibrate", "passages", "Phrases"]

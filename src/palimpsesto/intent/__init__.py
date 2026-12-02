"""Intent detectors: is this text an instruction addressed to a language model?"""

from __future__ import annotations

from palimpsesto.config import Config
from palimpsesto.intent.base import Assessment, Detector, DetectorUnavailable


def build_detectors(config: Config) -> dict[str, Detector]:
    """Instantiate the detectors named in the configuration.

    Models are loaded here, once, so a failure shows up before any document is
    read rather than halfway through a batch.
    """
    detectors: dict[str, Detector] = {}
    for name in config.intent.detectors:
        if name == "lexicon":
            from palimpsesto.intent.lexicon import LexiconDetector, load_lexicons

            lexicons = load_lexicons(config.languages, config.intent.lexicon_paths)
            detectors[name] = LexiconDetector(lexicons)
        elif name == "classifier":
            from palimpsesto.intent.classifier import ClassifierDetector

            detectors[name] = ClassifierDetector(config.intent.classifier)
        elif name == "llm":
            from palimpsesto.intent.llm import LlmDetector

            detectors[name] = LlmDetector(config.intent.llm)
    return detectors


__all__ = ["Assessment", "Detector", "DetectorUnavailable", "build_detectors"]

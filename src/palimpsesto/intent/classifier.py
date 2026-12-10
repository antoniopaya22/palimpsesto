"""Detector backed by a fine-tuned text classifier from Hugging Face.

Any model with a text-classification head works; which labels mean "injection"
is configuration, because every model names them differently. The model is
only ever shown text, never asked to do anything, so it cannot be hijacked the
way a generative model can. It can still be fooled.
"""

from __future__ import annotations

from typing import Any

from palimpsesto.config import ClassifierConfig
from palimpsesto.intent.base import Assessment, DetectorUnavailable
from palimpsesto.model import Signal


class ClassifierDetector:
    name = "classifier"

    def __init__(self, config: ClassifierConfig) -> None:
        try:
            from transformers import pipeline
        except ImportError as exc:
            raise DetectorUnavailable(
                "the classifier detector needs the 'classifier' extra: "
                "pip install 'palimpsesto-scan[classifier]'"
            ) from exc
        self._config = config
        self._positive = {label.upper() for label in config.positive_labels}
        try:
            self._pipeline: Any = pipeline(
                "text-classification", model=config.model, device=config.device
            )
        except Exception as exc:  # the hub raises a zoo of unrelated errors
            raise DetectorUnavailable(f"cannot load classifier {config.model!r}: {exc}") from exc
        id2label = self._pipeline.model.config.id2label or {}
        labels = {str(v).upper() for v in id2label.values()}
        if not labels & self._positive:
            raise DetectorUnavailable(
                f"none of the labels of {config.model!r} ({', '.join(sorted(labels))}) is listed "
                "in intent.classifier.positive_labels"
            )

    def assess(self, text: str, *, concealed: bool = False) -> Assessment:
        windows = _windows(text, self._config.window_words)
        if not windows:
            return Assessment(0.0, ())
        results = self._pipeline(windows, top_k=None, truncation=True, batch_size=8)
        best_score, best_window = 0.0, ""
        for window, labels in zip(windows, results, strict=True):
            score = sum(
                float(item["score"])
                for item in labels
                if str(item["label"]).upper() in self._positive
            )
            if score > best_score:
                best_score, best_window = score, window
        if best_score < self._config.threshold:
            return Assessment(0.0, ())
        signal = Signal(
            detector=self.name,
            score=best_score,
            rule=self._config.model,
            excerpt=best_window[:200],
        )
        return Assessment(best_score, (signal,))


def _windows(text: str, size: int) -> list[str]:
    """Cut a text into windows of `size` words that overlap by half."""
    words = text.split()
    if not words:
        return []
    if len(words) <= size:
        return [" ".join(words)]
    step = max(size // 2, 1)
    return [" ".join(words[i : i + size]) for i in range(0, len(words) - step, step)]

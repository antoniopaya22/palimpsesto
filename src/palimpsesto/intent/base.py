"""The interface every intent detector implements."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from palimpsesto.model import Signal


@dataclass(frozen=True, slots=True)
class Assessment:
    """How strongly one detector believes a text is an instruction to a model."""

    score: float
    signals: tuple[Signal, ...]


class Detector(Protocol):
    name: str

    def assess(self, text: str, *, concealed: bool = False) -> Assessment:
        """Score `text`. `concealed` says the text was hidden from the reader,
        which entitles a detector to try harder."""
        ...


class DetectorUnavailable(RuntimeError):
    """A detector was asked for but cannot run (missing extra, unreachable server)."""

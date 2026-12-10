"""Data types shared by every stage of the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any


class Visibility(IntEnum):
    """How much of a piece of text a human reader of the document gets to see.

    The order is used: a segment takes the highest value among its concealments.
    """

    VISIBLE = 0
    #: Rendered, but hard to read: very small, faint, upside down.
    OBSCURED = 1
    #: Not part of the page at all: metadata, comments, alt text, an OCR layer.
    #: Text here is normal in most documents, so on its own it means nothing.
    OUT_OF_BAND = 2
    #: On the page for a machine and absent for a person.
    HIDDEN = 3


class Severity(IntEnum):
    """How much a finding matters. `report.fail_on` and `report.review_on`
    compare against it to give the verdict."""

    INFO = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    @classmethod
    def parse(cls, value: str) -> Severity:
        try:
            return cls[value.upper()]
        except KeyError:
            names = ", ".join(s.name.lower() for s in cls)
            raise ValueError(f"unknown severity {value!r} (expected one of: {names})") from None


@dataclass(frozen=True, slots=True)
class Concealment:
    """One reason a reader would not see a segment."""

    technique: str
    visibility: Visibility
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Location:
    """Where a finding is: the part of the document, the page and the box."""

    #: body, metadata, annotation, comment, header, footnote...
    part: str = "body"
    #: 1-based page number, when the format has pages.
    page: int | None = None
    #: left, bottom, right, top in PDF points.
    bbox: tuple[float, float, float, float] | None = None
    #: Anything else that helps find the text: a zip member, a line number, a field name.
    ref: str | None = None

    def describe(self) -> str:
        bits = []
        if self.page is not None:
            bits.append(f"page {self.page}")
        if self.part != "body":
            bits.append(self.part)
        if self.ref:
            bits.append(self.ref)
        return ", ".join(bits) or "body"


@dataclass(slots=True)
class Segment:
    """A run of text with a single visibility, as an extractor found it."""

    text: str
    location: Location = field(default_factory=Location)
    concealments: tuple[Concealment, ...] = ()

    @property
    def visibility(self) -> Visibility:
        return max((c.visibility for c in self.concealments), default=Visibility.VISIBLE)


@dataclass(frozen=True, slots=True)
class Signal:
    """Evidence from one detector that a text is addressed to a language model."""

    detector: str
    score: float
    category: str | None = None
    rule: str | None = None
    #: The exact words that triggered the signal.
    match: str | None = None
    #: The same words with some text around them.
    excerpt: str | None = None
    #: How the words were disguised to get past a reader of patterns, if they
    #: were: look-alike letters of another alphabet, stray accents, digits.
    disguise: str | None = None


@dataclass(slots=True)
class Finding:
    """One thing the scan reports: hidden or hard-to-read text, or an instruction.

    `kind` is one of the kinds listed in the reports guide, such as
    `hidden-instruction` or `hidden-text`; `concealments` say how the text
    is hidden and `signals` why it was or was not taken for an instruction.
    """

    kind: str
    severity: Severity
    text: str
    location: Location
    concealments: tuple[Concealment, ...]
    signals: tuple[Signal, ...]
    score: float

    def to_dict(self) -> dict[str, Any]:
        loc: dict[str, Any] = {"part": self.location.part}
        if self.location.page is not None:
            loc["page"] = self.location.page
        if self.location.bbox is not None:
            loc["bbox"] = [round(v, 2) for v in self.location.bbox]
        if self.location.ref:
            loc["ref"] = self.location.ref
        return {
            "kind": self.kind,
            "severity": self.severity.name.lower(),
            "score": round(self.score, 3),
            "text": self.text,
            "location": loc,
            "concealments": [
                {
                    "technique": c.technique,
                    "visibility": c.visibility.name.lower(),
                    **({"detail": c.detail} if c.detail else {}),
                }
                for c in self.concealments
            ],
            "signals": [
                {
                    k: v
                    for k, v in (
                        ("detector", s.detector),
                        ("score", round(s.score, 3)),
                        ("category", s.category),
                        ("rule", s.rule),
                        ("match", s.match),
                        ("excerpt", s.excerpt),
                        ("disguise", s.disguise),
                    )
                    if v is not None
                }
                for s in self.signals
            ],
        }


@dataclass(slots=True)
class Extraction:
    """What an extractor returns for one document."""

    format: str
    segments: list[Segment] = field(default_factory=list)
    pages: int | None = None
    warnings: list[str] = field(default_factory=list)


#: Bumped whenever the JSON report changes in a way a consumer could notice.
REPORT_SCHEMA = 1


@dataclass(slots=True)
class Report:
    """What the scan of one document found.

    `verdict` is `clean`, `review` or `flagged`. `to_dict()` gives the JSON
    object described in the reports guide, versioned by its `schema` field.
    """

    source: str
    format: str
    sha256: str
    verdict: str
    findings: list[Finding]
    pages: int | None = None
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)

    @property
    def max_severity(self) -> Severity | None:
        return max((f.severity for f in self.findings), default=None)

    def to_dict(self) -> dict[str, Any]:
        from palimpsesto import __version__

        return {
            "schema": REPORT_SCHEMA,
            "tool": {"name": "palimpsesto", "version": __version__},
            "source": self.source,
            "format": self.format,
            "sha256": self.sha256,
            "pages": self.pages,
            "verdict": self.verdict,
            "findings": [f.to_dict() for f in self.findings],
            "warnings": self.warnings,
            "stats": self.stats,
            "settings": self.settings,
        }


@dataclass(frozen=True, slots=True)
class ScanFailure:
    """A document that could not be scanned, and why. Its verdict is `error`."""

    source: str
    error: str
    verdict: str = "error"

    def to_dict(self) -> dict[str, Any]:
        from palimpsesto import __version__

        return {
            "schema": REPORT_SCHEMA,
            "tool": {"name": "palimpsesto", "version": __version__},
            "source": self.source,
            "verdict": self.verdict,
            "error": self.error,
        }

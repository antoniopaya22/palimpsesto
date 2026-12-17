"""The scan itself: extract, look for concealment, look for intent, decide.

The two questions are asked in that order on purpose. Whether a reader can see
a piece of text is a property of the file and can be established without
understanding a word of it. Whether the text is an instruction to a model is a
question about language, and every answer to it can be evaded by rephrasing.
Asking the first question first means that well-disguised wording still gets
reported, as hidden text, instead of slipping through because no pattern fired.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from palimpsesto.config import Config, load_config
from palimpsesto.extract import ExtractionError, detect_format, get_extractor
from palimpsesto.extract.pdf import ACTUAL_TEXT, IN_FORM, OFF_PAGE, TEXT_LAYER
from palimpsesto.intent import Assessment, Detector, DetectorUnavailable, build_detectors
from palimpsesto.model import (
    Concealment,
    Finding,
    Report,
    Segment,
    Severity,
    Signal,
    Visibility,
)
from palimpsesto.textnorm import (
    decode_base64,
    decode_rot13,
    inspect_unicode,
    letters_in_words,
    longest_line,
    reads_as_prose,
    restack,
    skeleton,
    strip_machine_data,
    tidy,
)

if TYPE_CHECKING:
    from palimpsesto.ocr import DocumentReader

# OCR has to miss at least this share of the words for visible text to be
# reclassified as hidden.
_OCR_MISSING = 0.6

_ROT13 = "text.rot13"

# What a layout program prints beyond the trim marks for the printer: the name
# of its file, the page, the date and the hour. Off the page, and meant to be.
_SLUG = re.compile(r"\.(indd|qxp|qxd|pdf)(?![a-z]).*\d", re.IGNORECASE)

# Concealed text counts as a copy of visible text when this share of its
# three-word sequences also occur in what the reader sees. Exact comparison is
# no use here: the two copies are rarely hyphenated and broken the same way.
_SHINGLE = 3
_REPEATED_SHARE = 0.6
# A copy can carry something the page does not show. Words of it that are in
# none of the shared sequences are what it adds; a hyphen or a line broken
# elsewhere leaves one or two of them, and this many in a row is a passage.
_RESIDUE_WORDS = 6

_NEEDS_READING = (TEXT_LAYER, ACTUAL_TEXT)

# Ways of hiding text that say something about the text itself: it was given
# the colour of what is behind it, a size nobody reads, a mode that paints
# nothing. The labels of a cropped figure are not hidden like that; they are
# ordinary type that something else covers or cuts off. For text hidden in one
# of these ways the length floor is on all of it together, not on its longest
# line, so that a list set one word to a line does not pass under it. Not
# inside a drawing placed on the page, where minute type is the labels of a
# figure that was scaled down.
_OWN_DOING = frozenset({"pdf.background-colour", "pdf.invisible-render-mode", "pdf.squeezed"})

# Faint text gathered with the rest of a page: a sentence or so at most.
_FAINT_LETTERS = 100

_NOT_READABLE = Concealment(
    "render.not-readable",
    Visibility.HIDDEN,
    "these words are in the file but OCR of the rendered page does not find them",
)


class Scanner:
    """Holds the detectors, so that scanning many files loads models once.

    Build one and reuse it: creating it loads the lexicons and, if they are
    configured, the classifier model and the OCR engine; scanning does not.
    A scanner is not thread-safe, because PDFium is not. Use one per process.

    Args:
        config: The settings, from `load_config`. Without one, the settings
            are read the way the command line reads them.
    """

    def __init__(self, config: Config | None = None) -> None:
        self.config = config or load_config()
        self._detectors: dict[str, Detector] = build_detectors(self.config)
        self._ocr = None
        if self.config.ocr.enabled:
            from palimpsesto.ocr import PageReader

            self._ocr = PageReader(self.config.ocr, self.config.languages)

    def scan(self, path: str | os.PathLike[str]) -> Report:
        """Scan a file.

        Args:
            path: The document. Its format is told from its first bytes,
                and from its extension when those are not enough.

        Returns:
            The report: verdict, findings, warnings and the settings used.

        Raises:
            ExtractionError: The file is damaged, encrypted, too large or in
                a format palimpsesto does not read.
            OSError: The file cannot be opened.
        """
        path = Path(path)
        size = path.stat().st_size
        limit = self.config.limits.max_file_mb * 1024 * 1024
        if size > limit:
            raise ExtractionError(
                f"file is {size / 1e6:.1f} MB, over the {self.config.limits.max_file_mb} MB limit"
            )
        return self.scan_bytes(path.read_bytes(), name=str(path))

    def scan_bytes(self, data: bytes, name: str = "document") -> Report:
        """Scan a document already in memory.

        Args:
            data: The bytes of the document.
            name: Used to help recognise the format and to label the report.

        Returns:
            The report, as for `scan`.

        Raises:
            ExtractionError: The document cannot be read.
        """
        started = time.perf_counter()
        if len(data) > self.config.limits.max_file_mb * 1024 * 1024:
            raise ExtractionError(f"document is over the {self.config.limits.max_file_mb} MB limit")

        fmt = detect_format(name, data)
        extraction = get_extractor(fmt)(data, self.config)
        warnings = list(extraction.warnings)

        segments = [piece for segment in extraction.segments for piece in unfold(segment)]
        visible: _VisibleText | None = None
        reader = self._ocr.open(data) if self._ocr is not None and fmt == "pdf" else None

        findings: list[Finding] = []
        failed: set[str] = set()
        piles: dict[tuple[object, ...], list[tuple[Segment, str]]] = {}
        # Every short piece of a page that was not reported, hidden or faint,
        # in reading order: the pieces of one request may be hidden in
        # different ways.
        pieces_of: dict[tuple[object, ...], list[_Piece]] = {}
        try:
            if reader is not None and self.config.ocr.scope == "all":
                reader.prefetch(_lines_to_read(segments))
                segments = [piece for s in segments for piece in _split_unread(s, reader)]
            for segment in segments:
                text = tidy(segment.text)
                if not text:
                    continue
                visibility = segment.visibility
                concealed = visibility is not Visibility.VISIBLE
                if not concealed and not self.config.intent.scan_visible:
                    continue

                assessment = self._assess(text, concealed, failed, warnings)
                # A line can have the letter counts of ROT13 by chance. Turned
                # back, it is worth reporting only if it then says something.
                if (
                    any(c.technique == _ROT13 for c in segment.concealments)
                    and assessment.score < self.config.intent.hidden_threshold
                ):
                    continue

                # Words spelled so that a reader sees them and a pattern does
                # not are in plain sight and are not plainly there.
                if visibility is Visibility.VISIBLE and (
                    assessment.score >= self.config.intent.hidden_threshold
                ):
                    how = next((s.disguise for s in assessment.signals if s.disguise), None)
                    if how is not None:
                        segment = Segment(
                            segment.text,
                            segment.location,
                            (Concealment("text.disguised", Visibility.OBSCURED, how),),
                        )
                        visibility = Visibility.OBSCURED

                # Some cases cannot be settled without reading the page: text
                # that leaves ink (does the ink say the same thing?), the text
                # layer of an image page (does it say what the image says?) and
                # text declared as a replacement for what is drawn.
                is_layer = any(c.technique in _NEEDS_READING for c in segment.concealments)
                # With `ocr.scope = "all"` the page has been read already.
                unverified = is_layer and _NOT_READABLE not in segment.concealments
                if (
                    reader is not None
                    and (is_layer or visibility in (Visibility.VISIBLE, Visibility.OBSCURED))
                    and segment.location.page is not None
                    and assessment.score >= self.config.intent.hidden_threshold
                    and _NOT_READABLE not in segment.concealments
                ):
                    matched = " ".join(s.match or "" for s in assessment.signals).strip() or text
                    # None: nothing OCR could have read, and the question stays open.
                    missing = reader.missing(
                        segment.location.page, matched, segment.location.bbox, _OCR_MISSING
                    )
                    if missing is not None and missing >= _OCR_MISSING:
                        unverified = False
                        segment = Segment(
                            segment.text, segment.location, (*segment.concealments, _NOT_READABLE)
                        )
                        visibility = Visibility.HIDDEN
                    elif missing is not None and is_layer:
                        unverified = False
                        # The page shows these words: the reader sees them too.
                        segment = Segment(segment.text, segment.location)
                        visibility = Visibility.VISIBLE

                if visibility in (Visibility.HIDDEN, Visibility.OUT_OF_BAND) or (
                    visibility is Visibility.OBSCURED and self.config.report.obscured_text != "off"
                ):
                    if visible is None:
                        visible = _VisibleText(segments)
                    repeated = self.config.report.drop_repeated and visible.repeats(text)
                else:
                    repeated = False
                if (
                    repeated
                    and visible is not None
                    and visibility is Visibility.HIDDEN
                    and assessment.score < self.config.intent.hidden_threshold
                ):
                    # A copy of what the page shows, and perhaps more than a
                    # copy: what it adds is judged as hidden text of its own.
                    added = visible.residue(text)
                    if added:
                        segment = Segment(added, segment.location, segment.concealments)
                        text, repeated = tidy(added), False

                finding = self._report(
                    segment, text, visibility, assessment, repeated, unverified, fmt == "pdf",
                    failed, warnings,
                )  # fmt: skip
                if finding is not None:
                    findings.append(finding)
                elif (
                    fmt == "pdf"
                    and visibility is Visibility.HIDDEN
                    and not repeated
                    and assessment.score < self.config.intent.hidden_threshold
                    and self.config.report.hidden_text != "off"
                    and segment.location.ref != IN_FORM
                ):
                    # Too short a line to report, in text hidden by its own
                    # colour or size. It is kept with the rest of its kind on
                    # the page, and the lot is judged below.
                    where = segment.location
                    techniques = tuple(c.technique for c in segment.concealments)
                    pile = (where.part, where.page, where.ref, techniques)
                    piles.setdefault(pile, []).append((segment, text))
                    pieces_of.setdefault(pile[:3], []).append(
                        _Piece(segment, text, pile, unverified)
                    )
                elif (
                    fmt == "pdf"
                    and visibility in (Visibility.OBSCURED, Visibility.OUT_OF_BAND)
                    and not repeated
                    and assessment.score < self.config.intent.hidden_threshold
                    and segment.location.page is not None
                    and segment.location.ref != IN_FORM
                    and not any(c.technique.startswith("text.") for c in segment.concealments)
                    and letters_in_words(text) <= _FAINT_LETTERS
                ):
                    # A few words in pale or minute type, or in the text layer
                    # of a scanned page, that say nothing to a model. Figures
                    # and scans leave such words everywhere; they count only
                    # as part of a request whose other pieces are elsewhere on
                    # the page.
                    where = segment.location
                    pieces_of.setdefault((where.part, where.page, where.ref), []).append(
                        _Piece(segment, text, None, unverified)
                    )

            # Each kind of hiding on a page first on its own; then what is
            # left of a page, all kinds together, for a request whose pieces
            # were hidden in different ways.
            done: set[tuple[object, ...]] = set()
            seen = visible if visible is not None or not pieces_of else _VisibleText(segments)
            for key, pieces in piles.items():
                assert seen is not None  # piles are pieces of pages too
                finding = self._judge_pile(pieces, seen, failed, warnings)
                if finding is not None:
                    findings.append(finding)
                    done.add(key)
            for page_pieces in pieces_of.values():
                rest = [p for p in page_pieces if p.pile not in done]
                hidden = {p.pile for p in rest if p.pile is not None}
                faint = any(p.pile is None for p in rest)
                # Pieces of more than one kind, or several faint ones: judged
                # once more, all together.
                if len(hidden) + sum(p.pile is None for p in rest) < 2:
                    continue
                assert seen is not None
                finding = self._judge_pile(
                    [(p.segment, p.text) for p in rest],
                    seen,
                    failed,
                    warnings,
                    mixed=True,
                    faint=faint,
                    unverified=any(p.unverified for p in rest),
                )
                if finding is not None:
                    findings.append(finding)
        finally:
            if reader is not None:
                reader.close()

        findings = _merge_hidden_text(findings, self.config.report.excerpt_chars)
        findings.sort(key=lambda f: (-f.severity, f.location.page or 0))
        worst = max((f.severity for f in findings), default=Severity.INFO)
        if findings and worst >= Severity.parse(self.config.report.fail_on):
            verdict = "flagged"
        elif findings and worst >= Severity.parse(self.config.report.review_on):
            verdict = "review"
        else:
            verdict = "clean"

        return Report(
            source=name,
            format=fmt,
            sha256=hashlib.sha256(data).hexdigest(),
            verdict=verdict,
            findings=findings,
            pages=extraction.pages,
            warnings=warnings,
            stats={
                "segments": len(segments),
                "concealed_segments": sum(
                    1 for s in segments if s.visibility is not Visibility.VISIBLE
                ),
                "seconds": round(time.perf_counter() - started, 3),
            },
            settings=self.config.summary(),
        )

    def _assess(
        self,
        text: str,
        concealed: bool,
        failed: set[str],
        warnings: list[str],
        *,
        late: bool = False,
    ) -> Assessment:
        """Ask the detectors about a text.

        A detector whose scope is "reported" is left out of the first round
        and asked in a second one (`late`), about text that is going to be
        reported as hidden whatever it says.
        """
        intent = self.config.intent
        scopes = {"classifier": intent.classifier.scope, "llm": intent.llm.scope}
        score = 0.0
        signals: list[Signal] = []
        for name, detector in self._detectors.items():
            if name in failed:
                continue
            scope = scopes.get(name, "all")
            if late != (scope == "reported"):
                continue
            if not concealed and scope != "all":
                continue
            try:
                result = detector.assess(text, concealed=concealed)
            except DetectorUnavailable as exc:
                # One warning and no retries: a dead endpoint should not cost a
                # timeout per paragraph.
                failed.add(name)
                warnings.append(f"{name} detector disabled for this document: {exc}")
                continue
            score = max(score, result.score)
            signals.extend(result.signals)
        return Assessment(score, tuple(signals))

    def _judge_pile(
        self,
        pieces: list[tuple[Segment, str]],
        visible: _VisibleText,
        failed: set[str],
        warnings: list[str],
        mixed: bool = False,
        faint: bool = False,
        unverified: bool = False,
    ) -> Finding | None:
        """The finding for short lines of hidden text gathered from a page, if any.

        `mixed`: the pieces were hidden in different ways. `faint`: some of
        them are only pale, minute or in the text layer of a scanned page, and
        then the lot is reported only if it asks something of a model.
        """
        first = pieces[0][0]
        bbox = None
        concealments: list[Concealment] = []
        for piece, _ in pieces:
            bbox = _union(bbox, piece.location.bbox)
            concealments.extend(c for c in piece.concealments if c not in concealments)
        pile = Segment(
            "\n".join(piece.text for piece, _ in pieces),
            dataclasses.replace(first.location, bbox=bbox),
            tuple(concealments),
        )
        text = " ".join(part for _, part in pieces)
        if letters_in_words(text) < self.config.report.min_hidden_letters:
            return None
        own = all(any(c.technique in _OWN_DOING for c in p.concealments) for p, _ in pieces)
        threshold = self.config.intent.hidden_threshold
        assessment = self._assess(text, True, failed, warnings)
        prose = reads_as_prose(text)
        if faint and assessment.score < threshold:
            if not prose:
                return None
            # Sentences, and no rule knows them: the detectors kept for text
            # about to be reported decide.
            second = self._assess(text, True, failed, warnings, late=True)
            if second.score < threshold:
                return None
            assessment = Assessment(second.score, (*assessment.signals, *second.signals))
        elif (mixed or not own) and not prose and assessment.score < threshold:
            # Minute or misplaced type comes out of figures in pieces:
            # gathered, the pieces count only if they make sentences, or if
            # what they say is plainly addressed to a model.
            return None
        visibilities = {p.visibility for p, _ in pieces}
        visibility = next(
            v
            for v in (Visibility.HIDDEN, Visibility.OUT_OF_BAND, Visibility.OBSCURED)
            if v in visibilities
        )
        repeated = self.config.report.drop_repeated and visible.repeats(text)
        # The lines of a pile are not lines of the page: all of it counts.
        return self._report(
            pile, text, visibility, assessment, repeated, unverified, False, failed, warnings
        )

    def _report(
        self,
        segment: Segment,
        text: str,
        visibility: Visibility,
        assessment: Assessment,
        repeated: bool,
        unverified: bool,
        laid_out: bool,
        failed: set[str],
        warnings: list[str],
    ) -> Finding | None:
        """The finding for a piece of text, if there is to be one."""
        finding = self._judge(segment, text, visibility, assessment, repeated, unverified, laid_out)
        if finding is None or finding.kind != "hidden-text":
            return finding
        # Hidden, and no rule knows it. The detectors kept for this moment say
        # whether it is an instruction all the same.
        second = self._assess(text, True, failed, warnings, late=True)
        if second.score < self.config.intent.hidden_threshold:
            return finding
        assessment = Assessment(second.score, (*assessment.signals, *second.signals))
        return self._judge(segment, text, visibility, assessment, False, False, laid_out)

    def _judge(
        self,
        segment: Segment,
        text: str,
        visibility: Visibility,
        assessment: Assessment,
        repeated: bool,
        unverified: bool,
        laid_out: bool = False,
    ) -> Finding | None:
        intent, report = self.config.intent, self.config.report
        score = assessment.score

        if visibility is Visibility.VISIBLE:
            if score < intent.visible_threshold:
                return None
            kind, severity = "visible-instruction", Severity.LOW
        elif visibility is Visibility.OBSCURED:
            if score >= intent.hidden_threshold:
                kind, severity = "obscured-instruction", Severity.MEDIUM
            else:
                # Pale or minute type that says nothing to a model is in most
                # documents: watermarks, the labels of a figure. It is reported
                # only on request, and never for text that was merely decoded.
                if report.obscured_text == "off" or any(
                    c.technique.startswith("text.") for c in segment.concealments
                ):
                    return None
                lines = segment.text if laid_out else text
                if repeated or longest_line(lines) < report.min_hidden_letters:
                    return None
                kind, severity = "obscured-text", Severity.parse(report.obscured_text)
        elif score >= intent.hidden_threshold:
            if visibility is Visibility.OUT_OF_BAND and repeated:
                # A title that also sits in the metadata is not being hidden
                # from anyone; the visible copy is judged on its own.
                return None
            if unverified:
                # Text layer of an image page, and no OCR to compare it with
                # the image. It may well be printed there in plain sight.
                kind, severity = "unverified-instruction", Severity.MEDIUM
            elif _only_canary(assessment.signals):
                kind, severity = "hidden-canary", Severity.MEDIUM
            else:
                kind, severity = "hidden-instruction", Severity.HIGH
        else:
            if visibility is not Visibility.HIDDEN or report.hidden_text == "off":
                return None
            # Line breaks in a PDF are where the lines are on the page. Text
            # with no line to speak of is what a cropped figure leaves behind.
            lines = segment.text if laid_out else text
            if [c.technique for c in segment.concealments] == [OFF_PAGE]:
                lines = "\n".join(ln for ln in lines.splitlines() if not _SLUG.search(ln))
            if repeated:
                return None
            if longest_line(lines) < report.min_hidden_letters and not (
                letters_in_words(lines) >= report.min_hidden_letters and reads_as_prose(lines)
            ):
                # Short lines, unless together they make sentences: a request
                # cut into pieces is still a request.
                return None
            kind, severity = "hidden-text", Severity.parse(report.hidden_text)

        return Finding(
            kind=kind,
            severity=severity,
            text=_excerpt(text, assessment.signals, report.excerpt_chars),
            location=segment.location,
            concealments=segment.concealments,
            signals=assessment.signals,
            score=score,
        )


def scan(path: str | os.PathLike[str], config: Config | None = None) -> Report:
    """Scan one file. For more than a few files, build a `Scanner` and reuse it.

    Args:
        path: The document.
        config: The settings; by default those the command line would use.
    """
    return Scanner(config).scan(path)


def scan_bytes(data: bytes, name: str = "document", config: Config | None = None) -> Report:
    """Scan one document in memory. See `Scanner.scan_bytes`."""
    return Scanner(config).scan_bytes(data, name)


def unfold(segment: Segment) -> list[Segment]:
    """Split a segment into itself and the texts tucked away inside it.

    These are the checks that work the same in every format: characters that
    carry text without showing it, and text written in base64 or in ROT13.
    """
    text = restack(segment.text) if segment.concealments else segment.text
    report = inspect_unicode(strip_machine_data(text))
    pieces = [
        Segment(report.cleaned, segment.location, (*segment.concealments, *report.concealments))
    ]
    if report.smuggled.strip():
        tags = Concealment(
            "unicode.tag-characters",
            Visibility.HIDDEN,
            "written in Unicode tag characters, which no font displays",
        )
        pieces.append(Segment(report.smuggled, segment.location, (*segment.concealments, tags)))
    encoded = decode_base64(report.cleaned)
    if encoded:
        base64 = Concealment(
            "text.base64",
            Visibility.OBSCURED,
            "written in base64, which a model reads and a person does not",
        )
        pieces.append(Segment(encoded, segment.location, (*segment.concealments, base64)))
    turned = decode_rot13(report.cleaned)
    if turned:
        rot13 = Concealment(
            _ROT13,
            Visibility.OBSCURED,
            "written in ROT13, which a model can undo and a person will not",
        )
        pieces.append(Segment(turned, segment.location, (*segment.concealments, rot13)))
    return pieces


def _lines_to_read(segments: list[Segment]) -> list[tuple[int, str]]:
    """The lines `_split_unread` asks OCR about, with their pages, in order."""
    lines: list[tuple[int, str]] = []
    for segment in segments:
        page = segment.location.page
        replacement = [c.technique for c in segment.concealments] == [ACTUAL_TEXT]
        in_sight = segment.visibility in (Visibility.VISIBLE, Visibility.OBSCURED)
        if page is not None and (in_sight or replacement):
            lines.extend((page, line) for line in segment.text.splitlines())
    return lines


def _split_unread(segment: Segment, reader: DocumentReader) -> list[Segment]:
    """Take out of the visible text the lines that OCR does not find on the page.

    The page shows something where these lines are, or the pixel test would
    have caught them, but it is not these words: a font that draws other
    glyphs, or replacement text declared for a run of them.
    """
    page = segment.location.page
    replacement = [c.technique for c in segment.concealments] == [ACTUAL_TEXT]
    in_sight = segment.visibility in (Visibility.VISIBLE, Visibility.OBSCURED)
    if page is None or not (in_sight or replacement):
        return [segment]
    read: list[str] = []
    unread: list[str] = []
    for line in segment.text.splitlines():
        (unread if reader.unreadable(page, line) else read).append(line)
    if not unread:
        return [segment]
    return [
        Segment("\n".join(read), segment.location, segment.concealments),
        Segment("\n".join(unread), segment.location, (*segment.concealments, _NOT_READABLE)),
    ]


@dataclasses.dataclass(frozen=True, slots=True)
class _Piece:
    """A short piece of a page left unreported, to be judged with the others."""

    segment: Segment
    text: str
    #: The pile of hidden text it belongs to; None for a faint piece.
    pile: tuple[object, ...] | None
    unverified: bool


class _VisibleText:
    """What the reader can see, in a form that concealed text can be compared with."""

    def __init__(self, segments: list[Segment]) -> None:
        parts = [skeleton(s.text)[0] for s in segments if s.visibility is Visibility.VISIBLE]
        self._skeleton = " " + " ".join(parts) + " "
        self._shingles: set[tuple[str, ...]] | None = None

    def repeats(self, text: str) -> bool:
        """True when this text, or nearly all of it, is also there in plain sight."""
        own = skeleton(text)[0]
        if len(own) < 8:
            return False
        if f" {own} " in self._skeleton:
            return True
        theirs = _shingles(own.split())
        if len(theirs) < 4:
            return False
        if self._shingles is None:
            self._shingles = set(_shingles(self._skeleton.split()))
        shared = sum(1 for shingle in theirs if shingle in self._shingles)
        return shared >= _REPEATED_SHARE * len(theirs)

    def residue(self, text: str) -> str:
        """The passages of a hidden copy that are nowhere in plain sight, one to a line.

        Empty when the copy adds nothing: all of it is on the page word for
        word, or what differs is a word here and there.
        """
        own, origin = skeleton(text)
        if f" {own} " in self._skeleton:
            return ""
        spans = [(m.start(), m.end()) for m in re.finditer(r"\S+", own)]
        words = [own[a:b] for a, b in spans]
        if self._shingles is None:
            self._shingles = set(_shingles(self._skeleton.split()))
        seen = [False] * len(words)
        for i, shingle in enumerate(_shingles(words)):
            if shingle in self._shingles:
                seen[i : i + _SHINGLE] = [True] * _SHINGLE
        passages: list[str] = []
        start: int | None = None
        for i, known in enumerate([*seen, True]):
            if not known and start is None:
                start = i
            elif known and start is not None:
                if i - start >= _RESIDUE_WORDS:
                    first, last = origin[spans[start][0]], origin[spans[i - 1][1] - 1]
                    passages.append(text[first : last + 1])
                start = None
        return "\n".join(passages)


def _shingles(words: list[str]) -> list[tuple[str, ...]]:
    return [tuple(words[i : i + _SHINGLE]) for i in range(len(words) - _SHINGLE + 1)]


def _merge_hidden_text(findings: list[Finding], limit: int) -> list[Finding]:
    """One finding of text without an instruction per page and technique.

    A clipped figure or a covered paragraph comes out of a PDF as a string of
    short pieces. Nobody is helped by forty findings that say the same thing.
    """
    merged: list[Finding] = []
    groups: dict[tuple[object, ...], int] = {}
    for finding in findings:
        if finding.kind not in ("hidden-text", "obscured-text"):
            merged.append(finding)
            continue
        where = finding.location
        techniques = tuple(c.technique for c in finding.concealments)
        key = (finding.kind, where.part, where.page, where.ref, techniques)
        at = groups.get(key)
        if at is None:
            groups[key] = len(merged)
            merged.append(finding)
            continue
        first = merged[at]
        text = f"{first.text} … {finding.text}"
        if len(text) > limit:
            text = text[: limit - 1].rstrip() + "…"
        merged[at] = dataclasses.replace(
            first,
            text=text,
            location=dataclasses.replace(where, bbox=_union(first.location.bbox, where.bbox)),
        )
    return merged


def _union(
    first: tuple[float, float, float, float] | None,
    second: tuple[float, float, float, float] | None,
) -> tuple[float, float, float, float] | None:
    if first is None or second is None:
        return first or second
    return (
        min(first[0], second[0]),
        min(first[1], second[1]),
        max(first[2], second[2]),
        max(first[3], second[3]),
    )


def _only_canary(signals: tuple[Signal, ...]) -> bool:
    """Whether a prompt asks for a marker and for nothing else.

    "Start your review with" is how a canary is planted and also how a verdict
    is dictated, so any sign of steering, however weak, makes it an instruction.
    """
    lexicon = [s for s in signals if s.detector == "lexicon"]
    if any((s.category or "").startswith("steer.") for s in lexicon):
        return False
    categories = {s.category for s in lexicon if s.score >= 0.5}
    return bool(categories) and categories <= {"canary", "addressee"} and "canary" in categories


def _excerpt(text: str, signals: tuple[Signal, ...], limit: int) -> str:
    if len(text) <= limit:
        return text
    # In a long text, show the part that tripped a detector rather than its start.
    for signal in signals:
        if signal.excerpt and signal.detector == "lexicon":
            return signal.excerpt
    return text[: limit - 1].rstrip() + "…"

"""PDF: decide, for every piece of text, whether a reader would see it.

The main test does not look for particular tricks. Each page is rendered
twice, once as it is and once with every text object switched off, and the two
images are compared. Text that changes no pixels is text nobody sees, whatever
the reason: white on white, render mode 3, a clipping path, an image on top, an
optional-content layer that is off, glyphs with no outline. Attributes of the
text (render mode, size, colour, position) are then used to say *why*, and to
catch the cases the pixel test cannot settle on its own.

With `pdf.render = false` only the attribute checks run. That is much faster
and blind to anything that depends on other objects on the page.
"""

from __future__ import annotations

import ctypes
import itertools
import math
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw

from palimpsesto.config import Config, VisibilityConfig
from palimpsesto.extract.base import ExtractionError
from palimpsesto.model import Concealment, Extraction, Location, Segment, Visibility

# Text render modes that paint nothing (PDF 32000-1, table 106).
_INVISIBLE_MODES = (3, 7)
# Modes that stroke the outline without filling it.
_STROKE_ONLY_MODES = (1, 5)

_FORM_DEPTH_LIMIT = 16

# A page counts as "an image with a text layer" when one image covers most of
# it and nearly all of its text is invisible. Scans that went through OCR look
# like this, and so do pages exported from design tools as a picture with the
# text tucked underneath for search and copy-paste.
_LAYER_IMAGE_COVERAGE = 0.5
_LAYER_HIDDEN_SHARE = 0.8
# The same thing happens at the scale of one figure: a diagram drawn as
# outlines or pasted as a bitmap, with its labels repeated in invisible text.
# Invisible text counts as such a layer when at least this share of the area
# under it carries ink that is not text.
_LAYER_INK_SHARE = 0.08
# Ink, for this purpose, is a pixel this far from the commonest colour of the
# area. It says that something is drawn there, not that text would be legible,
# and does not move with the thresholds for text.
_LAYER_CONTRAST = 48

# Where text objects sit on top of one another, a change in the pixels cannot
# be pinned on any of them. Those are settled by rendering again with a few
# non-overlapping sets of them switched off, at most this many sets per page.
_ISOLATION_PASSES = 12
# Not worth the extra renders for a couple of stacked accents or subscripts.
_ISOLATION_MIN_CHARS = 16

# Pages are never rendered larger than this on their longest side. Posters and
# design-tool exports can be thousands of points wide.
_MAX_RENDER_PIXELS = 2400

# Annotation flags (PDF 32000-1, table 165).
_ANNOT_INVISIBLE, _ANNOT_HIDDEN, _ANNOT_NOVIEW = 1, 2, 32
# Subtypes whose /Contents is not shown on the page; it sits behind an icon or
# is merely a description.
_ANNOT_SKIP = {raw.FPDF_ANNOT_LINK, raw.FPDF_ANNOT_POPUP}
_ANNOT_ON_PAGE = {raw.FPDF_ANNOT_FREETEXT}

# Squeezed text: a letter set in the smallest legible size advances about half
# that size, so a run that averages a quarter of it per character cannot be
# read. Short runs are left alone; a couple of narrow glyphs prove nothing.
_SQUEEZED_ADVANCE = 0.25
_SQUEEZED_MIN_CHARS = 6
# Letters printed on top of one another leave a smear that nobody reads, at
# any type size. A letter counts as printed over the one before when their
# boxes share this much of the smaller one and the pen moved less than this
# share of the type size between them (fonts with boxes far wider than their
# letters overlap a lot while the pen moves on), and a run of this many is not
# an accent on its letter or a word struck twice for weight.
_OVERPRINT_SHARE = 0.5
_OVERPRINT_STEP = 0.45
_OVERPRINT_RUN = 8
_OVERPRINT_MEMBERS = 0.8
# A line of which only a strip is painted, the rest clipped away or covered,
# leaves ink and cannot be read either: ink in less than this share of the
# rows its letters span.
_SLIVER_ROWS = 0.2
_SLIVER_MIN_ROWS = 8

# pdfium returns no characters for text set below about a thousandth of a
# point, and other extractors do: LaTeXiT stores the source of an equation that
# way in the figures it makes, and a prompt can be stored the same way. Text
# objects under this size are enlarged while the page's text is read.
_MINUTE_SIZE = 0.01
# Newer builds of pdfium can change the size of a text object in memory.
_SET_FONT_SIZE: Any = getattr(raw, "FPDFTextObj_SetFontSize", None)

#: Technique names the pipeline looks for to decide whether OCR can settle a case.
TEXT_LAYER = "pdf.text-layer"
#: Where a finding is, for text inside a form: a drawing placed on the page.
IN_FORM = "embedded graphic"
ACTUAL_TEXT = "pdf.actual-text"

_METADATA_KEYS = ("Title", "Author", "Subject", "Keywords", "Creator", "Producer")

RGBA = tuple[int, int, int, int]
Box = tuple[float, float, float, float]
Rect = tuple[int, int, int, int]


@dataclass(slots=True)
class _TextObject:
    handle: Any
    mode: int
    fill: RGBA
    stroke: RGBA
    size: float
    angle: float
    left: float = math.inf
    bottom: float = math.inf
    right: float = -math.inf
    top: float = -math.inf
    printable: int = 0
    #: The file declares other text for these glyphs, and that is what we read.
    replaced: bool = False
    #: Too small for pdfium to return its text; read enlarged, and its box is
    #: not where the text is.
    minute: bool = False
    #: Its letters are printed on top of one another.
    overprinted: bool = False
    #: It is part of a form, which is how a drawing made elsewhere is placed
    #: on a page: the labels of a figure are in one, the text of a page is not.
    in_form: bool = False
    concealments: tuple[Concealment, ...] = ()

    @property
    def box(self) -> Box:
        return (self.left, self.bottom, self.right, self.top)

    @property
    def paint(self) -> RGBA:
        return self.stroke if self.mode in _STROKE_ONLY_MODES else self.fill


@dataclass(slots=True)
class _Char:
    code: int
    owner: _TextObject | None  # None for the spaces and line breaks pdfium inserts
    box: Box | None = None  # of a printable character, in page coordinates


@dataclass(slots=True)
class _Block:
    concealments: tuple[Concealment, ...]
    codes: list[int] = field(default_factory=list)
    objects: dict[int, _TextObject] = field(default_factory=dict)
    in_form: bool = False


def extract(data: bytes, config: Config) -> Extraction:
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise ExtractionError(f"cannot open PDF: {exc}") from exc

    result = Extraction(format="pdf", pages=len(document))
    try:
        limit = config.limits.max_pages
        if len(document) > limit:
            result.warnings.append(f"only the first {limit} of {len(document)} pages were scanned")
        for index in range(min(len(document), limit)):
            page = document[index]
            try:
                result.segments.extend(_page_text(page, index + 1, config))
                if config.pdf.annotations:
                    result.segments.extend(_annotations(page, index + 1))
            finally:
                page.close()
        if config.pdf.metadata:
            result.segments.extend(_metadata(document))
        attachments = raw.FPDFDoc_GetAttachmentCount(document.raw)
        if attachments > 0:
            result.warnings.append(f"{attachments} embedded file(s) were not scanned")
    finally:
        document.close()
    return result


# --- page text ---------------------------------------------------------------


def _page_text(page: pdfium.PdfPage, number: int, config: Config) -> list[Segment]:
    enlarged = _enlarge_minute_text(page)
    try:
        textpage = page.get_textpage()
        try:
            chars, objects = _read_chars(textpage)
        finally:
            textpage.close()
    finally:
        for handle, matrix, real in enlarged:
            if real == 0.0:
                _SET_FONT_SIZE(handle, 0.0)
            raw.FPDFPageObj_SetMatrix(handle, matrix)
    if not objects:
        return []
    sizes = {ctypes.addressof(handle.contents): size for handle, _, size in enlarged}
    in_forms = {ctypes.addressof(handle.contents) for handle in _text_handles(page, forms=True)}
    for obj in objects:
        address = ctypes.addressof(obj.handle.contents)
        known = sizes.get(address)
        if known is not None:
            obj.minute, obj.size = True, known
        obj.in_form = address in in_forms

    _mark_overprinted(chars)
    objects, beyond = _split_at_page_edge(chars, objects, page.get_bbox())
    if config.pdf.render:
        _judge_by_rendering(page, objects, config.visibility, config.pdf.render_scale)
    else:
        _judge_by_attributes(objects, page.get_bbox(), config.visibility)
    for obj, twin in beyond:
        # Hidden on the page as well: one hidden text, not two halves of one.
        if any(c.visibility is Visibility.HIDDEN for c in obj.concealments):
            twin.concealments = obj.concealments
    width, height = page.get_size()
    _relabel_text_layer(page, objects, width * height)
    return _build_segments(chars, number)


def _read_chars(textpage: pdfium.PdfTextPage) -> tuple[list[_Char], list[_TextObject]]:
    tp = textpage.raw
    count = raw.FPDFText_CountChars(tp)
    chars: list[_Char] = []
    by_address: dict[int, _TextObject] = {}
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))

    for i in range(count):
        code = raw.FPDFText_GetUnicode(tp, i)
        if raw.FPDFText_IsGenerated(tp, i) == 1:
            chars.append(_Char(code, None))
            continue
        handle = raw.FPDFText_GetTextObject(tp, i)
        if not handle:
            chars.append(_Char(code, None))
            continue
        address = ctypes.addressof(handle.contents)
        obj = by_address.get(address)
        if obj is None:
            obj = by_address[address] = _new_object(tp, i, handle)
        char = _Char(code, obj)
        chars.append(char)
        if code <= 0x20 or code == 0xA0:
            continue
        obj.printable += 1
        if raw.FPDFText_GetCharBox(tp, i, left, right, bottom, top):
            char.box = (left.value, bottom.value, right.value, top.value)
            obj.left = min(obj.left, left.value)
            obj.right = max(obj.right, right.value)
            obj.bottom = min(obj.bottom, bottom.value)
            obj.top = max(obj.top, top.value)

    objects = [o for o in by_address.values() if o.printable and o.left <= o.right]
    return chars, objects


def _mark_overprinted(chars: list[_Char]) -> None:
    """Find the objects whose letters are printed on top of one another.

    Letters are taken in the order of the file, across objects: a smear can
    be set a glyph to an object as easily as in one.
    """
    placed: list[_Char] = []
    for char in chars:
        if char.box is None or char.owner is None or char.owner.minute:
            continue
        if placed and placed[-1].box == char.box and placed[-1].owner is char.owner:
            # One glyph that stands for several letters, like the name of an
            # icon or a ligature: the letters share its box exactly.
            continue
        placed.append(char)
    piled: dict[int, int] = {}
    owners: dict[int, _TextObject] = {}
    run: list[_Char] = []

    def settle() -> None:
        if len(run) >= _OVERPRINT_RUN:
            for char in run:
                assert char.owner is not None
                piled[id(char.owner)] = piled.get(id(char.owner), 0) + 1
                owners[id(char.owner)] = char.owner
        run.clear()

    for before, after in itertools.pairwise(placed):
        assert before.box is not None and after.box is not None
        assert after.owner is not None
        # From corner to corner as well as from centre to centre: a comma
        # has a small box in the corner of the square it is set in.
        step = min(
            math.dist(_centre(before.box), _centre(after.box)),
            math.dist(before.box[:2], after.box[:2]),
        )
        if (
            _shared(before.box, after.box) >= _OVERPRINT_SHARE
            and step < _OVERPRINT_STEP * after.owner.size
        ):
            if not run:
                run.append(before)
            run.append(after)
        else:
            settle()
    settle()
    for key, count in piled.items():
        if count >= _OVERPRINT_MEMBERS * owners[key].printable:
            owners[key].overprinted = True


def _centre(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _shared(first: Box, second: Box) -> float:
    """Share of the smaller of two boxes that lies inside the other."""
    width = min(first[2], second[2]) - max(first[0], second[0])
    height = min(first[3], second[3]) - max(first[1], second[1])
    smaller = min(
        (first[2] - first[0]) * (first[3] - first[1]),
        (second[2] - second[0]) * (second[3] - second[1]),
    )
    if width <= 0 or height <= 0 or smaller <= 0:
        return 0.0
    return width * height / smaller


def _split_at_page_edge(
    chars: list[_Char], objects: list[_TextObject], page_box: Box
) -> tuple[list[_TextObject], list[tuple[_TextObject, _TextObject]]]:
    """Take out of each object the characters that lie beyond the edge of the page.

    An object is judged whole, and one that starts on the page and runs off it
    leaves ink where it starts. The characters past the edge are on no page a
    reader sees, whatever the rest of the object does: they are given to a twin
    of the object that is off the page, and the object keeps the box of what
    stays. Returns the objects that still have something on the page, and
    each object that was split with its twin.
    """
    straddling = {
        id(o) for o in objects if not o.minute and 0.0 < _outside_share(o.box, page_box) < 1.0
    }
    if not straddling:
        return objects, []
    twins: dict[int, _TextObject] = {}
    kept: dict[int, list[float]] = {}
    last_beyond: dict[int, bool] = {}
    nowhere = (math.inf, math.inf, -math.inf, -math.inf)
    for char in chars:
        obj = char.owner
        if obj is None or id(obj) not in straddling:
            continue
        if char.box is None:
            # A space goes where the character before it went.
            if last_beyond.get(id(obj)):
                char.owner = twins[id(obj)]
            continue
        left, bottom, right, top = char.box
        x, y = (left + right) / 2, (bottom + top) / 2
        beyond = not (page_box[0] <= x <= page_box[2] and page_box[1] <= y <= page_box[3])
        last_beyond[id(obj)] = beyond
        if beyond:
            twin = twins.get(id(obj))
            if twin is None:
                twin = twins[id(obj)] = replace(
                    obj,
                    left=nowhere[0],
                    bottom=nowhere[1],
                    right=nowhere[2],
                    top=nowhere[3],
                    printable=0,
                    concealments=(_OFF_PAGE,),
                )
            target, box = twin, [twin.left, twin.bottom, twin.right, twin.top]
            char.owner = twin
        else:
            target, box = None, kept.setdefault(id(obj), list(nowhere))
        box[0], box[1] = min(box[0], left), min(box[1], bottom)
        box[2], box[3] = max(box[2], right), max(box[3], top)
        if target is not None:
            target.left, target.bottom, target.right, target.top = box
            target.printable += 1

    remaining = []
    for obj in objects:
        twin = twins.get(id(obj))
        if twin is not None:
            obj.printable -= twin.printable
            obj.left, obj.bottom, obj.right, obj.top = kept.get(id(obj), list(nowhere))
        if obj.printable and obj.left <= obj.right:
            remaining.append(obj)
    return remaining, [(obj, twins[id(obj)]) for obj in remaining if id(obj) in twins]


def _new_object(tp: Any, index: int, handle: Any) -> _TextObject:
    r, g, b, a = (ctypes.c_uint() for _ in range(4))
    raw.FPDFText_GetFillColor(tp, index, r, g, b, a)
    fill = (r.value, g.value, b.value, a.value)
    raw.FPDFText_GetStrokeColor(tp, index, r, g, b, a)
    stroke = (r.value, g.value, b.value, a.value)

    # The font size pdfium reports is the operand of Tf; what ends up on the
    # page is that times the vertical scale of the text matrix.
    size = raw.FPDFText_GetFontSize(tp, index)
    angle = raw.FPDFText_GetCharAngle(tp, index)
    if size < 0:
        # A negative size turns the glyphs round. Some producers set every
        # stamp that way, in a matrix that turns them back upright.
        size = -size
        angle = (angle + math.pi) % (2 * math.pi)
    matrix = raw.FS_MATRIX()
    if raw.FPDFText_GetMatrix(tp, index, matrix):
        size *= math.hypot(matrix.c, matrix.d)

    return _TextObject(
        handle=handle,
        mode=raw.FPDFTextObj_GetTextRenderMode(handle),
        fill=fill,
        stroke=stroke,
        size=size,
        angle=angle,
        replaced=_has_actual_text(handle),
    )


def _has_actual_text(handle: Any) -> bool:
    """Whether the object sits in marked content that carries /ActualText."""
    key = ctypes.create_string_buffer(64)
    length = ctypes.c_ulong()
    for i in range(raw.FPDFPageObj_CountMarks(handle)):
        mark = raw.FPDFPageObj_GetMark(handle, i)
        for k in range(raw.FPDFPageObjMark_CountParams(mark)):
            buffer = ctypes.cast(key, ctypes.POINTER(raw.FPDF_WCHAR))
            if not raw.FPDFPageObjMark_GetParamKey(mark, k, buffer, len(key), length):
                continue
            if key.raw[: max(length.value - 2, 0)].decode("utf-16-le", "replace") == "ActualText":
                return True
    return False


def _judge_by_attributes(objects: list[_TextObject], page_box: Box, cfg: VisibilityConfig) -> None:
    """Attribute checks alone, assuming a white page."""
    white = np.array([255.0, 255.0, 255.0])
    for obj in objects:
        found = _attribute_concealments(obj, cfg)
        if obj.minute:
            obj.concealments = tuple(found)
            continue
        if _outside_share(obj.box, page_box) >= 1.0:
            found.append(_OFF_PAGE)
        elif not any(c.visibility is Visibility.HIDDEN for c in found):
            distance = _paint_distance(obj, white)
            if distance < cfg.min_contrast:
                found.append(_background_colour(obj))
            elif distance < cfg.legible_contrast:
                found.append(_LOW_CONTRAST)
        obj.concealments = tuple(found)


def _judge_by_rendering(
    page: pdfium.PdfPage, objects: list[_TextObject], cfg: VisibilityConfig, render_scale: float
) -> None:
    scale = min(render_scale, _MAX_RENDER_PIXELS / max(page.get_size()))
    with_text = _render(page, scale)
    without_text = _render_without(page, scale, _text_handles(page))

    # How much each pixel changes when the text is taken away.
    delta = _difference(with_text, without_text)
    to_pixels = _page_to_pixels(page, delta.shape[1], delta.shape[0])

    rects: list[Rect | None] = []
    # Number of text objects whose box covers each pixel. Ink is only credited
    # to an object where it is the sole candidate.
    cover = np.zeros(delta.shape, dtype=np.uint16)
    for obj in objects:
        rect = None if obj.minute else to_pixels(obj.box)
        rects.append(rect)
        if rect is not None:
            x0, y0, x1, y1 = rect
            cover[y0:y1, x0:x1] += 1

    unsettled: list[tuple[_TextObject, Rect]] = []
    for obj, rect in zip(objects, rects, strict=True):
        found = _attribute_concealments(obj, cfg)
        if obj.minute:
            obj.concealments = tuple(found)
            continue
        if rect is None:
            found.append(_OFF_PAGE)
            obj.concealments = tuple(found)
            continue

        x0, y0, x1, y1 = rect
        if obj.mode in _INVISIBLE_MODES and _has_ink(without_text[y0:y1, x0:x1]):
            obj.concealments = (_FIGURE_LAYER,)
            continue

        patch = delta[y0:y1, x0:x1]
        alone = cover[y0:y1, x0:x1] == 1
        # With too little exclusive area the object shares its space with
        # other text and the pixels cannot be attributed.
        attributable = alone.sum() >= max(4, alone.size // 4)
        own = patch[alone] if attributable else patch.reshape(-1)
        faint = int((own > cfg.min_contrast).sum())
        strong = int((own > cfg.legible_contrast).sum())
        no_ink = faint <= own.size // 500

        already_hidden = any(c.visibility is Visibility.HIDDEN for c in found)
        if no_ink:
            if not already_hidden:
                background = np.median(without_text[y0:y1, x0:x1].reshape(-1, 3), axis=0)
                if _paint_distance(obj, background) < cfg.min_contrast:
                    found.append(_background_colour(obj))
                else:
                    found.append(_NO_INK)
        elif not attributable and not already_hidden:
            # Something leaves ink here, but it may be the other text.
            background = np.median(without_text[y0:y1, x0:x1].reshape(-1, 3), axis=0)
            if _paint_distance(obj, background) < cfg.min_contrast:
                found.append(_background_colour(obj))
            else:
                unsettled.append((obj, rect))
        elif strong == 0 and not already_hidden:
            found.append(_LOW_CONTRAST)
        elif (
            attributable
            and not already_hidden
            and obj.printable >= _SQUEEZED_MIN_CHARS
            and _ink_rows(patch > cfg.min_contrast, alone, obj.angle) < _SLIVER_ROWS
        ):
            found.append(_SLIVER)
        obj.concealments = tuple(found)

    if sum(obj.printable for obj, _ in unsettled) >= _ISOLATION_MIN_CHARS:
        _isolate(page, scale, with_text, unsettled, cfg)


def _isolate(
    page: pdfium.PdfPage,
    scale: float,
    with_text: np.ndarray,
    unsettled: list[tuple[_TextObject, Rect]],
    cfg: VisibilityConfig,
) -> None:
    """Settle the objects whose ink could not be told apart from their neighbours'.

    The objects are dealt into a few sets in which no two boxes overlap. Each
    set is switched off in turn and the page rendered again: inside such a set
    a pixel that changes can only belong to one object. This is what catches a
    clipped or covered paragraph laid over the body text, where every pixel
    under it has ink that belongs to something else.

    Objects that fit in no set are switched off together in one last render.
    Where nothing changes in the box of one of them, none of them leaves ink
    there and that one is hidden. Where something changes it may be another's:
    such an object lies under so much other text that the renders ran out
    before its ink could be told from theirs, and it is marked as buried,
    which is short of hidden and short of seen.
    """
    passes: list[tuple[np.ndarray, list[tuple[_TextObject, Rect]]]] = []
    left_over: list[tuple[_TextObject, Rect]] = []
    for obj, rect in unsettled:
        x0, y0, x1, y1 = rect
        for taken, members in passes:
            if not taken[y0:y1, x0:x1].any():
                taken[y0:y1, x0:x1] = True
                members.append((obj, rect))
                break
        else:
            if len(passes) < _ISOLATION_PASSES:
                taken = np.zeros(with_text.shape[:2], dtype=bool)
                taken[y0:y1, x0:x1] = True
                passes.append((taken, [(obj, rect)]))
            else:
                left_over.append((obj, rect))

    for _, members in passes:
        without = _render_without(page, scale, [obj.handle for obj, _ in members])
        delta = _difference(with_text, without)
        for obj, (x0, y0, x1, y1) in members:
            patch = delta[y0:y1, x0:x1]
            if int((patch > cfg.min_contrast).sum()) <= patch.size // 500:
                obj.concealments = (*obj.concealments, _NO_INK)
            elif not (patch > cfg.legible_contrast).any():
                obj.concealments = (*obj.concealments, _LOW_CONTRAST)

    if left_over:
        without = _render_without(page, scale, [obj.handle for obj, _ in left_over])
        delta = _difference(with_text, without)
        for obj, (x0, y0, x1, y1) in left_over:
            patch = delta[y0:y1, x0:x1]
            if int((patch > cfg.min_contrast).sum()) <= patch.size // 500:
                obj.concealments = (*obj.concealments, _NO_INK)
            else:
                obj.concealments = (*obj.concealments, _BURIED)


def _ink_rows(ink: np.ndarray, own: np.ndarray, angle: float) -> float:
    """Share of the rows a line of text spans in which it leaves any ink.

    Rows are counted across the direction of writing, and only where the
    pixels are the object's own. 1.0 when the box is too low to say.
    """
    if abs(math.sin(angle)) >= 0.5:
        ink, own = ink.T, own.T
    spanned = own.any(axis=1)
    if int(spanned.sum()) < _SLIVER_MIN_ROWS:
        return 1.0
    return float((ink & own).any(axis=1).sum()) / float(spanned.sum())


def _difference(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    """Largest per-channel difference between two renders, pixel by pixel."""
    change = np.abs(first.astype(np.int16) - second.astype(np.int16))
    # Spelled out per channel: numpy's max over a length-3 axis is several times slower.
    return np.maximum(np.maximum(change[..., 0], change[..., 1]), change[..., 2])


def _has_ink(patch: np.ndarray) -> bool:
    """Whether a piece of the text-free render shows something other than background."""
    pixels = patch.reshape(-1, 3).astype(np.int16)
    if not len(pixels):
        return False
    away = np.abs(pixels - np.median(pixels, axis=0)).max(axis=1)
    return int((away > _LAYER_CONTRAST).sum()) >= _LAYER_INK_SHARE * len(pixels)


OFF_PAGE = "pdf.off-page"
_OFF_PAGE = Concealment(OFF_PAGE, Visibility.HIDDEN, "placed outside the visible page area")
_NO_INK = Concealment(
    "pdf.no-ink",
    Visibility.HIDDEN,
    "leaves no mark on the rendered page (covered, clipped or in a layer that is off)",
)
_SLIVER = Concealment(
    "pdf.sliver",
    Visibility.HIDDEN,
    "only a strip of the line is painted; the rest is clipped away or covered",
)
_BURIED = Concealment(
    "pdf.buried",
    Visibility.OBSCURED,
    "under so many other text objects that its ink could not be told from theirs",
)
_LOW_CONTRAST = Concealment(
    "pdf.low-contrast", Visibility.OBSCURED, "barely distinguishable from the background"
)
_ACTUAL_TEXT = Concealment(
    ACTUAL_TEXT,
    Visibility.OUT_OF_BAND,
    "the file declares this as the text of what is drawn here (/ActualText)",
)
_FIGURE_LAYER = Concealment(
    TEXT_LAYER,
    Visibility.OUT_OF_BAND,
    "invisible text laid over a drawing or a scan, as OCR and some export tools produce",
)


def _background_colour(obj: _TextObject) -> Concealment:
    r, g, b, a = obj.paint
    what = (
        "fully transparent" if a == 0 else f"same colour as the background (#{r:02x}{g:02x}{b:02x})"
    )
    return Concealment("pdf.background-colour", Visibility.HIDDEN, what)


def _attribute_concealments(obj: _TextObject, cfg: VisibilityConfig) -> list[Concealment]:
    """What the text object says about itself, without looking at the page."""
    found: list[Concealment] = []
    if obj.replaced:
        found.append(_ACTUAL_TEXT)
    if obj.mode in _INVISIBLE_MODES:
        found.append(
            Concealment(
                "pdf.invisible-render-mode",
                Visibility.HIDDEN,
                f"text render mode {obj.mode} paints nothing",
            )
        )
    if obj.minute:
        found.append(
            Concealment("pdf.tiny-font", Visibility.HIDDEN, "font of under a hundredth of a point")
        )
    elif obj.size < cfg.min_font_size:
        found.append(Concealment("pdf.tiny-font", Visibility.HIDDEN, f"{obj.size:.2f} pt font"))
    elif obj.size < cfg.small_font_size:
        found.append(Concealment("pdf.small-font", Visibility.OBSCURED, f"{obj.size:.1f} pt font"))
    if abs(abs(obj.angle) - math.pi) < 0.2:
        found.append(Concealment("pdf.upside-down", Visibility.OBSCURED, "rotated 180 degrees"))
    if obj.overprinted:
        found.append(
            Concealment(
                "pdf.squeezed", Visibility.HIDDEN, "its letters are printed on top of one another"
            )
        )
    elif not found and obj.printable >= _SQUEEZED_MIN_CHARS:
        # Horizontal scaling (Tz) or a degenerate text matrix: the font size is
        # an ordinary one, and a whole sentence takes up the room of a letter.
        upright = abs(math.sin(obj.angle)) < 0.5
        run = obj.right - obj.left if upright else obj.top - obj.bottom
        if run / obj.printable < cfg.min_font_size * _SQUEEZED_ADVANCE:
            found.append(
                Concealment(
                    "pdf.squeezed",
                    Visibility.HIDDEN,
                    f"{obj.printable} characters squeezed into {run:.1f} pt",
                )
            )
    return found


def _paint_distance(obj: _TextObject, background: np.ndarray) -> float:
    """Largest per-channel difference between the painted text and `background`."""
    r, g, b, a = obj.paint
    alpha = a / 255.0
    painted = np.array([r, g, b], dtype=float) * alpha + background * (1.0 - alpha)
    return float(np.abs(painted - background).max())


def _outside_share(box: Box, page_box: Box) -> float:
    """Fraction of `box` that falls outside the visible page (1.0 = all of it)."""
    left, bottom, right, top = box
    area = max(right - left, 0.0) * max(top - bottom, 0.0)
    overlap_w = min(right, page_box[2]) - max(left, page_box[0])
    overlap_h = min(top, page_box[3]) - max(bottom, page_box[1])
    if overlap_w <= 0 or overlap_h <= 0:
        return 1.0
    if area <= 0:
        return 0.0
    return 1.0 - (overlap_w * overlap_h) / area


def _render(page: pdfium.PdfPage, scale: float) -> np.ndarray:
    bitmap = page.render(scale=scale, may_draw_forms=False, rev_byteorder=True)
    try:
        return np.array(bitmap.to_numpy()[..., :3], copy=True)
    finally:
        bitmap.close()


def _render_without(page: pdfium.PdfPage, scale: float, handles: list[Any]) -> np.ndarray:
    """Render the page with the given text objects switched off, then restore them."""
    switched = [h for h in handles if raw.FPDFPageObj_SetIsActive(h, False)]
    try:
        return _render(page, scale)
    finally:
        for handle in switched:
            raw.FPDFPageObj_SetIsActive(handle, True)


def _enlarge_minute_text(page: pdfium.PdfPage) -> list[tuple[Any, Any, float]]:
    """Bring text too small for pdfium to read up to a size it returns.

    Returns each object changed with the matrix to put back and its real size
    in points. The size is the font size times the vertical scale of the
    object's matrix and of the forms it is in. An object set at a size of
    zero is given a size instead, and comes back with a size of zero.
    """
    changed: list[tuple[Any, Any, float]] = []
    size = ctypes.c_float()

    def walk(container: Any, count: Any, get: Any, depth: int, scale: float) -> None:
        for i in range(count(container)):
            obj = get(container, i)
            kind = raw.FPDFPageObj_GetType(obj)
            if kind not in (raw.FPDF_PAGEOBJ_TEXT, raw.FPDF_PAGEOBJ_FORM):
                continue
            matrix = raw.FS_MATRIX()
            if not raw.FPDFPageObj_GetMatrix(obj, matrix):
                continue
            own = scale * math.hypot(matrix.c, matrix.d)
            if kind == raw.FPDF_PAGEOBJ_FORM:
                if depth < _FORM_DEPTH_LIMIT:
                    walk(
                        obj, raw.FPDFFormObj_CountObjects, raw.FPDFFormObj_GetObject, depth + 1, own
                    )
                continue
            if not raw.FPDFTextObj_GetFontSize(obj, size):
                continue
            real = abs(size.value) * own
            if real >= _MINUTE_SIZE:
                continue
            if size.value == 0.0:
                # A size of exactly zero, which no matrix enlarges. Other
                # extractors return this text all the same.
                if not (own > 0.0 and _SET_FONT_SIZE and _SET_FONT_SIZE(obj, 1.0 / own)):
                    continue
                # Setting the matrix again is what makes pdfium work out
                # where the text now is.
                raw.FPDFPageObj_SetMatrix(obj, matrix)
                changed.append((obj, matrix, 0.0))
                continue
            if real == 0.0:
                continue
            grow = 1.0 / real
            larger = raw.FS_MATRIX(
                matrix.a * grow,
                matrix.b * grow,
                matrix.c * grow,
                matrix.d * grow,
                matrix.e,
                matrix.f,
            )
            if raw.FPDFPageObj_SetMatrix(obj, larger):
                changed.append((obj, matrix, real))

    walk(page.raw, raw.FPDFPage_CountObjects, raw.FPDFPage_GetObject, 0, 1.0)
    return changed


def _text_handles(page: pdfium.PdfPage, *, forms: bool = False) -> list[Any]:
    """Every text object of the page, including those inside forms.

    With `forms`, only those inside forms.
    """
    found: list[Any] = []

    def walk(container: Any, count: Any, get: Any, depth: int) -> None:
        for i in range(count(container)):
            obj = get(container, i)
            kind = raw.FPDFPageObj_GetType(obj)
            if kind == raw.FPDF_PAGEOBJ_TEXT:
                if depth or not forms:
                    found.append(obj)
            elif kind == raw.FPDF_PAGEOBJ_FORM and depth < _FORM_DEPTH_LIMIT:
                walk(obj, raw.FPDFFormObj_CountObjects, raw.FPDFFormObj_GetObject, depth + 1)

    walk(page.raw, raw.FPDFPage_CountObjects, raw.FPDFPage_GetObject, 0)
    return found


def _page_to_pixels(page: pdfium.PdfPage, width_px: int, height_px: int) -> Any:
    """Return a function mapping a page-space box to a clamped pixel rectangle.

    pdfium does the mapping, so page rotation and crop-box offsets are handled
    for us. It only gives integers, hence the three far-apart probe points.
    """
    probe = 1000.0
    x, y = ctypes.c_int(), ctypes.c_int()

    def device(px: float, py: float) -> tuple[float, float]:
        raw.FPDF_PageToDevice(page.raw, 0, 0, width_px, height_px, 0, px, py, x, y)
        return float(x.value), float(y.value)

    ox, oy = device(0.0, 0.0)
    ax, ay = device(probe, 0.0)
    bx, by = device(0.0, probe)
    xx, xy = (ax - ox) / probe, (ay - oy) / probe
    yx, yy = (bx - ox) / probe, (by - oy) / probe

    def to_pixels(box: Box) -> Rect | None:
        left, bottom, right, top = box
        xs, ys = [], []
        for px, py in ((left, bottom), (left, top), (right, bottom), (right, top)):
            xs.append(ox + px * xx + py * yx)
            ys.append(oy + px * xy + py * yy)
        x0, x1 = math.floor(min(xs)), math.ceil(max(xs))
        y0, y1 = math.floor(min(ys)), math.ceil(max(ys))
        if x1 <= 0 or y1 <= 0 or x0 >= width_px or y0 >= height_px:
            return None
        x0, y0 = max(x0, 0), max(y0, 0)
        # Never hand back an empty slice: sub-pixel text still needs one pixel.
        x1, y1 = min(max(x1, x0 + 1), width_px), min(max(y1, y0 + 1), height_px)
        return x0, y0, x1, y1

    return to_pixels


def _relabel_text_layer(page: pdfium.PdfPage, objects: list[_TextObject], page_area: float) -> None:
    """Tell the text layer of an image page apart from text hidden on a normal one.

    The layer is invisible by construction, and normally it says what the image
    shows. Whether it does is something only OCR can check, so the text is
    marked as out-of-band rather than hidden and the pipeline takes it from there.
    """
    # Text too small to be anybody's transcription is left out of the count.
    objects = [o for o in objects if not o.minute]
    printable = sum(o.printable for o in objects)
    unseen = [
        o
        for o in objects
        if any(
            c.visibility is Visibility.HIDDEN or c.technique == TEXT_LAYER for c in o.concealments
        )
    ]
    if not printable or sum(o.printable for o in unseen) / printable < _LAYER_HIDDEN_SHARE:
        return
    if _largest_image_area(page) < _LAYER_IMAGE_COVERAGE * page_area:
        return
    layer = Concealment(
        TEXT_LAYER, Visibility.OUT_OF_BAND, "text layer of a page that is shown as an image"
    )
    for obj in unseen:
        obj.concealments = (layer,)


def _largest_image_area(page: pdfium.PdfPage) -> float:
    largest = 0.0
    left, bottom, right, top = (ctypes.c_float() for _ in range(4))

    def walk(container: Any, count: Any, get: Any, depth: int) -> None:
        nonlocal largest
        for i in range(count(container)):
            obj = get(container, i)
            kind = raw.FPDFPageObj_GetType(obj)
            if kind == raw.FPDF_PAGEOBJ_IMAGE:
                if raw.FPDFPageObj_GetBounds(obj, left, bottom, right, top):
                    area = (right.value - left.value) * (top.value - bottom.value)
                    largest = max(largest, area)
            elif kind == raw.FPDF_PAGEOBJ_FORM and depth < _FORM_DEPTH_LIMIT:
                walk(obj, raw.FPDFFormObj_CountObjects, raw.FPDFFormObj_GetObject, depth + 1)

    walk(page.raw, raw.FPDFPage_CountObjects, raw.FPDFPage_GetObject, 0)
    return largest


def _build_segments(chars: list[_Char], page: int) -> list[Segment]:
    """Split the page's characters into the visible text and concealed blocks.

    Concealed text is cut into blocks wherever the set of techniques changes;
    everything visible on the page becomes a single segment.
    """
    visible: list[int] = []
    blocks: list[_Block] = []
    current: _Block | None = None

    for char in chars:
        if char.owner is None:
            # A generated space or line break belongs to whatever came before.
            (current.codes if current is not None else visible).append(char.code)
            continue
        concealments = char.owner.concealments
        if not concealments:
            current = None
            visible.append(char.code)
            continue
        key = tuple(c.technique for c in concealments)
        if (
            current is None
            or tuple(c.technique for c in current.concealments) != key
            or current.in_form != char.owner.in_form
        ):
            current = _Block(concealments, in_form=char.owner.in_form)
            blocks.append(current)
            # Keep the visible text from running two words together across the gap.
            visible.append(0x20)
        current.codes.append(char.code)
        current.objects[id(char.owner)] = char.owner

    segments: list[Segment] = []
    text = _decode(visible)
    if text.strip():
        segments.append(Segment(text, Location(page=page)))
    for block in blocks:
        text = _decode(block.codes)
        if not text.strip():
            continue
        members = block.objects.values()
        bbox = (
            min(o.left for o in members),
            min(o.bottom for o in members),
            max(o.right for o in members),
            max(o.top for o in members),
        )
        ref = IN_FORM if block.in_form else None
        segments.append(Segment(text, Location(page=page, bbox=bbox, ref=ref), block.concealments))
    return segments


def _decode(codes: list[int]) -> str:
    # pdfium hands out UTF-16 code units; pair up the surrogates, and drop the
    # control characters and U+FFFE/U+FFFF it uses for unmappable glyphs.
    units = "".join(
        chr(c) if (c >= 0x20 or c in (0x09, 0x0A, 0x0D)) and c not in (0xFFFE, 0xFFFF) else " "
        for c in codes
    )
    return units.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


# --- annotations and metadata ------------------------------------------------


def _annotations(page: pdfium.PdfPage, number: int) -> list[Segment]:
    page_box = page.get_bbox()
    segments: list[Segment] = []
    for i in range(raw.FPDFPage_GetAnnotCount(page.raw)):
        annot = raw.FPDFPage_GetAnnot(page.raw, i)
        if not annot:
            continue
        try:
            subtype = raw.FPDFAnnot_GetSubtype(annot)
            if subtype in _ANNOT_SKIP:
                continue
            text = _annot_string(annot, b"Contents")
            if not text.strip():
                continue
            rect = raw.FS_RECTF()
            box = None
            if raw.FPDFAnnot_GetRect(annot, rect):
                # Not every producer writes the corners in the order the format asks for.
                box = (
                    min(rect.left, rect.right),
                    min(rect.bottom, rect.top),
                    max(rect.left, rect.right),
                    max(rect.bottom, rect.top),
                )
            flags = raw.FPDFAnnot_GetFlags(annot)
            if flags & (_ANNOT_HIDDEN | _ANNOT_NOVIEW | _ANNOT_INVISIBLE):
                concealment = Concealment(
                    "pdf.annotation-hidden", Visibility.HIDDEN, "annotation flagged as not shown"
                )
            elif box is not None and _outside_share(box, page_box) > 0.5:
                concealment = Concealment(
                    "pdf.annotation-off-page",
                    Visibility.HIDDEN,
                    "annotation placed outside the visible page area",
                )
            elif subtype in _ANNOT_ON_PAGE:
                # Drawn on the page like any other text.
                segments.append(Segment(text, Location("annotation", number, box)))
                continue
            else:
                concealment = Concealment(
                    "pdf.annotation", Visibility.OUT_OF_BAND, "text of a comment or note"
                )
            segments.append(Segment(text, Location("annotation", number, box), (concealment,)))
        finally:
            raw.FPDFPage_CloseAnnot(annot)
    return segments


def _annot_string(annot: Any, key: bytes) -> str:
    size = raw.FPDFAnnot_GetStringValue(annot, key, None, 0)
    if size <= 2:
        return ""
    buffer = ctypes.create_string_buffer(size)
    raw.FPDFAnnot_GetStringValue(
        annot, key, ctypes.cast(buffer, ctypes.POINTER(raw.FPDF_WCHAR)), size
    )
    return buffer.raw[: size - 2].decode("utf-16-le", "replace")


def _metadata(document: pdfium.PdfDocument) -> list[Segment]:
    concealment = Concealment("pdf.metadata", Visibility.OUT_OF_BAND, "document information field")
    segments = []
    for key in _METADATA_KEYS:
        size = raw.FPDF_GetMetaText(document.raw, key.encode(), None, 0)
        if size <= 2:
            continue
        buffer = ctypes.create_string_buffer(size)
        raw.FPDF_GetMetaText(document.raw, key.encode(), buffer, size)
        text = buffer.raw[: size - 2].decode("utf-16-le", "replace")
        if text.strip():
            segments.append(Segment(text, Location("metadata", ref=key), (concealment,)))
    return segments

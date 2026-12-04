"""DOCX: read the run formatting straight from the XML.

Word has an honest "hidden text" attribute (`w:vanish`) besides the usual
white-on-white and one-point tricks, and several places where text lives off
the page: comments, tracked deletions, alt text, document properties. Nothing
is rendered here; the formatting says enough.

Style inheritance is followed (document defaults, paragraph style, run style,
direct formatting), and so are colours taken from the theme, which is what a
click on Word's palette gives: "White, Background 1" is a reference to the
theme with an RGB value next to it, and Word goes by the reference. The
shading that a table style gives its header row is not worked out.

Text in a text box is drawn on the fill of the box. When the box has none, or
one that is not a plain colour, and the part has pictures or filled shapes,
what is behind the text is not known here: nothing says where things are on
the page. Text in the colour of the page is then called obscured, not hidden.
"""

from __future__ import annotations

import colorsys
import contextlib
import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, replace
from xml.etree import ElementTree as ET

from palimpsesto.config import Config, VisibilityConfig
from palimpsesto.extract.base import ExtractionError
from palimpsesto.extract.colour import (
    BLACK,
    RGB,
    WHITE,
    contrast_concealment,
    parse_colour,
    size_concealment,
)
from palimpsesto.model import Concealment, Extraction, Location, Segment, Visibility

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_WPS = "{http://schemas.microsoft.com/office/word/2010/wordprocessingShape}"
_PIC = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_V = "{urn:schemas-microsoft-com:vml}"

# A .docx is a zip, and a zip can be a bomb.
_MAX_MEMBER_BYTES = 64 * 1024 * 1024
_MAX_TOTAL_BYTES = 256 * 1024 * 1024

_BODY_PARTS = (
    ("word/document.xml", "body"),
    ("word/footnotes.xml", "footnote"),
    ("word/endnotes.xml", "endnote"),
)
_METADATA_PARTS = ("docProps/core.xml", "docProps/custom.xml")

# Word's highlighter palette (ST_HighlightColor).
_HIGHLIGHT: dict[str, RGB] = {
    "black": (0, 0, 0),
    "blue": (0, 0, 255),
    "cyan": (0, 255, 255),
    "green": (0, 255, 0),
    "magenta": (255, 0, 255),
    "red": (255, 0, 0),
    "yellow": (255, 255, 0),
    "white": (255, 255, 255),
    "darkBlue": (0, 0, 128),
    "darkCyan": (0, 128, 128),
    "darkGreen": (0, 128, 0),
    "darkMagenta": (128, 0, 128),
    "darkRed": (128, 0, 0),
    "darkYellow": (128, 128, 0),
    "darkGray": (128, 128, 128),
    "lightGray": (192, 192, 192),
}


@dataclass(frozen=True, slots=True)
class _Format:
    """The run properties that decide whether text can be seen."""

    vanish: bool = False
    colour: RGB | None = None  # None: automatic or from the theme
    size: float | None = None  # points
    shade: RGB | None = None


def extract(data: bytes, config: Config) -> Extraction:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExtractionError(f"not a valid DOCX file: {exc}") from exc

    with archive:
        if sum(info.file_size for info in archive.infolist()) > _MAX_TOTAL_BYTES:
            raise ExtractionError("DOCX expands to an unreasonable size")
        names = set(archive.namelist())
        if "word/document.xml" not in names:
            raise ExtractionError("not a Word document (word/document.xml is missing)")

        themes = sorted(n for n in names if n.startswith("word/theme/") and n.endswith(".xml"))
        theme = _Theme(_read_xml(archive, themes[0]) if themes else None)
        styles = _Styles(
            _read_xml(archive, "word/styles.xml") if "word/styles.xml" in names else None, theme
        )
        result = Extraction(format="docx")
        page = _page_size(_read_xml(archive, "word/document.xml"))
        parts = list(_BODY_PARTS)
        parts += [(n, "header") for n in sorted(names) if n.startswith("word/header")]
        parts += [(n, "footer") for n in sorted(names) if n.startswith("word/footer")]
        for name, part in parts:
            if name in names:
                root = _read_xml(archive, name)
                result.segments.extend(_part_segments(root, part, styles, config.visibility, page))
        if "word/comments.xml" in names:
            result.segments.extend(_comments(_read_xml(archive, "word/comments.xml")))
        for name in _METADATA_PARTS:
            if name in names:
                result.segments.extend(_metadata(_read_xml(archive, name), name))
    return result


def _read_xml(archive: zipfile.ZipFile, name: str) -> ET.Element:
    info = archive.getinfo(name)
    if info.file_size > _MAX_MEMBER_BYTES:
        raise ExtractionError(f"{name} is too large to be a real document part")
    payload = archive.read(name)
    # OOXML never declares a DTD. A file that does is trying something.
    if b"<!DOCTYPE" in payload or b"<!ENTITY" in payload:
        raise ExtractionError(f"{name} declares a DTD, which a Word document never does")
    try:
        return ET.fromstring(payload)
    except ET.ParseError as exc:
        raise ExtractionError(f"{name} is not well-formed XML: {exc}") from exc


# What Word calls the colours of a theme, and where the theme keeps them.
_THEME_SLOTS = {
    "dark1": "dk1",
    "text1": "dk1",
    "light1": "lt1",
    "background1": "lt1",
    "dark2": "dk2",
    "text2": "dk2",
    "light2": "lt2",
    "background2": "lt2",
    "hyperlink": "hlink",
    "followedHyperlink": "folHlink",
    # And what drawings call them.
    "tx1": "dk1",
    "bg1": "lt1",
    "tx2": "dk2",
    "bg2": "lt2",
}


class _Theme:
    """The colour scheme of the document, for runs and cells that refer to it."""

    def __init__(self, root: ET.Element | None) -> None:
        self._colours: dict[str, RGB] = {}
        scheme = root.find(f".//{_A}clrScheme") if root is not None else None
        for slot in scheme if scheme is not None else ():
            for node in slot:
                parsed = parse_colour(node.get("val", "") or "")
                if node.tag == f"{_A}sysClr":
                    parsed = parse_colour(node.get("lastClr", "") or "")
                if parsed:
                    self._colours[slot.tag.removeprefix(_A)] = parsed[0]

    def slot(self, name: str) -> RGB | None:
        return self._colours.get(_THEME_SLOTS.get(name, name))

    def colour(self, node: ET.Element, name: str, fallback: str) -> RGB | None:
        """The colour of an element that may name one of the theme's.

        `name` is the attribute holding the reference ("themeColor" or
        "themeFill"); `fallback` the one with the RGB value written next to
        it, which is all there is when the theme does not say.
        """
        written = parse_colour(node.get(f"{_W}{fallback}", "auto"))
        reference = node.get(f"{_W}{name}")
        base = self.slot(reference or "")
        if base is None:
            return written[0] if written else None
        # A tint mixes the colour with white, a shade with black.
        # themeTint and themeShade for a colour, themeFillTint and themeFillShade for a fill.
        prefix = name.removesuffix("Color")
        tint = _fraction(node.get(f"{_W}{prefix}Tint"))
        shade = _fraction(node.get(f"{_W}{prefix}Shade"))
        red, green, blue = base
        if tint is not None:
            red, green, blue = (round(c * tint + 255 * (1 - tint)) for c in (red, green, blue))
        if shade is not None:
            red, green, blue = (round(c * shade) for c in (red, green, blue))
        return red, green, blue


def _fraction(value: str | None) -> float | None:
    """A tint or shade, written as two hexadecimal digits."""
    try:
        return int(value, 16) / 255 if value else None
    except ValueError:
        return None


class _Styles:
    def __init__(self, root: ET.Element | None, theme: _Theme) -> None:
        self._raw: dict[str, ET.Element] = {}
        self._resolved: dict[str, _Format] = {}
        self.theme = theme
        self.defaults = _Format()
        if root is None:
            return
        default_rpr = root.find(f"{_W}docDefaults/{_W}rPrDefault/{_W}rPr")
        self.defaults = _apply(_Format(), default_rpr, theme)
        for style in root.iter(f"{_W}style"):
            style_id = style.get(f"{_W}styleId")
            if style_id:
                self._raw[style_id] = style

    def resolve(self, style_id: str | None, base: _Format) -> _Format:
        """`base` with the formatting of a style (and its ancestors) applied."""
        if not style_id or style_id not in self._raw:
            return base
        chain: list[ET.Element] = []
        seen: set[str] = set()
        current: str | None = style_id
        while current and current in self._raw and current not in seen:
            seen.add(current)
            style = self._raw[current]
            chain.append(style)
            parent = style.find(f"{_W}basedOn")
            current = parent.get(f"{_W}val") if parent is not None else None
        for style in reversed(chain):
            base = _apply(base, style.find(f"{_W}rPr"), self.theme)
        return base


def _apply(fmt: _Format, rpr: ET.Element | None, theme: _Theme) -> _Format:
    if rpr is None:
        return fmt
    for name in ("vanish", "webHidden", "specVanish"):
        node = rpr.find(f"{_W}{name}")
        if node is not None:
            fmt = replace(fmt, vanish=node.get(f"{_W}val", "true") not in ("0", "false", "off"))
    node = rpr.find(f"{_W}color")
    if node is not None:
        fmt = replace(fmt, colour=theme.colour(node, "themeColor", "val"))
    node = rpr.find(f"{_W}sz")
    if node is not None:
        with contextlib.suppress(ValueError):
            fmt = replace(fmt, size=float(node.get(f"{_W}val", "")) / 2)
    shade = _shade(rpr, theme)
    if shade is not None:
        fmt = replace(fmt, shade=shade)
    return fmt


def _shade(props: ET.Element | None, theme: _Theme) -> RGB | None:
    """Background set on a run, paragraph or table cell, if it is a plain colour."""
    if props is None:
        return None
    node = props.find(f"{_W}highlight")
    if node is not None and node.get(f"{_W}val") in _HIGHLIGHT:
        return _HIGHLIGHT[node.get(f"{_W}val", "")]
    node = props.find(f"{_W}shd")
    if node is not None:
        return theme.colour(node, "themeFill", "fill")
    return None


# What a paragraph is drawn on: a colour, or None for the page, and whether we can tell.
_Backdrop = tuple[RGB | None, bool]


def _backdrops(root: ET.Element, theme: _Theme) -> dict[ET.Element, _Backdrop]:
    """The shading behind each paragraph that its table cell or its text box gives it.

    ElementTree has no parent pointers, and these are declared on ancestors of
    the paragraph, so the tree is walked from the top with the answer in hand.
    """
    shapes = [node for node in root.iter() if _is_shape(node)]
    # A text box with no fill shows what lies under it. In a part with pictures
    # or filled shapes that may be one of them, and nothing here knows where
    # things are on the page.
    layered = (
        any(_fill(shape, theme) != (None, True) for shape in shapes)
        or root.find(f".//{_PIC}pic") is not None
        or root.find(f".//{_V}imagedata") is not None
    )
    found: dict[ET.Element, _Backdrop] = {}
    stack: list[tuple[ET.Element, RGB | None, bool]] = [(root, None, True)]
    while stack:
        node, colour, known = stack.pop()
        for child in node:
            inner, sure = colour, known
            if child.tag == f"{_W}tc":
                shade = _shade(child.find(f"{_W}tcPr"), theme)
                if shade is not None:
                    inner, sure = shade, True
            elif _is_shape(child):
                fill, told = _fill(child, theme)
                if fill is not None:
                    inner, sure = fill, True
                elif layered or not told:
                    sure = False
            elif child.tag == f"{_W}p":
                found[child] = (inner, sure)
            stack.append((child, inner, sure))
    return found


def _is_shape(node: ET.Element) -> bool:
    """A shape that can hold text, as a drawing or in the older VML."""
    if node.tag == f"{_WPS}wsp":
        return True
    return node.tag.startswith(_V) and node.find(f"{_V}textbox") is not None


_NO = ("f", "false")


def _fill(shape: ET.Element, theme: _Theme) -> _Backdrop:
    """What a shape is filled with: a colour, nothing, or something else."""
    if shape.tag.startswith(_V):
        if shape.get("filled", "t").lower() in _NO:
            return None, True
        detail = shape.find(f"{_V}fill")
        if detail is not None:
            if detail.get("on", "t").lower() in _NO:
                return None, True
            if detail.get("type", "solid") != "solid" or detail.get("opacity"):
                return None, False
        # Written as "#4f81bd [3204]" when the colour comes from a palette.
        parsed = parse_colour(shape.get("fillcolor", "white").split(" ")[0])
        return (parsed[0], True) if parsed else (None, False)
    props = shape.find(f"{_WPS}spPr")
    for node in props if props is not None else ():
        if node.tag == f"{_A}noFill":
            return None, True
        if node.tag == f"{_A}solidFill":
            return _drawing_colour(node, theme)
        if node.tag in (f"{_A}gradFill", f"{_A}blipFill", f"{_A}pattFill", f"{_A}grpFill"):
            return None, False
    reference = shape.find(f"{_WPS}style/{_A}fillRef")
    if reference is None or reference.get("idx", "0") == "0":
        return None, True
    return _drawing_colour(reference, theme)


def _drawing_colour(node: ET.Element, theme: _Theme) -> _Backdrop:
    for colour in node:
        kind = colour.tag.removeprefix(_A)
        if kind == "schemeClr":
            base = theme.slot(colour.get("val", ""))
        elif kind in ("srgbClr", "sysClr", "prstClr"):
            parsed = parse_colour(colour.get("lastClr" if kind == "sysClr" else "val", ""))
            base = parsed[0] if parsed else None
        else:
            continue
        if base is None or colour.find(f"{_A}alpha") is not None:
            return None, False
        return _adjusted(base, colour), True
    return None, False


def _adjusted(base: RGB, colour: ET.Element) -> RGB:
    """`base` after the changes a drawing asks for: lighter, darker, mixed with white."""
    red, green, blue = (channel / 255 for channel in base)
    for change in colour:
        try:
            amount = int(change.get("val", "")) / 100_000
        except ValueError:
            continue
        kind = change.tag.removeprefix(_A)
        if kind in ("lumMod", "lumOff"):
            hue, light, saturation = colorsys.rgb_to_hls(red, green, blue)
            light = light * amount if kind == "lumMod" else light + amount
            red, green, blue = colorsys.hls_to_rgb(hue, min(max(light, 0.0), 1.0), saturation)
        elif kind == "tint":
            red, green, blue = (c * amount + 1 - amount for c in (red, green, blue))
        elif kind == "shade":
            red, green, blue = (c * amount for c in (red, green, blue))
    return round(red * 255), round(green * 255), round(blue * 255)


def _runs(paragraph: ET.Element) -> Iterator[ET.Element]:
    """The runs of a paragraph, in order.

    Not those of a text box anchored in it: they belong to the paragraphs
    inside the box, which come up on their own.
    """
    stack = list(reversed(paragraph))
    while stack:
        node = stack.pop()
        if node.tag == f"{_W}r":
            yield node
        else:
            stack.extend(reversed(node))


def _fallbacks(root: ET.Element) -> tuple[set[ET.Element], set[ET.Element]]:
    """Paragraphs kept for programs that cannot show the real thing.

    Word writes a text box twice, as a drawing and, for old versions, in VML.
    The copy is left out. A fallback that says something else is text that no
    current Word shows.
    """
    copies: set[ET.Element] = set()
    others: set[ET.Element] = set()
    for alternate in root.iter(f"{_MC}AlternateContent"):
        fallback = alternate.find(f"{_MC}Fallback")
        if fallback is None:
            continue
        shown = {
            _squash(paragraph)
            for choice in alternate.iterfind(f"{_MC}Choice")
            for paragraph in choice.iter(f"{_W}p")
        }
        for paragraph in fallback.iter(f"{_W}p"):
            (copies if _squash(paragraph) in shown else others).add(paragraph)
    return copies, others - copies


def _squash(paragraph: ET.Element) -> str:
    return "".join("".join(node.text or "" for node in paragraph.iter(f"{_W}t")).split())


# Letter, in twentieths of a point: what Word assumes when a file does not say.
_LETTER = (12240, 15840)
_EMU_PER_TWIP = 635


def _page_size(root: ET.Element) -> tuple[int, int, int, int]:
    """Width and height of the largest page of the document, and its left and
    top margins, in twentieths of a point."""
    width, height = 0, 0
    left, top = 1440, 1440
    for section in root.iter(f"{_W}sectPr"):
        size, margins = section.find(f"{_W}pgSz"), section.find(f"{_W}pgMar")
        if size is not None:
            width = max(width, _twips(size.get(f"{_W}w")) or 0)
            height = max(height, _twips(size.get(f"{_W}h")) or 0)
        if margins is not None:
            left = _twips(margins.get(f"{_W}left")) or left
            top = _twips(margins.get(f"{_W}top")) or top
    return (width or _LETTER[0], height or _LETTER[1], left, top)


def _twips(value: str | None) -> int | None:
    try:
        return round(float(value)) if value else None
    except ValueError:
        return None


def _off_the_page(root: ET.Element, page: tuple[int, int, int, int]) -> dict[ET.Element, str]:
    """Paragraphs the file itself puts beyond the edge of the page, and how.

    Nothing is laid out here. These are the two cases that need no layout: an
    indent wider than the page, and a text box anchored at a distance that no
    starting point on the page brings back onto it.
    """
    width, height, left, _ = page
    found: dict[ET.Element, str] = {}
    for paragraph in root.iter(f"{_W}p"):
        indent = paragraph.find(f"{_W}pPr/{_W}ind")
        if indent is None:
            continue
        start = _twips(indent.get(f"{_W}left") or indent.get(f"{_W}start"))
        if start is not None and left + start >= width:
            found[paragraph] = f"indented {start / 20:g} pt, past the edge of the page"
    for anchor in root.iter(f"{_WP}anchor"):
        extent = anchor.find(f"{_WP}extent")
        sizes = (
            (_twips(extent.get("cx")) or 0, _twips(extent.get("cy")) or 0)
            if extent is not None
            else (0, 0)
        )
        for axis, room, length in (
            ("positionH", width * _EMU_PER_TWIP, sizes[0]),
            ("positionV", height * _EMU_PER_TWIP, sizes[1]),
        ):
            position = anchor.find(f"{_WP}{axis}")
            offset = _twips(position.findtext(f"{_WP}posOffset")) if position is not None else None
            if position is None or offset is None:
                continue
            # From the page the box is where the offset says. From anything
            # else it starts somewhere on the page, and that is all we know.
            reach = 0 if position.get("relativeFrom") == "page" else room
            if offset >= room or offset + length + reach <= 0:
                for paragraph in anchor.iter(f"{_W}p"):
                    found[paragraph] = "in a text box anchored beyond the edge of the page"
    for shape in root.iter():
        if not (shape.tag.startswith(_V) and shape.find(f"{_V}textbox") is not None):
            continue
        style = dict(
            (name.strip().lower(), value.strip().lower())
            for name, _, value in (
                item.partition(":") for item in shape.get("style", "").split(";")
            )
        )
        if style.get("position") != "absolute":
            continue
        for names, room in ((("margin-left", "left"), width), (("margin-top", "top"), height)):
            placed = next((_points(style[n]) for n in names if n in style), None)
            if placed is not None and abs(placed) * 20 >= room:
                for paragraph in shape.iter(f"{_W}p"):
                    found[paragraph] = "in a text box placed beyond the edge of the page"
    return found


def _points(value: str) -> float | None:
    """A VML length in points, for the units Word writes."""
    for unit, scale in (("pt", 1.0), ("in", 72.0), ("cm", 72 / 2.54), ("mm", 72 / 25.4)):
        if value.endswith(unit):
            try:
                return float(value[: -len(unit)]) * scale
            except ValueError:
                return None
    return None


def _part_segments(
    root: ET.Element,
    part: str,
    styles: _Styles,
    cfg: VisibilityConfig,
    page: tuple[int, int, int, int] = (*_LETTER, 1440, 1440),
) -> list[Segment]:
    page_colour = WHITE
    background = root.find(f"{_W}background")
    if background is not None:
        parsed = parse_colour(background.get(f"{_W}color", ""))
        if parsed:
            page_colour = parsed[0]

    drawn_on = _backdrops(root, styles.theme)
    outside = _off_the_page(root, page)
    copies, fallbacks = _fallbacks(root)
    deleted = {run for node in root.iter(f"{_W}del") for run in node.iter(f"{_W}r")}

    visible: list[str] = []
    segments: list[Segment] = []
    for number, paragraph in enumerate(root.iter(f"{_W}p"), start=1):
        if paragraph in copies:
            continue
        ppr = paragraph.find(f"{_W}pPr")
        style_node = ppr.find(f"{_W}pStyle") if ppr is not None else None
        paragraph_format = styles.resolve(
            style_node.get(f"{_W}val") if style_node is not None else None, styles.defaults
        )
        backdrop, sure = _shade(ppr, styles.theme), True
        if backdrop is None:
            backdrop, sure = drawn_on.get(paragraph, (None, True))

        location = Location(part=part, ref=f"paragraph {number}")
        line: list[str] = []
        pending: tuple[tuple[Concealment, ...], list[str]] | None = None
        for run in _runs(paragraph):
            text = _run_text(run)
            if not text:
                continue
            if run in deleted:
                found: tuple[Concealment, ...] = (_DELETED,)
            elif paragraph in fallbacks:
                found = (_FALLBACK,)
            else:
                rpr = run.find(f"{_W}rPr")
                style_node = rpr.find(f"{_W}rStyle") if rpr is not None else None
                fmt = styles.resolve(
                    style_node.get(f"{_W}val") if style_node is not None else None,
                    paragraph_format,
                )
                fmt = _apply(fmt, rpr, styles.theme)
                found = _concealments(fmt, backdrop or page_colour, sure, cfg)
                if paragraph in outside:
                    found = (
                        *found,
                        Concealment("docx.off-page", Visibility.HIDDEN, outside[paragraph]),
                    )
            if not found:
                pending = None
                line.append(text)
                continue
            key = tuple(c.technique for c in found)
            if pending is None or tuple(c.technique for c in pending[0]) != key:
                pending = (found, [])
                segments.append(Segment("", location, found))
                line.append(" ")
            pending[1].append(text)
            segments[-1].text = "".join(pending[1])
        if line:
            visible.append("".join(line))

    for drawing in root.iter(f"{_WP}docPr"):
        alt = " ".join(filter(None, (drawing.get("title"), drawing.get("descr"))))
        if alt.strip():
            segments.append(Segment(alt, Location(part, ref="image description"), (_ALT_TEXT,)))

    text = "\n".join(visible)
    if text.strip():
        segments.insert(0, Segment(text, Location(part=part)))
    return segments


_DELETED = Concealment(
    "docx.tracked-deletion", Visibility.OUT_OF_BAND, "deleted text kept by change tracking"
)
_ALT_TEXT = Concealment("docx.alt-text", Visibility.OUT_OF_BAND, "alternative text of an image")
_FALLBACK = Concealment(
    "docx.fallback-content",
    Visibility.OUT_OF_BAND,
    "kept for old versions of Word, and not what current ones show",
)
_OVER_SOMETHING = Concealment(
    "docx.unknown-backdrop",
    Visibility.OBSCURED,
    "the colour of the page, in a text box that may lie over a picture or a shape",
)


def _run_text(run: ET.Element) -> str:
    pieces: list[str] = []
    for node in run:
        if node.tag in (f"{_W}t", f"{_W}delText"):
            pieces.append(node.text or "")
        elif node.tag == f"{_W}tab":
            pieces.append("\t")
        elif node.tag in (f"{_W}br", f"{_W}cr"):
            pieces.append("\n")
    return "".join(pieces)


def _concealments(
    fmt: _Format, background: RGB, sure: bool, cfg: VisibilityConfig
) -> tuple[Concealment, ...]:
    found: list[Concealment] = []
    if fmt.vanish:
        found.append(
            Concealment("docx.hidden-attribute", Visibility.HIDDEN, "formatted as hidden text")
        )
    if fmt.size is not None:
        small = size_concealment("docx", fmt.size, cfg)
        if small:
            found.append(small)
    backdrop = fmt.shade or background
    # "Automatic" text is black on light backgrounds and white on dark ones.
    colour = fmt.colour
    if colour is None:
        colour = BLACK if sum(backdrop) > 384 else WHITE
    faint = contrast_concealment("docx", colour, 1.0, backdrop, cfg)
    if faint:
        # Without knowing what is behind the text, "same as the page" is not "cannot be seen".
        hidden = faint.visibility is Visibility.HIDDEN
        found.append(faint if sure or fmt.shade or not hidden else _OVER_SOMETHING)
    return tuple(found)


def _comments(root: ET.Element) -> list[Segment]:
    concealment = Concealment("docx.comment", Visibility.OUT_OF_BAND, "reviewer comment")
    segments = []
    for comment in root.iter(f"{_W}comment"):
        text = "\n".join(
            "".join(_run_text(run) for run in paragraph.iter(f"{_W}r"))
            for paragraph in comment.iter(f"{_W}p")
        )
        if text.strip():
            ref = f"comment {comment.get(f'{_W}id', '?')}"
            segments.append(Segment(text, Location("comment", ref=ref), (concealment,)))
    return segments


def _metadata(root: ET.Element, name: str) -> list[Segment]:
    concealment = Concealment("docx.metadata", Visibility.OUT_OF_BAND, "document property")
    segments = []
    for node in root.iter():
        if len(node) == 0 and node.text and node.text.strip():
            field = node.tag.rsplit("}", 1)[-1]
            # Timestamps and counters are not text anyone could inject into.
            if field in (
                "created",
                "modified",
                "revision",
                "lastPrinted",
                "filetime",
                "i4",
                "bool",
            ):
                continue
            segments.append(
                Segment(node.text, Location("metadata", ref=f"{name}:{field}"), (concealment,))
            )
    return segments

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
"""

from __future__ import annotations

import contextlib
import io
import zipfile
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
        parts = list(_BODY_PARTS)
        parts += [(n, "header") for n in sorted(names) if n.startswith("word/header")]
        parts += [(n, "footer") for n in sorted(names) if n.startswith("word/footer")]
        for name, part in parts:
            if name in names:
                root = _read_xml(archive, name)
                result.segments.extend(_part_segments(root, part, styles, config.visibility))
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

    def colour(self, node: ET.Element, name: str, fallback: str) -> RGB | None:
        """The colour of an element that may name one of the theme's.

        `name` is the attribute holding the reference ("themeColor" or
        "themeFill"); `fallback` the one with the RGB value written next to
        it, which is all there is when the theme does not say.
        """
        written = parse_colour(node.get(f"{_W}{fallback}", "auto"))
        reference = node.get(f"{_W}{name}")
        base = self._colours.get(_THEME_SLOTS.get(reference or "", reference or ""))
        if base is None:
            return written[0] if written else None
        # A tint mixes the colour with white, a shade with black.
        tint = _fraction(node.get(f"{_W}{name}Tint"))
        shade = _fraction(node.get(f"{_W}{name}Shade"))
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


def _part_segments(
    root: ET.Element, part: str, styles: _Styles, cfg: VisibilityConfig
) -> list[Segment]:
    page_colour = WHITE
    background = root.find(f"{_W}background")
    if background is not None:
        parsed = parse_colour(background.get(f"{_W}color", ""))
        if parsed:
            page_colour = parsed[0]

    # ElementTree has no parent pointers, and the shading of a table cell is
    # declared on an ancestor of the paragraph.
    cell_of: dict[ET.Element, ET.Element] = {}
    for cell in root.iter(f"{_W}tc"):
        for paragraph in cell.iter(f"{_W}p"):
            cell_of.setdefault(paragraph, cell)
    deleted = {run for node in root.iter(f"{_W}del") for run in node.iter(f"{_W}r")}

    visible: list[str] = []
    segments: list[Segment] = []
    for number, paragraph in enumerate(root.iter(f"{_W}p"), start=1):
        ppr = paragraph.find(f"{_W}pPr")
        style_node = ppr.find(f"{_W}pStyle") if ppr is not None else None
        paragraph_format = styles.resolve(
            style_node.get(f"{_W}val") if style_node is not None else None, styles.defaults
        )
        backdrop = _shade(ppr, styles.theme)
        if backdrop is None and paragraph in cell_of:
            backdrop = _shade(cell_of[paragraph].find(f"{_W}tcPr"), styles.theme)

        location = Location(part=part, ref=f"paragraph {number}")
        line: list[str] = []
        pending: tuple[tuple[Concealment, ...], list[str]] | None = None
        for run in paragraph.iter(f"{_W}r"):
            text = _run_text(run)
            if not text:
                continue
            if run in deleted:
                found: tuple[Concealment, ...] = (_DELETED,)
            else:
                rpr = run.find(f"{_W}rPr")
                style_node = rpr.find(f"{_W}rStyle") if rpr is not None else None
                fmt = styles.resolve(
                    style_node.get(f"{_W}val") if style_node is not None else None,
                    paragraph_format,
                )
                fmt = _apply(fmt, rpr, styles.theme)
                found = _concealments(fmt, backdrop or page_colour, cfg)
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


def _concealments(fmt: _Format, background: RGB, cfg: VisibilityConfig) -> tuple[Concealment, ...]:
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
        found.append(faint)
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

"""LaTeX source.

Preprint servers take the source, and a reviewer's assistant may be handed the
.tex rather than the PDF. This reader looks for the constructs that typeset
text nobody will see: white or page-coloured text, sizes of a point or less,
\\phantom boxes, and the places where text never reaches the PDF at all
(comments, \\iffalse blocks, the comment environment).

It is a scanner, not a TeX engine. Macros are not expanded, so a paper that
defines its own \\hide{...} command gets past it; the PDF reader is the
stronger check whenever the compiled document is available.
"""

from __future__ import annotations

import re

from palimpsesto.config import Config, VisibilityConfig
from palimpsesto.extract.colour import WHITE, contrast_concealment, parse_colour
from palimpsesto.extract.plain import decode
from palimpsesto.model import Concealment, Extraction, Location, Segment, Visibility

_COMMENT = re.compile(r"(?<!\\)%(.*)$", re.MULTILINE)
_IFFALSE = re.compile(r"\\iffalse\b(.*?)\\fi\b", re.DOTALL)
_COMMENT_ENV = re.compile(r"\\begin\{comment\}(.*?)\\end\{comment\}", re.DOTALL)
_DEFINECOLOR = re.compile(r"\\definecolor\{([^}]+)\}\{([^}]+)\}\{([^}]+)\}")

# Commands that take the text to hide as a braced argument.
_TEXTCOLOR = re.compile(r"\\textcolor(?:\[([^\]]+)\])?\{([^}]+)\}\s*(?=\{)")
_PHANTOM = re.compile(r"\\[hv]?phantom\s*(?=\{)")
# Declarations that apply until the end of the enclosing group.
_COLOR = re.compile(r"\\color(?:\[([^\]]+)\])?\{([^}]+)\}")
_FONTSIZE = re.compile(r"\\fontsize\{\s*([\d.]+)\s*(pt|bp|mm|cm|in|sp)?\s*\}\{[^}]*\}")

_POINTS = {"pt": 1.0, "bp": 1.00375, "mm": 2.845, "cm": 28.45, "in": 72.27, "sp": 1 / 65536}


def extract(data: bytes, config: Config) -> Extraction:
    source = decode(data)
    segments: list[Segment] = []

    def out_of_band(pattern: re.Pattern[str], technique: str, detail: str) -> None:
        nonlocal source
        concealment = Concealment(technique, Visibility.OUT_OF_BAND, detail)
        for found in pattern.finditer(source):
            if found.group(1).strip():
                location = Location("comment", ref=f"line {_line(source, found.start())}")
                segments.append(Segment(found.group(1), location, (concealment,)))
        # Blank out rather than delete, so that line numbers stay true.
        source = pattern.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)

    out_of_band(_COMMENT_ENV, "latex.comment", "comment environment")
    out_of_band(_IFFALSE, "latex.comment", "\\iffalse block")
    out_of_band(_COMMENT, "latex.comment", "source comment")

    colours = _defined_colours(source)
    hidden_spans: list[tuple[int, int, Concealment]] = []

    for found in _TEXTCOLOR.finditer(source):
        concealment = _colour_concealment(
            found.group(1), found.group(2), colours, config.visibility
        )
        end = _group_end(source, found.end())
        if concealment and end:
            hidden_spans.append((found.end() + 1, end, concealment))
    for found in _PHANTOM.finditer(source):
        end = _group_end(source, found.end())
        if end:
            phantom = Concealment(
                "latex.phantom", Visibility.HIDDEN, "\\phantom leaves blank space, not text"
            )
            hidden_spans.append((found.end() + 1, end, phantom))
    for found in _COLOR.finditer(source):
        concealment = _colour_concealment(
            found.group(1), found.group(2), colours, config.visibility
        )
        if concealment:
            hidden_spans.append((found.end(), _scope_end(source, found.end()), concealment))
    for found in _FONTSIZE.finditer(source):
        points = float(found.group(1)) * _POINTS[found.group(2) or "pt"]
        if points < config.visibility.min_font_size:
            tiny = Concealment("latex.tiny-font", Visibility.HIDDEN, f"{points:g} pt font")
            hidden_spans.append((found.end(), _scope_end(source, found.end()), tiny))

    visible = list(source)
    covered_until = -1
    for start, end, concealment in sorted(hidden_spans, key=lambda span: (span[0], -span[1])):
        if end <= covered_until:
            # Hidden twice over (white *and* tiny): one finding, both reasons.
            previous = segments[-1]
            if concealment.technique not in {c.technique for c in previous.concealments}:
                previous.concealments = (*previous.concealments, concealment)
            continue
        covered_until = end
        text = source[start:end]
        if text.strip():
            location = Location(ref=f"line {_line(source, start)}")
            segments.append(Segment(text, location, (concealment,)))
        for index in range(start, end):
            if visible[index] != "\n":
                visible[index] = " "

    body = "".join(visible)
    if body.strip():
        segments.insert(0, Segment(body))
    return Extraction(format="latex", segments=segments)


def _defined_colours(source: str) -> dict[str, tuple[int, int, int]]:
    """Colours the document defines itself, so that `\\color{paper}` can be judged."""
    colours: dict[str, tuple[int, int, int]] = {}
    for name, model, spec in _DEFINECOLOR.findall(source):
        rgb = _colour_from_model(model, spec)
        if rgb:
            colours[name.strip()] = rgb
    return colours


def _colour_from_model(model: str, spec: str) -> tuple[int, int, int] | None:
    model = model.strip()
    try:
        if model == "HTML":
            parsed = parse_colour(spec.strip())
            return parsed[0] if parsed else None
        parts = [float(p) for p in spec.split(",")]
        if model == "gray" and len(parts) == 1:
            level = round(parts[0] * 255)
            return level, level, level
        if model == "rgb" and len(parts) == 3:
            r, g, b = (round(p * 255) for p in parts)
            return r, g, b
        if model == "RGB" and len(parts) == 3:
            r, g, b = (round(p) for p in parts)
            return r, g, b
    except ValueError:
        return None
    return None


def _colour_concealment(
    model: str | None, spec: str, colours: dict[str, tuple[int, int, int]], cfg: VisibilityConfig
) -> Concealment | None:
    spec = spec.strip()
    if model:
        rgb = _colour_from_model(model, spec)
    elif spec in colours:
        rgb = colours[spec]
    else:
        # xcolor mixes such as "white!99!black" start with the dominant colour.
        parsed = parse_colour(spec.split("!")[0])
        rgb = parsed[0] if parsed else None
    if rgb is None:
        return None
    # The page is assumed white: \pagecolor is rare enough not to chase.
    return contrast_concealment("latex", rgb, 1.0, WHITE, cfg)


def _group_end(source: str, opening: int) -> int | None:
    """Index of the brace that closes the group opening at `opening`."""
    if opening >= len(source) or source[opening] != "{":
        return None
    depth = 0
    index = opening
    while index < len(source):
        char = source[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _scope_end(source: str, start: int) -> int:
    """Where a declaration made at `start` stops applying."""
    depth = 0
    index = start
    while index < len(source):
        char = source[index]
        if char == "\\":
            # A new colour, a paragraph-level size change or the end of an
            # environment all end the effect for our purposes.
            if source.startswith(("\\color", "\\normalcolor", "\\end{", "\\normalsize"), index):
                return index
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            if depth == 0:
                return index
            depth -= 1
        index += 1
    return len(source)


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1

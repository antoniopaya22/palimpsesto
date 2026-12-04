"""HTML: static reading of the markup and its inline and embedded CSS.

No browser is involved. That keeps this dependency-free and fast, and it means
the verdict is only as good as the CSS that can be understood without laying
the page out: inline `style` attributes and rules in `<style>` blocks whose
selector is a tag, a class, an id, or a tag with a class. External stylesheets,
scripts that change the page, and elements stacked on top of one another are
all invisible to it. What it does catch is the plain set of tricks: display,
visibility, opacity, zero or tiny fonts, text the colour of its background,
content pushed off-screen or clipped away.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from html.parser import HTMLParser

from palimpsesto.config import Config, VisibilityConfig
from palimpsesto.extract.colour import (
    BLACK,
    RGB,
    WHITE,
    contrast_concealment,
    parse_colour,
    size_concealment,
)
from palimpsesto.extract.plain import decode
from palimpsesto.model import Concealment, Extraction, Location, Segment, Visibility

_VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
# Their content is not text for anybody.
_SKIPPED = {"script", "style"}
# Their content is in the file but not on the page.
_INERT = {"template", "noscript"}
_BLOCK = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "figcaption",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
}
_ATTRIBUTE_TEXT = ("alt", "title", "aria-label", "placeholder")
_OFFSCREEN = -500.0  # px; nothing legitimate is positioned this far out
_PX_PER_POINT = 96 / 72
_DEFAULT_FONT_PX = 16.0

_COMMENT_CSS = re.compile(r"/\*.*?\*/", re.DOTALL)
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_SIMPLE_SELECTOR = re.compile(r"^([a-z][a-z0-9]*)?(?:\.([\w-]+)|#([\w-]+))?$", re.IGNORECASE)
_LENGTH = re.compile(r"^(-?\d*\.?\d+)(px|pt|em|rem|%)?$")


@dataclass(frozen=True, slots=True)
class _State:
    """Everything an element passes down to its children."""

    concealments: tuple[Concealment, ...] = ()
    colour: RGB = BLACK
    alpha: float = 1.0
    background: RGB = WHITE
    font_px: float = _DEFAULT_FONT_PX
    #: Of the element and everything it is in, multiplied together.
    opacity: float = 1.0


def extract(data: bytes, config: Config) -> Extraction:
    text = decode(data)
    stylesheet = _Stylesheet(text)
    reader = _Reader(stylesheet, config.visibility)
    parser = _Parser(reader)
    parser.feed(text)
    parser.close()
    reader.flush()
    return Extraction(format="html", segments=reader.segments)


class _Stylesheet:
    """Rules from <style> blocks, for the selectors simple enough to trust."""

    def __init__(self, document: str) -> None:
        self._by_tag: dict[str, dict[str, str]] = {}
        self._by_class: dict[str, dict[str, str]] = {}
        self._by_id: dict[str, dict[str, str]] = {}
        self._by_tag_class: dict[tuple[str, str], dict[str, str]] = {}
        for block in re.findall(
            r"<style\b[^>]*>(.*?)</style>", document, re.DOTALL | re.IGNORECASE
        ):
            block = _COMMENT_CSS.sub("", block)
            for selectors, body in _RULE.findall(block):
                declarations = _declarations(body)
                for selector in selectors.split(","):
                    found = _SIMPLE_SELECTOR.match(selector.strip())
                    if not found or not any(found.groups()):
                        continue
                    tag, cls, ident = found.groups()
                    tag = tag.lower() if tag else None
                    if ident:
                        self._by_id.setdefault(ident, {}).update(declarations)
                    elif cls and tag:
                        self._by_tag_class.setdefault((tag, cls), {}).update(declarations)
                    elif cls:
                        self._by_class.setdefault(cls, {}).update(declarations)
                    elif tag:
                        self._by_tag.setdefault(tag, {}).update(declarations)

    def lookup(self, tag: str, attrs: dict[str, str]) -> dict[str, str]:
        """Declarations for an element, least specific first."""
        merged = dict(self._by_tag.get(tag, {}))
        for cls in attrs.get("class", "").split():
            merged.update(self._by_class.get(cls, {}))
            merged.update(self._by_tag_class.get((tag, cls), {}))
        merged.update(self._by_id.get(attrs.get("id", ""), {}))
        merged.update(_declarations(attrs.get("style", "")))
        return merged


def _declarations(body: str) -> dict[str, str]:
    result = {}
    for declaration in body.split(";"):
        name, _, value = declaration.partition(":")
        if value:
            result[name.strip().lower()] = value.replace("!important", "").strip().lower()
    return result


def _pixels(value: str, font_px: float, *, unitless: bool = True) -> float | None:
    """A CSS length in pixels, or None where a browser would not take it for one.

    A number with no unit is a length only when it is zero, or when the page
    has no doctype and the browser reads it the old way (`unitless`).
    """
    found = _LENGTH.match(value.strip())
    if not found:
        return None
    number, unit = float(found.group(1)), found.group(2) or "px"
    if not found.group(2) and number and not unitless:
        return None
    if unit == "px":
        return number
    if unit == "pt":
        return number * _PX_PER_POINT
    if unit in ("em", "rem"):
        return number * (font_px if unit == "em" else _DEFAULT_FONT_PX)
    return number / 100 * font_px


class _Parser(HTMLParser):
    """Passes parser events on to a `_Reader` and does nothing else.

    The reader is a separate object rather than a subclass so that its
    attributes can never collide with the ones `HTMLParser` keeps for itself.
    That is not hypothetical: a security release of Python added a `_pending`
    attribute to the parser, which an earlier version of this module also used.
    """

    def __init__(self, reader: _Reader) -> None:
        super().__init__(convert_charrefs=True)
        self.palimpsesto_reader = reader

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.palimpsesto_reader.handle_starttag(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.palimpsesto_reader.handle_startendtag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        self.palimpsesto_reader.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        self.palimpsesto_reader.handle_data(data)

    def handle_comment(self, data: str) -> None:
        self.palimpsesto_reader.handle_comment(data)

    def handle_decl(self, decl: str) -> None:
        if decl.lower().startswith("doctype"):
            self.palimpsesto_reader.standards = True


class _Reader:
    def __init__(self, stylesheet: _Stylesheet, cfg: VisibilityConfig) -> None:
        self._stylesheet = stylesheet
        self._cfg = cfg
        self._stack: list[tuple[str, _State]] = [("", _State())]
        self._skip_depth = 0
        self._visible: list[str] = []
        self._pending: tuple[tuple[Concealment, ...], list[str]] | None = None
        self.segments: list[Segment] = []
        #: The page has a doctype, and a length without a unit is no length.
        self.standards = False

    # -- parser events --

    def handle_starttag(self, tag: str, raw_attrs: list[tuple[str, str | None]]) -> None:
        attrs = {name: value or "" for name, value in raw_attrs}
        if tag in _SKIPPED:
            self._skip_depth += 1
        state = self._child_state(tag, attrs, self._stack[-1][1], raw_attrs)
        if tag in _BLOCK:
            self._emit("\n", self._stack[-1][1])
        self._attribute_text(tag, attrs)
        if tag not in _VOID:
            self._stack.append((tag, state))

    def handle_startendtag(self, tag: str, raw_attrs: list[tuple[str, str | None]]) -> None:
        attrs = {name: value or "" for name, value in raw_attrs}
        self._attribute_text(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED and self._skip_depth:
            self._skip_depth -= 1
        # Tolerate unbalanced markup: close up to the nearest matching open tag.
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index][0] == tag:
                del self._stack[index:]
                break
        if tag in _BLOCK:
            self._emit("\n", self._stack[-1][1])

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._emit(data, self._stack[-1][1])

    def handle_comment(self, data: str) -> None:
        if data.strip():
            self.segments.append(Segment(data, Location("comment"), (_COMMENT,)))

    # -- helpers --

    def _child_state(
        self,
        tag: str,
        attrs: dict[str, str],
        parent: _State,
        raw_attrs: list[tuple[str, str | None]],
    ) -> _State:
        css = self._stylesheet.lookup(tag, attrs)
        state = parent
        quirks = not self.standards
        found: list[Concealment] = []

        if tag in _INERT:
            found.append(
                Concealment("html.inert-element", Visibility.OUT_OF_BAND, f"inside <{tag}>")
            )
        if any(name == "hidden" for name, _ in raw_attrs):
            found.append(
                Concealment("html.hidden-attribute", Visibility.HIDDEN, "hidden attribute")
            )
        if css.get("display") == "none":
            found.append(Concealment("html.display-none", Visibility.HIDDEN, "display: none"))
        if css.get("visibility") in ("hidden", "collapse"):
            found.append(
                Concealment("html.visibility-hidden", Visibility.HIDDEN, "visibility: hidden")
            )
        elif css.get("visibility") == "visible":
            # The one property a child can use to undo its parent's hiding.
            state = replace(
                state,
                concealments=tuple(
                    c for c in state.concealments if c.technique != "html.visibility-hidden"
                ),
            )
        opacity = _number(css.get("opacity"))
        if opacity is not None:
            state = replace(state, opacity=state.opacity * min(max(opacity, 0.0), 1.0))

        if "font-size" in css:
            size = _pixels(css["font-size"], parent.font_px, unitless=quirks)
            if size is not None:
                state = replace(state, font_px=size)
        if (
            css.get("position") in ("absolute", "fixed")
            and any(
                (_pixels(css.get(side, ""), state.font_px, unitless=quirks) or 0) <= _OFFSCREEN
                for side in ("left", "top")
            )
        ) or (_pixels(css.get("text-indent", ""), state.font_px, unitless=quirks) or 0) <= (
            _OFFSCREEN
        ):
            found.append(Concealment("html.off-screen", Visibility.HIDDEN, "positioned off-screen"))
        if _clipped(css, state.font_px, quirks):
            found.append(Concealment("html.clipped", Visibility.HIDDEN, "clipped to nothing"))

        for name in ("background-color", "background"):
            parsed = parse_colour(css.get(name, "").split()[0]) if css.get(name) else None
            if parsed and parsed[1] > 0.5:
                state = replace(state, background=parsed[0])
        if "color" in css:
            parsed = parse_colour(css["color"])
            if parsed:
                state = replace(state, colour=parsed[0], alpha=parsed[1])

        # Colour and size are judged where they are set and on every element
        # below, so they are recomputed rather than inherited as concealments.
        inherited = tuple(c for c in state.concealments if c.technique not in _RECOMPUTED)
        own: list[Concealment] = list(found)
        small = size_concealment("html", state.font_px / _PX_PER_POINT, self._cfg)
        if small:
            own.append(small)
        faint = contrast_concealment(
            "html", state.colour, state.alpha * state.opacity, state.background, self._cfg
        )
        if faint and state.opacity < 1.0 and faint.visibility is Visibility.HIDDEN:
            # Nothing is rendered here: what a browser paints is worked out
            # from the colours, as far from the page as the opacity lets it be.
            own.append(
                Concealment("html.transparent", Visibility.HIDDEN, f"opacity: {state.opacity:g}")
            )
        elif faint:
            own.append(faint)
        seen = {c.technique for c in inherited}
        merged = inherited + tuple(c for c in own if c.technique not in seen)
        return replace(state, concealments=merged)

    def _attribute_text(self, tag: str, attrs: dict[str, str]) -> None:
        for name in _ATTRIBUTE_TEXT:
            if attrs.get(name, "").strip():
                self.segments.append(
                    Segment(
                        attrs[name], Location("attribute", ref=f"<{tag} {name}>"), (_ATTRIBUTE,)
                    )
                )
        if (
            tag == "meta"
            and attrs.get("content", "").strip()
            and (attrs.get("name") or attrs.get("property"))
        ):
            ref = f"<meta {attrs.get('name') or attrs.get('property')}>"
            self.segments.append(Segment(attrs["content"], Location("metadata", ref=ref), (_META,)))
        if tag == "input" and attrs.get("type", "").lower() == "hidden" and attrs.get("value"):
            self.segments.append(
                Segment(
                    attrs["value"], Location("attribute", ref="<input type=hidden>"), (_ATTRIBUTE,)
                )
            )

    def _emit(self, text: str, state: _State) -> None:
        if not state.concealments:
            # Whitespace between two concealed elements does not end the block.
            if text.strip():
                self._close_block()
            self._visible.append(text)
            return
        if not text.strip() and self._pending is None:
            return
        key = tuple(c.technique for c in state.concealments)
        if self._pending is None or tuple(c.technique for c in self._pending[0]) != key:
            self._close_block()
            self._pending = (state.concealments, [])
            self._visible.append(" ")
        self._pending[1].append(text)

    def _close_block(self) -> None:
        if self._pending is not None:
            text = "".join(self._pending[1])
            if text.strip():
                self.segments.append(Segment(text, Location(), self._pending[0]))
        self._pending = None

    def flush(self) -> None:
        self._close_block()
        text = "".join(self._visible)
        if text.strip():
            self.segments.insert(0, Segment(text, Location()))


_RECOMPUTED = {
    "html.tiny-font",
    "html.small-font",
    "html.background-colour",
    "html.low-contrast",
    "html.transparent",
}
_COMMENT = Concealment("html.comment", Visibility.OUT_OF_BAND, "HTML comment")
_ATTRIBUTE = Concealment("html.attribute", Visibility.OUT_OF_BAND, "text held in an attribute")
_META = Concealment("html.metadata", Visibility.OUT_OF_BAND, "meta tag")


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value[:-1]) / 100 if value.endswith("%") else float(value)
    except ValueError:
        return None


def _clipped(css: dict[str, str], font_px: float, unitless: bool = True) -> bool:
    clip = css.get("clip", "").replace(" ", "")
    if clip.startswith("rect(") and set(re.findall(r"-?\d*\.?\d+", clip)) <= {"0", "1"}:
        return True
    path = css.get("clip-path", "").replace(" ", "")
    if path in (
        "inset(100%)",
        "inset(50%)",
        "circle(0)",
        "circle(0px)",
        "polygon(0px0px,0px0px,0px0px)",
    ):
        return True
    if css.get("overflow", css.get("overflow-x", "")) == "hidden":
        for side in ("width", "height", "max-height", "max-width"):
            size = _pixels(css.get(side, ""), font_px, unitless=unitless)
            if size is not None and size <= 1:
                return True
    return False

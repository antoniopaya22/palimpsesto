"""Colour handling shared by the formats that describe colour in words."""

from __future__ import annotations

import re

from palimpsesto.config import VisibilityConfig
from palimpsesto.model import Concealment, Visibility

RGB = tuple[int, int, int]

WHITE: RGB = (255, 255, 255)
BLACK: RGB = (0, 0, 0)

# The CSS names people actually use to hide text, plus the basic sixteen.
_NAMED: dict[str, RGB] = {
    "white": WHITE,
    "black": BLACK,
    "red": (255, 0, 0),
    "green": (0, 128, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "silver": (192, 192, 192),
    "maroon": (128, 0, 0),
    "olive": (128, 128, 0),
    "lime": (0, 255, 0),
    "aqua": (0, 255, 255),
    "cyan": (0, 255, 255),
    "teal": (0, 128, 128),
    "navy": (0, 0, 128),
    "fuchsia": (255, 0, 255),
    "magenta": (255, 0, 255),
    "purple": (128, 0, 128),
    "orange": (255, 165, 0),
    "snow": (255, 250, 250),
    "ivory": (255, 255, 240),
    "whitesmoke": (245, 245, 245),
    "ghostwhite": (248, 248, 255),
    "floralwhite": (255, 250, 240),
    "azure": (240, 255, 255),
}

_HEX = re.compile(r"#?([0-9a-f]{3}|[0-9a-f]{6})(?:[0-9a-f]{2})?$")
_FUNCTION = re.compile(r"rgba?\(([^)]*)\)")


def parse_colour(value: str) -> tuple[RGB, float] | None:
    """Parse a CSS or OOXML colour into (rgb, alpha). None when not understood."""
    value = value.strip().lower()
    if value == "transparent":
        return WHITE, 0.0
    if value in _NAMED:
        return _NAMED[value], 1.0
    found = _HEX.match(value)
    if found:
        digits = found.group(1)
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits)
        return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)), 1.0
    found = _FUNCTION.match(value)
    if found:
        parts = [p for p in re.split(r"[,\s/]+", found.group(1).strip()) if p]
        try:
            channels = [
                round(float(p[:-1]) * 2.55) if p.endswith("%") else round(float(p))
                for p in parts[:3]
            ]
            alpha = 1.0
            if len(parts) > 3:
                alpha = float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3])
        except ValueError:
            return None
        if len(channels) == 3:
            r, g, b = (min(max(c, 0), 255) for c in channels)
            return (r, g, b), min(max(alpha, 0.0), 1.0)
    return None


def contrast_concealment(
    prefix: str, text: RGB, alpha: float, background: RGB, cfg: VisibilityConfig
) -> Concealment | None:
    """Concealment for text of colour `text` drawn over `background`, if any."""
    distance = max(abs(t - b) for t, b in zip(text, background, strict=True)) * alpha
    if distance < cfg.min_contrast:
        what = (
            "fully transparent"
            if alpha == 0
            else "same colour as the background (#{:02x}{:02x}{:02x})".format(*text)
        )
        return Concealment(f"{prefix}.background-colour", Visibility.HIDDEN, what)
    if distance < cfg.legible_contrast:
        return Concealment(
            f"{prefix}.low-contrast",
            Visibility.OBSCURED,
            "barely distinguishable from the background",
        )
    return None


def size_concealment(prefix: str, points: float, cfg: VisibilityConfig) -> Concealment | None:
    if points < cfg.min_font_size:
        return Concealment(f"{prefix}.tiny-font", Visibility.HIDDEN, f"{points:g} pt font")
    if points < cfg.small_font_size:
        return Concealment(f"{prefix}.small-font", Visibility.OBSCURED, f"{points:g} pt font")
    return None

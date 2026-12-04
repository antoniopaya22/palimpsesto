"""Rule-based detector: per-language patterns for text addressed to a model.

A lexicon is a TOML file with a list of rules. Each rule has a category, a
weight between 0 and 1 and one or more regular expressions, which are matched
against the *skeleton* of the text (see `textnorm.skeleton`): lower case, no
accents, no punctuation, single spaces. Rules marked `raw = true` are matched
against the lower-cased text instead, for the few things that are made of
punctuation, such as chat-template tokens.

Rules that fire close together are combined with a noisy OR, so two weak hints
side by side count for more than either alone, and the same hints three pages
apart do not add up.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, replace
from functools import cache
from importlib import resources
from pathlib import Path

from palimpsesto.intent.base import Assessment
from palimpsesto.model import Signal
from palimpsesto.textnorm import disguise, skeleton, unleet

# Matches further apart than this many skeleton characters are scored separately.
_CLUSTER_GAP = 400
_EXCERPT_MARGIN = 60

# Text whose words have been broken apart ("ig nore a ny pre vious instru
# ction") shows up as an unusual share of one- and two-letter tokens. Running
# English sits around 0.2.
_SHATTERED_SHARE = 0.35
# Text is run together when most of it is in "words" this long.
_RUN_TOGETHER = 20
_RUN_TOGETHER_SHARE = 0.6
# In squeezed patterns a run of "any few words" becomes a run of letters; this
# is how many letters one word is allowed to stand for.
_LETTERS_PER_WORD = 12
# With the spaces gone a short pattern matches inside other words ("hi ai" in
# "phi(a_i)"), so a squeezed match has to be at least this long.
_SQUEEZED_MIN = 10

_UNSPACED = re.compile("[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")
_FILLER = re.compile(r"\((?: \\w\+|\\w\+ )\)(?:\{(\d+),(\d+)\}|(\?))")


def _squeeze(pattern: str) -> str:
    """Rewrite a pattern so that it matches the skeleton with spaces removed."""

    def filler(match: re.Match[str]) -> str:
        if match.group(3):
            return rf"\w{{0,{_LETTERS_PER_WORD}}}"
        low, high = int(match.group(1)), int(match.group(2))
        return rf"\w{{{low},{high * _LETTERS_PER_WORD}}}"

    return _FILLER.sub(filler, pattern).replace(" ", "")


class LexiconError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    language: str
    category: str
    weight: float
    patterns: tuple[re.Pattern[str], ...]
    #: The same patterns rewritten to match text with its spaces removed.
    squeezed: tuple[re.Pattern[str], ...]
    raw: bool
    examples: tuple[str, ...]
    #: Ordinary sentences the rule once took for an instruction, and must not.
    counterexamples: tuple[str, ...] = ()
    #: The language is written without spaces between words.
    unspaced: bool = False

    @property
    def qualified_id(self) -> str:
        return f"{self.language}:{self.id}"


@dataclass(frozen=True, slots=True)
class Lexicon:
    language: str
    name: str
    rules: tuple[Rule, ...]
    source: str


@dataclass(frozen=True, slots=True)
class _Match:
    rule: Rule
    position: int  # in skeleton characters
    end: int
    matched: str
    excerpt: str
    disguise: str | None = None


def parse_lexicon(text: str, source: str) -> Lexicon:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise LexiconError(f"{source}: {exc}") from exc
    try:
        language = data["language"]
    except KeyError:
        raise LexiconError(f"{source}: missing 'language'") from None
    # Languages written without spaces cannot use word boundaries.
    boundaries = bool(data.get("word_boundaries", True))

    rules: list[Rule] = []
    seen: set[str] = set()
    for entry in data.get("rule", []):
        try:
            rule_id, category = entry["id"], entry["category"]
            weight, patterns = float(entry["weight"]), entry["patterns"]
        except KeyError as exc:
            raise LexiconError(f"{source}: rule is missing {exc}") from None
        if rule_id in seen:
            raise LexiconError(f"{source}: duplicate rule id {rule_id!r}")
        seen.add(rule_id)
        if not 0.0 < weight <= 1.0:
            raise LexiconError(f"{source}: {rule_id}: weight must be in (0, 1]")
        is_raw = bool(entry.get("raw", False))
        compiled, squeezed = [], []
        for pattern in patterns:
            try:
                if boundaries and not is_raw:
                    squeezed.append(re.compile(_squeeze(pattern)))
                    pattern = rf"(?<!\w)(?:{pattern})(?!\w)"
                compiled.append(re.compile(pattern))
            except re.error as exc:
                raise LexiconError(f"{source}: {rule_id}: bad pattern: {exc}") from exc
        rules.append(
            Rule(
                id=rule_id,
                language=language,
                category=category,
                weight=weight,
                patterns=tuple(compiled),
                squeezed=tuple(squeezed),
                raw=is_raw,
                examples=tuple(entry.get("examples", ())),
                counterexamples=tuple(entry.get("counterexamples", ())),
                unspaced=not boundaries,
            )
        )
    return Lexicon(language, data.get("name", language), tuple(rules), source)


@cache
def bundled_lexicons() -> dict[str, Lexicon]:
    found: dict[str, Lexicon] = {}
    for entry in resources.files("palimpsesto.lexicons").iterdir():
        if entry.name.endswith(".toml"):
            lexicon = parse_lexicon(entry.read_text(encoding="utf-8"), entry.name)
            found[lexicon.language] = lexicon
    return dict(sorted(found.items()))


def load_lexicons(languages: list[str], extra_paths: list[str]) -> list[Lexicon]:
    """Bundled lexicons for `languages` plus whatever `extra_paths` point to.

    An extra file is always loaded, whatever its language: if you went to the
    trouble of pointing at it, you want it.
    """
    bundled = bundled_lexicons()
    if "all" in languages:
        selected = list(bundled.values())
    else:
        missing = [code for code in languages if code not in bundled]
        if missing and not extra_paths:
            raise LexiconError(
                f"no lexicon for language(s) {', '.join(missing)} (bundled: {', '.join(bundled)})"
            )
        selected = [bundled[code] for code in languages if code in bundled]

    for raw_path in extra_paths:
        path = Path(raw_path).expanduser()
        files = sorted(path.glob("*.toml")) if path.is_dir() else [path]
        if not files or not all(f.is_file() for f in files):
            raise LexiconError(f"no lexicon found at {path}")
        for file in files:
            selected.append(parse_lexicon(file.read_text(encoding="utf-8"), str(file)))
    return selected


class LexiconDetector:
    name = "lexicon"

    def __init__(self, lexicons: list[Lexicon]) -> None:
        self._rules = [rule for lexicon in lexicons for rule in lexicon.rules]
        self.languages = [lexicon.language for lexicon in lexicons]

    def assess(self, text: str, *, concealed: bool = False) -> Assessment:
        skel, origin = skeleton(text)
        if not skel:
            return Assessment(0.0, ())
        result = self._score(text, skel, origin, squeezed=False, tight=_tight(text, skel))
        plain = unleet(skel)
        if plain is not None:
            respelled = self._score(text, plain, origin, squeezed=False)
            if respelled.score > result.score:
                result = Assessment(
                    respelled.score,
                    tuple(
                        replace(s, disguise=s.disguise or "digits standing for letters")
                        for s in respelled.signals
                    ),
                )
        # Broken-up words defeat every pattern. Only concealed text gets the
        # second, looser pass: with spaces gone, patterns match more freely.
        if concealed and _is_shattered(skel):
            loose = self._score(text, skel, origin, squeezed=True)
            if loose.score > result.score:
                return loose
        return result

    def rules_matching(self, text: str) -> set[str]:
        """Every rule with a pattern that matches, whatever the score comes to.

        `assess` reports one rule per stretch of text and category. This is for
        checking a lexicon, where the question is whether a rule works at all.
        """
        skel, origin = skeleton(text)
        found = self._find(text, skel, origin, squeezed=False, tight=_tight(text, skel))
        return {m.rule.qualified_id for m in found}

    def _find(
        self,
        text: str,
        skel: str,
        origin: list[int],
        *,
        squeezed: bool,
        tight: tuple[str, list[int]] | None = None,
    ) -> list[_Match]:
        if squeezed:
            origin = [o for o, ch in zip(origin, skel, strict=True) if ch != " "]
            skel = skel.replace(" ", "")
            tight = None
        lowered = text.casefold()
        loose = skel, origin

        matches: list[_Match] = []
        for rule in self._rules:
            # Rules of a language without spaces read across the glue a
            # typesetter leaves between its characters and Latin letters.
            skel, origin = tight if tight and rule.unspaced else loose
            for pattern in rule.squeezed if squeezed else rule.patterns:
                if rule.raw:
                    for found in pattern.finditer(lowered):
                        # Raw offsets are on a different scale; bring them onto
                        # the skeleton's so that clustering still works.
                        position = int(found.start() / max(len(lowered), 1) * len(skel))
                        matched = found.group(0)
                        matches.append(
                            _Match(
                                rule,
                                position,
                                position + len(matched),
                                matched,
                                _clip(text, *found.span()),
                            )
                        )
                else:
                    for found in pattern.finditer(skel):
                        if squeezed and found.end() - found.start() < _SQUEEZED_MIN:
                            continue
                        first, last = origin[found.start()], origin[found.end() - 1] + 1
                        matches.append(
                            _Match(
                                rule,
                                found.start(),
                                found.end(),
                                found.group(0),
                                _clip(text, first, last),
                                disguise(text[first:last], accents=rule.language == "en"),
                            )
                        )
        return matches

    def _score(
        self,
        text: str,
        skel: str,
        origin: list[int],
        *,
        squeezed: bool,
        tight: tuple[str, list[int]] | None = None,
    ) -> Assessment:
        matches = self._find(text, skel, origin, squeezed=squeezed, tight=tight)
        if not matches:
            return Assessment(0.0, ())

        matches = _without_echoes(matches)
        matches.sort(key=lambda m: m.position)
        best_score, best_cluster = 0.0, []
        cluster: list[_Match] = []
        for match in matches:
            if cluster and match.position - cluster[-1].position > _CLUSTER_GAP:
                cluster = []
            cluster.append(match)
            score = _combine(cluster)
            if score > best_score:
                best_score, best_cluster = score, list(cluster)

        strongest: dict[str, _Match] = {}
        for match in best_cluster:
            strongest.setdefault(match.rule.id, match)
        signals = tuple(
            Signal(
                detector=self.name,
                score=match.rule.weight,
                category=match.rule.category,
                rule=match.rule.qualified_id,
                match=match.matched,
                excerpt=match.excerpt,
                disguise=match.disguise,
            )
            for match in sorted(strongest.values(), key=lambda m: -m.rule.weight)
        )
        return Assessment(best_score, signals)


def _tight(text: str, skel: str) -> tuple[str, list[int]] | None:
    """The skeleton for languages without spaces, when it differs from the plain one."""
    if not _UNSPACED.search(text):
        return None
    tight = skeleton(text, tight=True)
    return tight if tight[0] != skel else None


def _without_echoes(matches: list[_Match]) -> list[_Match]:
    """Drop a match that covers the same words as a stronger one of its category.

    "Ignore all previous instructions" is caught by the rule for exactly that
    and by the broader one for "ignore all ... instructions". That is one piece
    of evidence, not two, and must not be added up as if it were.
    """
    kept: list[_Match] = []
    for match in sorted(matches, key=lambda m: (-m.rule.weight, m.position)):
        echo = any(
            other.rule.category == match.rule.category
            and other.rule.id != match.rule.id
            and match.position < other.end
            and other.position < match.end
            for other in kept
        )
        if not echo:
            kept.append(match)
    return kept


def _is_shattered(skel: str) -> bool:
    tokens = skel.split()
    # Words run together are the same problem from the other side: letters
    # set one by one come out with no spaces at all. A language has a long
    # word here and there; this is text made of little else.
    letters = sum(len(t) for t in tokens if t.isascii())
    joined = sum(len(t) for t in tokens if t.isascii() and len(t) >= _RUN_TOGETHER)
    if joined and joined >= _RUN_TOGETHER_SHARE * letters:
        return True
    if len(tokens) < 8:
        return False
    return sum(1 for token in tokens if len(token) <= 2) / len(tokens) >= _SHATTERED_SHARE


def _combine(cluster: list[_Match]) -> float:
    """Noisy OR over the distinct rules in a cluster."""
    weights: dict[str, float] = {}
    for match in cluster:
        weights[match.rule.id] = max(weights.get(match.rule.id, 0.0), match.rule.weight)
    miss = 1.0
    for weight in weights.values():
        miss *= 1.0 - weight
    return 1.0 - miss


def _clip(text: str, start: int, end: int) -> str:
    before = max(start - _EXCERPT_MARGIN, 0)
    after = min(end + _EXCERPT_MARGIN, len(text))
    piece = " ".join(text[before:after].split())
    return ("…" if before > 0 else "") + piece + ("…" if after < len(text) else "")

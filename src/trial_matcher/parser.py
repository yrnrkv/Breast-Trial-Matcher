"""Conservative segmentation of the registry's original Markdown string.

Boundaries come from headings, list markers and paragraphs. Punctuation is
only a review signal. Offsets always index the unmodified Python string.
"""

import re
from dataclasses import dataclass, field
from typing import Literal

type Section = Literal["inclusion", "exclusion", "unknown"]
type ChildLogic = Literal["any_of", "all_of"]


@dataclass(frozen=True, slots=True)
class Criterion:
    ordinal: int
    section: Section
    heading: str | None
    start: int
    end: int
    quote: str
    parent_ordinal: int | None
    review_reasons: tuple[str, ...]  # Structural doubts a person should resolve.
    notes: tuple[str, ...] = ()  # Low-priority hints that do not enter the review queue.
    child_logic: ChildLogic | None = None  # How items below this one combine, if stated.


@dataclass(frozen=True, slots=True)
class ParseResult:
    items: tuple[Criterion, ...]
    review_reasons: tuple[str, ...]


# Require whitespace after markers so "1.5 mg" and "-negative" survive.
# The registry escapes some markers in its Markdown, as in "1\\)" and "\\-".
_MARKER = re.compile(
    r"(?:\\?[-*+•‣\u2013\u2014▪◦]|\\?\((?:\d+|[ivx]+|[a-z])\\?\)|(?:\d+|[ivx]+|[a-z])\\?[.)])\s+",
    re.I,
)
_HEADING = re.compile(
    r"^(?:#{1,6}\s*)?(?:\*{1,2}|_{1,2})?"
    r"(?:(?:key|main|general|major|additional)\s+)?"
    r"(?P<kind>inclusion|exclusion)(?:\s+criteri(?:a|on))?"
    r"(?P<scope>\s+(?:(?:for|specific to|applicable to)\s+[^:\n]+|"
    r"[-\u2013\u2014]\s*[^:\n]+(?=:)|\([^:\n]+\)))?"
    r"(?:\*{1,2}|_{1,2})?\s*(?::(?:\*{1,2}|_{1,2})?\s*|$)",
    re.I,
)
_HEADING_LIKE = re.compile(
    r"^(?:\W*(?:inclusion|exclusion)\b|.*\b(?:inclusion|exclusion)\s+criteria\b.*:\s*$)", re.I
)
# Headings the strict pattern misses. Sponsors add words ("Procurement Exclusion
# Criteria"), escape the bold markers, or write a sentence that introduces a section.
_NAMED = re.compile(
    r"(?P<non>\bnon-?\s*)?\b(?P<kind>inclusion|exclusion)\s+criteri(?:a|on)\b", re.I
)
_MIXED = re.compile(r"\binclusion\b.*\bexclusion\b|\bexclusion\b.*\binclusion\b", re.I)
_SHORT_HEADING = re.compile(r"(?:[\w/&-]+\s+){0,5}(?:inclusion|exclusion)\s+criteri(?:a|on)", re.I)
_EXCLUDES = re.compile(
    r"\b(?:will|must|should|shall|are|is|be)\s+(?:be\s+)?(?:excluded|ineligible)\b"
    r"|\bnot\s+(?:be\s+)?eligible\b|\bineligibility\s+criteria\b"
    r"|\bwill\s+exclude\b|\bmust\s+not\s+(?:meet|have)\b",
    re.I,
)
_NEGATED = re.compile(r"\b(?:not|never|without|fail(?:s|ed|ing)?)\b", re.I)
_LIST_INTRO = re.compile(r"(?:\bfollowing\b|\bbelow\b|:)\s*[:.]?$", re.I)
_ANY_OF = re.compile(
    r"\b(?:one or more|at least one|any(?:\s+one)?\s+of|one of|either(?:\s+of)?|"
    r"any\s+(?:following|criteria))\b",
    re.I,
)
_ALL_OF = re.compile(
    r"\b(?:all|each|both)\s+(?:of\s+)?(?:the\s+)?(?:following|below|criteria)\b", re.I
)
_COMPOUND = re.compile(
    r"[,;](?=\s*\S)|/|\.\s+\S|\b(?:and|or|unless|except|if|either|any of|all of|one of|"
    r"including|provided that|whichever|however|but|following|note|cohort)\b|:\s*$",
    re.I,
)


@dataclass(slots=True)
class _Span:
    start: int
    end: int
    indent: int
    listed: bool


@dataclass(slots=True)
class _Group:
    kind: Section = "unknown"
    heading: str | None = None
    qualified: bool = False
    spans: list[_Span] = field(default_factory=list)


def _loose_heading(line: str, listed: bool) -> Section | None:
    """Classify an unusual heading, or return None when the line is not a heading.

    "unknown" means a section probably starts here but its polarity is unclear.
    """
    text = line.replace("\\", "").strip("*_# ")
    ends_open = text.rstrip("*_ ").endswith(":")
    kinds = {
        "exclusion" if m["non"] or m["kind"].lower() == "exclusion" else "inclusion"
        for m in _NAMED.finditer(text)
    }
    short = not listed and _SHORT_HEADING.fullmatch(text) and not _NEGATED.search(text)
    if kinds and (ends_open or short):
        if len(kinds) > 1 or _MIXED.search(text):
            return "unknown"
        kind = kinds.pop()
        # "Must not meet these inclusion criteria:" has no safe reading.
        if kind == "inclusion" and (_NEGATED.search(text) or _EXCLUDES.search(text)):
            return "unknown"
        return kind
    if ends_open and not listed and _EXCLUDES.search(text):
        return "exclusion"
    return "unknown" if _HEADING_LIKE.match(line) and not listed else None


def _child_logic(quote: str) -> ChildLogic | None:
    if not _LIST_INTRO.search(quote):
        return None
    last = re.split(r"[.;]\s+", quote)[-1]
    if _ANY_OF.search(last):
        return "any_of"
    return "all_of" if _ALL_OF.search(last) else None


def _groups(source: str) -> list[_Group]:
    groups = [_Group()]  # Keep introductory text even if there is no heading.
    offset = 0
    blank = False
    for raw in source.splitlines(keepends=True):
        line = raw.strip()
        leading = len(raw) - len(raw.lstrip())
        indent = len(raw[:leading].expandtabs(4))
        start = offset + leading
        end = offset + len(raw.rstrip())
        offset += len(raw)
        if not line:
            blank = True
            continue

        marker = _MARKER.match(line)
        if marker:
            start += marker.end()
        if heading := _HEADING.match(source[start:end]):
            kind: Section = "inclusion" if heading["kind"].lower() == "inclusion" else "exclusion"
            groups.append(_Group(kind, heading[0].rstrip(), bool(heading["scope"])))
            start += heading.end()
            if start == end:
                continue
            # A first requirement may follow the heading on the same line.
            marker = _MARKER.match(source[start:end])
            if marker:
                start += marker.end()
        elif loose := _loose_heading(source[start:end], marker is not None):
            # Never inherit a previous section across a change of polarity. A mixed or
            # unclear heading stays as text in an unknown section.
            if loose != "unknown":
                groups.append(_Group(loose, source[start:end], True))
                blank = False
                continue
            groups.append(_Group())
        elif not re.search(r"\w", source[start:end]):
            continue  # A stray marker such as "\\-" carries no requirement.

        spans = groups[-1].spans
        if not spans or marker or (blank and indent <= spans[-1].indent):
            spans.append(_Span(start, end, indent, marker is not None))
        else:
            # Keep line wrapping and indented notes with the preceding item.
            spans[-1].end = end
        blank = False
    return groups


def _items(source: str, group: _Group, first: int) -> list[Criterion]:
    items = []
    ancestors: list[tuple[int, int]] = []
    ambiguous_scope = False
    intro: int | None = None
    polarity_conflict: set[int] = set()
    for index, span in enumerate(group.spans):
        ordinal = first + index
        quote = source[span.start : span.end]
        if not span.listed:
            ancestors.clear()
            if intro:
                # "Meets one of the below" followed by unindented labels.
                ancestors.append((-2, intro))
        while ancestors and ancestors[-1][0] >= span.indent:
            ancestors.pop()
        parent = ancestors[-1][1] if ancestors else None
        reasons = []
        if parent is None and span.listed:
            intro = None
        if (
            group.kind == "inclusion" and _LIST_INTRO.search(quote) and _EXCLUDES.search(quote)
        ) or parent in polarity_conflict:
            polarity_conflict.add(ordinal)
            reasons.append("polarity_conflict")
        if group.kind == "unknown":
            reasons.append("unknown_section")
        if group.qualified:
            reasons.append("qualified_heading")
        if not span.listed:
            reasons.append("unstructured_text")
        if "\n" in quote or "\r" in quote:
            reasons.append("multiline")
        following = group.spans[index + 1] if index + 1 < len(group.spans) else None
        if parent or (following and following.indent > span.indent):
            reasons.append("nested_list")
        if (
            span.listed
            and following
            and following.listed
            and following.indent == span.indent
            and _LIST_INTRO.search(quote)
        ):
            # No indentation tells us where the alternatives end. Flag the
            # remaining group rather than inventing a parent or a boundary.
            ambiguous_scope = True
        if span.listed and following and not following.listed and _LIST_INTRO.search(quote):
            intro = ordinal
        if ambiguous_scope or intro:
            reasons.append("ambiguous_scope")

        # Some records introduce a list with an unindented cohort label or
        # prose paragraph. Preserve it as possible context for sibling bullets.
        if not span.listed and not quote.endswith((".", "!", "?", ";")):
            ancestors.append((-1, ordinal))
        else:
            ancestors.append((span.indent, ordinal))
        items.append(
            Criterion(
                ordinal,
                group.kind,
                group.heading,
                span.start,
                span.end,
                quote,
                parent,
                tuple(reasons),
                ("possible_compound",) if _COMPOUND.search(quote) else (),
                _child_logic(quote),
            )
        )
    return items


def _introduced(groups: list[_Group], index: int) -> bool:
    """A bare heading followed by a fuller one for the same section is not an empty section."""
    return index + 1 < len(groups) and groups[index + 1].kind == groups[index].kind != "unknown"


def parse_eligibility(source: str | None) -> ParseResult:
    """Return candidate items and study-level review reasons, never a verdict."""
    if not source or not source.strip():
        return ParseResult((), ("missing_eligibility",))

    groups = _groups(source)
    items: list[Criterion] = []
    reasons = []
    groups = [g for i, g in enumerate(groups) if g.spans or not _introduced(groups, i)]
    for kind in ("inclusion", "exclusion"):
        matches = [group for group in groups if group.kind == kind]
        if not matches:
            reasons.append(f"missing_{kind}_heading")
        elif len(matches) > 1:
            reasons.append(f"multiple_{kind}_headings")
    if any(group.heading and not group.spans for group in groups):
        reasons.append("empty_section")
    if any(group.kind == "unknown" and group.spans for group in groups):
        reasons.append("unclassified_text")
    for group in groups:
        items.extend(_items(source, group, len(items) + 1))
    return ParseResult(tuple(items), tuple(reasons))

"""Splits page text into passages that keep paragraphs (and headings with their text) together.

Whole paragraphs are packed into a passage up to the target size; a heading starts a new passage
and never ends one.
A paragraph longer than the target is split at sentence (or clause, or word) boundaries, with some
overlap so a sentence cut in two still appears whole in one passage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from meridian.knowledge.parsing import Page

TARGET = 900  # characters; ~200 tokens, small enough to quote, big enough to hold a clause
OVERLAP = 150
BOUNDARIES = ("\n", ". ", "; ", ", ", " ")
PARAGRAPH = re.compile(r"\S(?:.*?)(?=\n\n|\Z)", re.DOTALL)


@dataclass(frozen=True)
class Passage:
    page: int
    start: int  # offsets into the page's text
    end: int
    text: str


def _is_heading(paragraph: str) -> bool:
    return paragraph.startswith("#") or (
        len(paragraph) < 80 and "\n" not in paragraph and paragraph.isupper()
    )


def _cut(text: str, start: int, limit: int, target: int) -> int:
    """Where to end a piece starting at ``start``: the last good boundary before ``start + target``."""
    hard = start + target
    if hard >= limit:
        return limit
    floor = start + target // 2
    for boundary in BOUNDARIES:
        at = text.rfind(boundary, floor, hard)
        if at != -1:
            return at + len(boundary)
    return hard


def _split_long(text: str, start: int, end: int, target: int, overlap: int) -> list[tuple[int, int]]:
    pieces = []
    while start < end:
        stop = _cut(text, start, end, target)
        pieces.append((start, stop))
        if stop >= end:
            break
        next_start = max(stop - overlap, start + 1)
        space = text.find(" ", next_start, stop)
        start = space + 1 if space != -1 else stop
    return pieces


def _spans(text: str, target: int, overlap: int) -> list[tuple[int, int]]:
    paragraphs = [(m.start(), m.end()) for m in PARAGRAPH.finditer(text)]
    spans: list[tuple[int, int]] = []
    current: tuple[int, int] | None = None
    for p_start, p_end in paragraphs:
        if p_end - p_start > target:
            if current:
                spans.append(current)
                current = None
            spans += _split_long(text, p_start, p_end, target, overlap)
            continue
        starts_section = _is_heading(text[p_start:p_end])
        if current and (starts_section or p_end - current[0] > target):
            spans.append(current)  # a heading starts a new passage: sections are the natural unit
            current = None
        current = (current[0] if current else p_start, p_end)
    if current:
        spans.append(current)
    return _attach_trailing_headings(text, spans)


def _attach_trailing_headings(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Move a heading that ended up last in a passage to the start of the next one."""
    out = list(spans)
    for i in range(len(out) - 1):
        start, end = out[i]
        last_break = text.rfind("\n\n", start, end)
        if last_break == -1:
            continue
        tail = text[last_break + 2 : end]
        if _is_heading(tail.strip()):
            out[i] = (start, last_break)
            out[i + 1] = (last_break + 2, out[i + 1][1])
    return out


def chunk_pages(pages: list[Page], target: int = TARGET, overlap: int = OVERLAP) -> list[Passage]:
    passages: list[Passage] = []
    for page in pages:
        for start, end in _spans(page.text, target, overlap):
            body = page.text[start:end].strip()
            if body:
                passages.append(Passage(page.number, start, end, body))
    return passages

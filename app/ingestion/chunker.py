"""Structure-aware chunking.

Naive fixed-size chunking cuts slides in half and glues unrelated slides
together. Instead we:

1. Respect slide/page boundaries as the primary unit (citations stay exact).
2. Merge consecutive *tiny* slides (title slides, one-liners) so each chunk has
   enough content to be retrievable, while recording the page range.
3. Split *long* pages on paragraph -> sentence boundaries with word overlap.
4. Keep the slide title as a heading; at index time it is prepended to the text
   ("contextual chunk header") which measurably improves retrieval on slides,
   where the title often carries the topic that the bullets never repeat.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .extractors import Page

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])|\n+")


@dataclass
class Chunk:
    ord: int
    page_start: int
    page_end: int
    heading: str
    text: str

    @property
    def words(self) -> int:
        return len(self.text.split())


def _split_units(text: str) -> list[str]:
    units = [u.strip() for u in _SENT_SPLIT.split(text) if u and u.strip()]
    out: list[str] = []
    for u in units:  # hard-wrap pathological "sentences" (tables, code)
        words = u.split()
        while len(words) > 120:
            out.append(" ".join(words[:120]))
            words = words[120:]
        if words:
            out.append(" ".join(words))
    return out


def _split_long(page: Page, target: int, overlap: int) -> list[tuple[str, int]]:
    units = _split_units(page.text)
    pieces: list[str] = []
    cur: list[str] = []
    cur_words = 0
    for unit in units:
        n = len(unit.split())
        if cur and cur_words + n > target:
            pieces.append("\n".join(cur))
            # carry trailing units as overlap
            carry: list[str] = []
            carried = 0
            for prev in reversed(cur):
                carried += len(prev.split())
                carry.insert(0, prev)
                if carried >= overlap:
                    break
            cur, cur_words = carry, sum(len(c.split()) for c in carry)
        cur.append(unit)
        cur_words += n
    if cur:
        pieces.append("\n".join(cur))
    return [(p, page.number) for p in pieces]


def chunk_pages(pages: list[Page], target_words: int = 220, overlap_words: int = 40) -> list[Chunk]:
    chunks: list[Chunk] = []
    pending: list[Page] = []  # tiny pages waiting to be merged

    def flush_pending() -> None:
        if not pending:
            return
        titles = [p.title for p in pending if p.title]
        body = "\n\n".join(
            (f"[{p.title}]\n{p.text}" if p.title and len(pending) > 1 else p.text) for p in pending
        ).strip()
        if body:
            chunks.append(
                Chunk(
                    ord=len(chunks),
                    page_start=pending[0].number,
                    page_end=pending[-1].number,
                    heading=" / ".join(dict.fromkeys(titles))[:200],
                    text=body,
                )
            )
        pending.clear()

    # Only *tiny* pages (title slides, one-liners) are merged: one slide per chunk keeps
    # citations exact, and a slide is already a coherent unit of meaning.
    small = max(20, target_words // 8)
    for page in pages:
        if not page.text.strip() and not page.title:
            continue
        n = len(page.text.split())
        if n > target_words * 1.3:
            flush_pending()
            for text, num in _split_long(page, target_words, overlap_words):
                chunks.append(Chunk(len(chunks), num, num, page.title, text))
        elif n < small:
            pending.append(page)
            if sum(len(p.text.split()) for p in pending) >= small * 2:
                flush_pending()
        else:
            flush_pending()
            chunks.append(Chunk(len(chunks), page.number, page.number, page.title, page.text))
    flush_pending()
    # Drop chunks with essentially no content (e.g. lone "Thank you" slides).
    chunks = [c for c in chunks if c.words >= 4]
    for i, c in enumerate(chunks):
        c.ord = i
    return chunks


def contextualize(doc_name: str, heading: str, text: str) -> str:
    """Text actually indexed: document + heading context prepended to the body."""
    head = f"{doc_name}" + (f" — {heading}" if heading else "")
    return f"{head}\n{text}"

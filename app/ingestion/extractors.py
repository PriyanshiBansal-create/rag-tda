"""Turn uploaded files into a list of `Page`s with structure preserved.

Lecture slides are the primary input, so extraction keeps slide boundaries,
slide titles and speaker notes. Every chunk built later can therefore cite
"Lecture3.pdf, slide 14" precisely.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_EXTENSIONS = {".pdf", ".pptx", ".docx", ".txt", ".md", ".markdown"}


@dataclass
class Page:
    number: int                 # 1-based slide / page / section number
    text: str
    title: str = ""
    kind: str = "page"          # page | slide | section


@dataclass
class Extraction:
    pages: list[Page]
    warnings: list[str] = field(default_factory=list)

    @property
    def word_count(self) -> int:
        return sum(len(p.text.split()) for p in self.pages)


class ExtractionError(RuntimeError):
    pass


# --------------------------------------------------------------------------- helpers

_WS = re.compile(r"[ \t ]+")
_MULTI_NL = re.compile(r"\n{3,}")
_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_BULLETS = re.compile(r"^[\s]*[•▪●◦■□➢➤►\-\*–]\s*", re.MULTILINE)


def clean_text(text: str) -> str:
    text = text.replace("\r", "\n")
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    text = _BULLETS.sub("- ", text)
    text = "\n".join(_WS.sub(" ", line).strip() for line in text.split("\n"))
    text = _MULTI_NL.sub("\n\n", text)
    return text.strip()


def strip_repeated_lines(pages: list[Page], min_pages: int = 4, ratio: float = 0.6) -> None:
    """Remove boilerplate (logos, footers, "Dept. of CSE", page numbers) that repeats on most pages."""
    if len(pages) < min_pages:
        return
    def norm(line: str, page_number: int) -> str:
        # Footers often carry the page number ("Dept. of CSE 14"): strip it only when it IS the
        # page number, so genuine content like "Example 1", "Example 2" is never mistaken for boilerplate.
        line = line.strip().lower()
        m = re.search(r"\s*\b(\d{1,4})\s*$", line)
        return line[: m.start()] if m and int(m.group(1)) == page_number else line

    counts: Counter[str] = Counter()
    for p in pages:
        counts.update({norm(ln, p.number) for ln in p.text.split("\n") if 0 < len(ln.strip()) < 80})
    threshold = max(min_pages - 1, math.ceil(len(pages) * ratio))
    boiler = {ln for ln, c in counts.items() if c >= threshold and ln}
    page_no = re.compile(r"^(page\s*)?\d{1,4}(\s*(/|of)\s*\d{1,4})?$", re.I)
    for p in pages:
        kept = [
            ln for ln in p.text.split("\n")
            if norm(ln, p.number) not in boiler and not page_no.match(ln.strip())
        ]
        p.text = "\n".join(kept).strip()
        if norm(p.title, p.number) in boiler:
            p.title = ""


# --------------------------------------------------------------------------- PDF

def _pdf_title(page) -> str:
    """Heuristic slide title: the largest-font line in the top 40% of the page."""
    try:
        data = page.get_text("dict")
    except Exception:  # pragma: no cover
        return ""
    height = page.rect.height or 1
    best: tuple[float, str] = (0.0, "")
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            y = line["bbox"][1]
            if y > height * 0.4:
                continue
            size = max(s["size"] for s in spans)
            text = " ".join(s["text"].strip() for s in spans).strip()
            if 2 < len(text) < 120 and size > best[0]:
                best = (size, text)
    return best[1]


def extract_pdf(path: Path) -> Extraction:
    try:
        import pymupdf  # type: ignore
    except ImportError:  # pragma: no cover
        import fitz as pymupdf  # type: ignore

    warnings: list[str] = []
    pages: list[Page] = []
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise ExtractionError("This PDF is damaged, password-protected or not really a PDF. "
                              "Re-export it from the original and upload again.") from exc

    if doc.needs_pass:
        raise ExtractionError("This PDF is password-protected. Remove the password and upload again.")
    # Landscape PDFs are almost always exported slide decks.
    landscape = sum(1 for p in doc if p.rect.width > p.rect.height) > len(doc) / 2
    image_only = 0
    for i, page in enumerate(doc, start=1):
        text = clean_text(page.get_text("text", sort=True))
        if len(text) < 15 and page.get_images():
            image_only += 1
        title = _pdf_title(page)
        if title and text.startswith(title):  # don't repeat the slide title inside the body
            text = text[len(title):].lstrip()
        pages.append(Page(number=i, text=text, title=title, kind="slide" if landscape else "page"))
    doc.close()

    if image_only:
        warnings.append(
            f"{image_only} page(s) contain only images (scanned or diagram-only). Their content "
            "cannot be searched; consider uploading a text-based PDF or running OCR first."
        )
    strip_repeated_lines(pages)
    return Extraction(pages=pages, warnings=warnings)


# --------------------------------------------------------------------------- PPTX

def extract_pptx(path: Path) -> Extraction:
    from pptx import Presentation  # type: ignore

    try:
        prs = Presentation(str(path))
    except Exception as exc:
        raise ExtractionError("This PowerPoint file is damaged or not a real .pptx. "
                              "Open it in PowerPoint, save it again as .pptx and re-upload.") from exc

    pages: list[Page] = []
    empty = 0
    for i, slide in enumerate(prs.slides, start=1):
        title = ""
        parts: list[str] = []
        if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
            title = slide.shapes.title.text_frame.text.strip()
        for shape in _iter_shapes(slide.shapes):
            if shape == slide.shapes.title:
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    line = "".join(run.text for run in para.runs).strip()
                    if line:
                        parts.append(("  " * para.level + "- " + line) if para.level else line)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    parts.append(" | ".join(cell.text.strip() for cell in row.cells))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(f"Speaker notes: {notes}")
        text = clean_text("\n".join(parts))
        if not text and not title:
            empty += 1
        pages.append(Page(number=i, text=text, title=title, kind="slide"))

    warnings = [f"{empty} slide(s) had no extractable text (images/diagrams only)."] if empty else []
    strip_repeated_lines(pages)
    return Extraction(pages=pages, warnings=warnings)


def _iter_shapes(shapes):
    for shape in shapes:
        if shape.shape_type == 6 and hasattr(shape, "shapes"):  # GROUP
            yield from _iter_shapes(shape.shapes)
        else:
            yield shape


# --------------------------------------------------------------------------- DOCX

def extract_docx(path: Path) -> Extraction:
    import docx  # type: ignore

    try:
        document = docx.Document(str(path))
    except Exception as exc:
        raise ExtractionError("This Word file is damaged or not a real .docx. "
                              "Open it in Word, save it again as .docx and re-upload.") from exc

    sections: list[Page] = []
    title, buf = "", []

    def flush() -> None:
        text = clean_text("\n".join(buf))
        if text or title:
            sections.append(Page(number=len(sections) + 1, text=text, title=title, kind="section"))

    for para in document.paragraphs:
        style = (para.style.name or "").lower() if para.style is not None else ""
        txt = para.text.strip()
        if not txt:
            continue
        if style.startswith("heading") or style == "title":
            flush()
            title, buf = txt, []
        else:
            buf.append(txt)
    flush()
    for table in document.tables:
        rows = [" | ".join(c.text.strip() for c in row.cells) for row in table.rows]
        sections.append(Page(number=len(sections) + 1, text=clean_text("\n".join(rows)), title="Table", kind="section"))
    return Extraction(pages=sections)


# --------------------------------------------------------------------------- TXT / MD

_MD_HEADING = re.compile(r"^(#{1,3})\s+(.+)$", re.MULTILINE)


def extract_text(path: Path) -> Extraction:
    raw = path.read_text(encoding="utf-8", errors="replace")
    matches = list(_MD_HEADING.finditer(raw))
    pages: list[Page] = []
    if matches:
        if matches[0].start() > 0 and raw[: matches[0].start()].strip():
            pages.append(Page(1, clean_text(raw[: matches[0].start()]), "", "section"))
        for idx, m in enumerate(matches):
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
            body = clean_text(raw[m.end():end])
            pages.append(Page(len(pages) + 1, body, m.group(2).strip(), "section"))
    else:
        # No headings: group paragraphs into ~300-word pseudo-pages.
        paras = [p.strip() for p in raw.split("\n\n") if p.strip()]
        buf: list[str] = []
        for para in paras:
            buf.append(para)
            if sum(len(b.split()) for b in buf) > 300:
                pages.append(Page(len(pages) + 1, clean_text("\n\n".join(buf)), "", "section"))
                buf = []
        if buf:
            pages.append(Page(len(pages) + 1, clean_text("\n\n".join(buf)), "", "section"))
    return Extraction(pages=pages)


# --------------------------------------------------------------------------- dispatch

def extract(path: Path) -> Extraction:
    ext = path.suffix.lower()
    if ext == ".pdf":
        result = extract_pdf(path)
    elif ext == ".pptx":
        result = extract_pptx(path)
    elif ext == ".docx":
        result = extract_docx(path)
    elif ext in {".txt", ".md", ".markdown"}:
        result = extract_text(path)
    else:
        raise ExtractionError(
            f"Unsupported file type '{ext}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
            + (" (save .ppt files as .pptx first)" if ext == ".ppt" else "")
        )
    if result.word_count < 5:
        raise ExtractionError(
            "No readable text found in this file."
            + (" If it is scanned, run OCR on it first (e.g. 'Make searchable' in your PDF tool)." if ext == ".pdf" else "")
        )
    return result

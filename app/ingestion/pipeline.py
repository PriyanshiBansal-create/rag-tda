"""Ingestion orchestration: file -> pages -> chunks -> DB rows -> vectors."""
from __future__ import annotations

import hashlib
import logging
from collections import Counter
from pathlib import Path

from .. import db
from ..config import settings
from ..retrieval.index import indexes
from .chunker import chunk_pages
from .extractors import ExtractionError, extract

log = logging.getLogger(__name__)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def find_duplicate(course_id: str, digest: str) -> dict | None:
    return db.query_one(
        "SELECT * FROM documents WHERE course_id = ? AND sha256 = ? AND status != 'failed'",
        (course_id, digest),
    )


def process_document(doc_id: str) -> None:
    """Runs in a background thread. Never raises: failures are recorded on the row."""
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if doc is None:
        return
    try:
        extraction = extract(Path(doc["stored_path"]))
        chunks = chunk_pages(
            extraction.pages, settings.chunk_target_words, settings.chunk_overlap_words
        )
        if not chunks:
            raise ExtractionError("Document produced no usable text chunks.")
        unit_kind = Counter(p.kind for p in extraction.pages).most_common(1)[0][0]
        indexes.remove_document(doc["course_id"], doc_id)
        db.execute("DELETE FROM chunks WHERE document_id = ?", (doc_id,))
        db.insert_many(
            "chunks",
            [
                {
                    "id": f"{doc_id}-{c.ord:04d}",
                    "course_id": doc["course_id"],
                    "document_id": doc_id,
                    "ord": c.ord,
                    "page_start": c.page_start,
                    "page_end": c.page_end,
                    "heading": c.heading,
                    "text": c.text,
                    "words": c.words,
                }
                for c in chunks
            ],
        )
        db.update(
            "documents",
            doc_id,
            {
                "status": "ready",
                "pages": len(extraction.pages),
                "chunks": len(chunks),
                "words": extraction.word_count,
                "warnings": extraction.warnings,
                "unit_kind": unit_kind,
                "error": "",
            },
        )
        indexes.invalidate(doc["course_id"])
        log.info("Ingested %s: %d pages, %d chunks", doc["filename"], len(extraction.pages), len(chunks))
    except ExtractionError as exc:  # expected, user-fixable: no traceback noise
        log.warning("Could not ingest %s: %s", doc["filename"], exc)
        indexes.remove_document(doc["course_id"], doc_id)
        db.update("documents", doc_id, {"status": "failed", "error": str(exc)})
        return
    except Exception as exc:
        log.exception("Ingestion failed for %s", doc["filename"])
        indexes.remove_document(doc["course_id"], doc_id)
        msg = f"Unexpected error while reading this file ({type(exc).__name__}). Try re-saving it and uploading again."
        db.update("documents", doc_id, {"status": "failed", "error": msg})
        return
    # Warm the index now so embedding cost is paid at upload, not on the first question.
    # A failure here (e.g. a locked file on Windows) is not a document failure: the index
    # rebuilds itself on next use.
    try:
        indexes.get(doc["course_id"])
    except Exception:
        log.warning("Index warm-up failed for course %s; it will be rebuilt on demand", doc["course_id"], exc_info=True)

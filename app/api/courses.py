"""Courses, documents (upload/ingest), topic map and raw search."""
from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from .. import db, jobs
from ..config import settings
from ..ingestion.extractors import SUPPORTED_EXTENSIONS
from ..ingestion.pipeline import find_duplicate, process_document, sha256_of
from ..retrieval.index import confidence, indexes
from ..services import topics as topic_service

router = APIRouter(prefix="/api")


def require_course(cid: str) -> dict:
    course = db.query_one("SELECT * FROM courses WHERE id = ?", (cid,))
    if not course:
        raise HTTPException(404, "Course not found")
    return course


def _clean_name(v):
    if v is None:
        return v
    v = v.strip()
    if not v:
        raise ValueError("Course name can't be empty")
    return v


class CourseIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    code: str = Field("", max_length=40)
    description: str = ""
    outcomes: list[str] = []

    _name = field_validator("name")(classmethod(lambda cls, v: _clean_name(v)))


class CoursePatch(BaseModel):
    name: str | None = Field(None, max_length=120)
    code: str | None = Field(None, max_length=40)
    description: str | None = None
    outcomes: list[str] | None = None

    _name = field_validator("name")(classmethod(lambda cls, v: _clean_name(v)))


@router.get("/courses")
def list_courses():
    rows = db.query("SELECT * FROM courses ORDER BY created_at DESC")
    for r in rows:
        stats = db.query_one(
            "SELECT COUNT(*) AS docs, COALESCE(SUM(chunks),0) AS chunks FROM documents WHERE course_id = ? AND status='ready'",
            (r["id"],))
        r.update(stats or {})
    return rows


@router.post("/courses")
def create_course(body: CourseIn):
    row = {"id": db.new_id("crs_"), "name": body.name.strip(), "code": body.code.strip(),
           "description": body.description.strip(), "outcomes": [o.strip() for o in body.outcomes if o.strip()],
           "created_at": db.now()}
    db.insert("courses", row)
    return row


@router.get("/courses/{cid}")
def get_course(cid: str):
    course = require_course(cid)
    course["index"] = indexes.get(cid).stats()
    return course


@router.patch("/courses/{cid}")
def patch_course(cid: str, body: CoursePatch):
    require_course(cid)
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    db.update("courses", cid, fields)
    return require_course(cid)


@router.delete("/courses/{cid}")
def delete_course(cid: str):
    require_course(cid)
    db.execute("DELETE FROM courses WHERE id = ?", (cid,))
    db.execute("DELETE FROM chunks WHERE course_id = ?", (cid,))
    shutil.rmtree(settings.uploads_dir / cid, ignore_errors=True)
    indexes.drop(cid)
    return {"ok": True}


# ----------------------------------------------------------------- documents

@router.get("/courses/{cid}/documents")
def list_documents(cid: str):
    require_course(cid)
    return db.query("SELECT * FROM documents WHERE course_id = ? ORDER BY created_at DESC", (cid,))


@router.post("/courses/{cid}/documents")
async def upload_documents(cid: str, background: BackgroundTasks, files: list[UploadFile] = File(...),
                           kind: str = Form("material")):
    require_course(cid)
    if kind not in {"material", "past_paper", "syllabus"}:
        raise HTTPException(400, "kind must be material, past_paper or syllabus")
    folder = settings.uploads_dir / cid
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for f in files:
        name = Path(f.filename or "upload").name
        ext = Path(name).suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            reason = (f"{ext} files aren't supported" if ext else "The file has no extension") \
                + ". Use PDF, PPTX, DOCX, TXT or MD." + (" Save .ppt as .pptx first." if ext == ".ppt" else "") \
                + (" Save .doc as .docx first." if ext == ".doc" else "")
            out.append({"filename": name, "status": "rejected", "error": reason})
            continue
        doc_id = db.new_id("doc_")
        dest = folder / f"{doc_id}{ext}"
        size = 0
        with open(dest, "wb") as fh:
            while chunk := await f.read(1 << 20):
                size += len(chunk)
                if size > settings.max_upload_mb * (1 << 20):
                    fh.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(413, f"{name} exceeds {settings.max_upload_mb} MB")
                fh.write(chunk)
        digest = sha256_of(dest)
        dup = find_duplicate(cid, digest)
        if dup:
            dest.unlink(missing_ok=True)
            out.append({**dup, "duplicate": True})
            continue
        row = {"id": doc_id, "course_id": cid, "filename": name, "stored_path": str(dest), "kind": kind,
               "status": "processing", "sha256": digest, "created_at": db.now()}
        db.insert("documents", row)
        background.add_task(process_document, doc_id)
        out.append(row)
    return out


@router.patch("/documents/{did}")
def change_document_kind(did: str, kind: str):
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (did,))
    if not doc:
        raise HTTPException(404, "Document not found")
    if kind not in {"material", "past_paper", "syllabus"}:
        raise HTTPException(400, "Invalid kind")
    db.update("documents", did, {"kind": kind})
    indexes.invalidate(doc["course_id"])
    return {"ok": True}


@router.delete("/documents/{did}")
def delete_document(did: str):
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (did,))
    if not doc:
        raise HTTPException(404, "Document not found")
    indexes.remove_document(doc["course_id"], did)
    db.execute("DELETE FROM chunks WHERE document_id = ?", (did,))
    db.execute("DELETE FROM documents WHERE id = ?", (did,))
    try:
        Path(doc["stored_path"]).unlink(missing_ok=True)
    except OSError:  # e.g. file open in another program on Windows; the DB row is already gone
        pass
    indexes.invalidate(doc["course_id"])
    return {"ok": True}


@router.post("/documents/{did}/reprocess")
def reprocess_document(did: str, background: BackgroundTasks):
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (did,))
    if not doc:
        raise HTTPException(404, "Document not found")
    db.update("documents", did, {"status": "processing", "error": ""})
    background.add_task(process_document, did)
    return {"ok": True}


@router.get("/documents/{did}/file")
def download_document(did: str):
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (did,))
    if not doc or not Path(doc["stored_path"]).exists():
        raise HTTPException(404, "File not found")
    return FileResponse(doc["stored_path"], filename=doc["filename"],
                        content_disposition_type="inline")


@router.get("/documents/{did}/chunks")
def document_chunks(did: str):
    return db.query("SELECT id, ord, page_start, page_end, heading, text, words FROM chunks "
                    "WHERE document_id = ? ORDER BY ord", (did,))


@router.get("/chunks/{chunk_id}")
def get_chunk(chunk_id: str):
    row = db.query_one("SELECT c.*, d.filename, d.unit_kind FROM chunks c JOIN documents d ON d.id = c.document_id "
                       "WHERE c.id = ?", (chunk_id,))
    if not row:
        raise HTTPException(404, "Chunk not found")
    return row


# ----------------------------------------------------------------- topics & search

@router.get("/courses/{cid}/topics")
def get_topics(cid: str):
    require_course(cid)
    return topic_service.get_topic_map(cid)


@router.post("/courses/{cid}/topics/build")
def build_topics(cid: str):
    require_course(cid)
    return {"job_id": jobs.submit("topics", topic_service.build_topic_map, cid)}


@router.get("/courses/{cid}/search")
def search(cid: str, q: str, k: int = 8):
    require_course(cid)
    hits = indexes.get(cid).search(q, k=k)
    return {"query": q, "confidence": confidence(hits),
            "results": [{**h.to_source(), "lexical": round(h.lexical, 3),
                         "semantic": None if h.semantic is None else round(h.semantic, 3)} for h in hits]}

"""Chat, generators (jobs), learning loop, artifacts and exports."""
from __future__ import annotations

import json
import re
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from .. import db, jobs
from ..llm.client import LLMError
from ..services import exam as exam_service
from ..services import export, learning, mcq, qa, study
from .courses import require_course

router = APIRouter(prefix="/api")


# ----------------------------------------------------------------- chat

class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None
    mode: Literal["tutor", "concise", "eli5", "socratic", "exam"] = "tutor"
    marks: int = Field(5, ge=1, le=20)
    doc_ids: list[str] | None = None
    allow_general: bool = False


@router.post("/courses/{cid}/chat")
def chat(cid: str, body: ChatIn):
    require_course(cid)

    def events():
        try:
            for ev in qa.answer_stream(cid, body.question, body.session_id, body.mode, body.marks,
                                       body.doc_ids, body.allow_general):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as exc:  # surface errors to the UI instead of a dropped stream
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class FollowIn(BaseModel):
    question: str
    answer: str


@router.post("/followups")
def followups(body: FollowIn):
    return {"followups": qa.followups(body.question, body.answer)}


@router.get("/courses/{cid}/sessions")
def sessions(cid: str):
    return db.query("SELECT * FROM chat_sessions WHERE course_id = ? ORDER BY created_at DESC", (cid,))


@router.get("/sessions/{sid}/messages")
def session_messages(sid: str):
    return db.query("SELECT * FROM chat_messages WHERE session_id = ? ORDER BY created_at", (sid,))


@router.delete("/sessions/{sid}")
def delete_session(sid: str):
    db.execute("DELETE FROM chat_sessions WHERE id = ?", (sid,))
    return {"ok": True}


# ----------------------------------------------------------------- generators

@router.get("/exam/presets")
def exam_presets():
    return exam_service.PRESETS


class ExamIn(BaseModel):
    blueprint: dict | None = None
    preset: Literal["mid", "end", "quiz"] = "mid"
    topics: list[str] | None = None
    doc_ids: list[str] | None = None
    difficulty_mix: dict[str, float] | None = None
    instructions: str = ""


def _validate_blueprint(bp: dict) -> dict:
    try:
        secs = bp["sections"]
        assert isinstance(secs, list) and 0 < len(secs) <= 8
        for s in secs:
            s["count"] = int(s["count"])
            s["marks"] = float(s["marks"])
            assert 0 < s["count"] <= 30 and 0 < s["marks"] <= 50
            s.setdefault("bloom", ["Understand"])
            s.setdefault("choice", "none")
            s.setdefault("type", "mixed")
            s.setdefault("title", "")
    except (KeyError, AssertionError, TypeError, ValueError):
        raise HTTPException(400, "Invalid blueprint: each section needs count (1-30) and marks (1-50).")
    return bp


@router.post("/courses/{cid}/exam")
def generate_exam(cid: str, body: ExamIn):
    require_course(cid)
    bp = _validate_blueprint(body.blueprint or exam_service.preset(body.preset))
    return {"job_id": jobs.submit("exam", exam_service.generate_exam, cid, bp, body.topics, body.doc_ids,
                                  body.difficulty_mix, body.instructions)}


class RegenIn(BaseModel):
    section_index: int
    question_index: int
    instruction: str = ""


@router.post("/courses/{cid}/artifacts/{aid}/regenerate")
def regenerate(cid: str, aid: str, body: RegenIn):
    try:
        return exam_service.regenerate_question(cid, aid, body.section_index, body.question_index, body.instruction)
    except (ValueError, IndexError) as exc:
        raise HTTPException(400, str(exc))
    except LLMError as exc:
        raise HTTPException(502, str(exc))


class McqIn(BaseModel):
    n: int = Field(10, ge=1, le=50)
    difficulty: Literal["easy", "medium", "hard", "mixed"] = "mixed"
    topics: list[str] | None = None
    doc_ids: list[str] | None = None
    query: str | None = None
    adaptive: bool = False
    verify: bool = True


@router.post("/courses/{cid}/mcq")
def generate_mcq(cid: str, body: McqIn):
    require_course(cid)
    return {"job_id": jobs.submit("mcq", mcq.generate_mcqs, cid, body.n, body.difficulty, body.topics,
                                  body.doc_ids, body.query, body.adaptive, body.verify)}


class CardsIn(BaseModel):
    n: int = Field(20, ge=4, le=60)
    topics: list[str] | None = None
    doc_ids: list[str] | None = None
    query: str | None = None


@router.post("/courses/{cid}/flashcards")
def generate_cards(cid: str, body: CardsIn):
    require_course(cid)
    return {"job_id": jobs.submit("flashcards", learning.generate_flashcards, cid, body.n, body.topics,
                                  body.doc_ids, body.query)}


class SummaryIn(BaseModel):
    kind: Literal["summary", "cheatsheet", "glossary"] = "summary"
    doc_ids: list[str] | None = None
    topics: list[str] | None = None


@router.post("/courses/{cid}/summary")
def generate_summary(cid: str, body: SummaryIn):
    require_course(cid)
    return {"job_id": jobs.submit("summary", study.summarize, cid, body.kind, body.doc_ids, body.topics)}


@router.post("/courses/{cid}/past-papers/analyze")
def analyze_papers(cid: str):
    require_course(cid)
    return {"job_id": jobs.submit("past_papers", study.analyze_past_papers, cid)}


@router.get("/jobs/{jid}")
def job_status(jid: str):
    job = jobs.get(jid)
    if not job:
        raise HTTPException(404, "Job not found (it may have expired)")
    return job


# ----------------------------------------------------------------- learning loop

class PlanIn(BaseModel):
    exam_date: str
    hours_per_day: float = Field(2, gt=0, le=16)
    start_date: str | None = None
    topics: list[str] | None = None
    exam_name: str = "Exam"


@router.post("/courses/{cid}/plan")
def plan(cid: str, body: PlanIn):
    require_course(cid)
    try:
        return study.study_plan(cid, body.exam_date, body.hours_per_day, body.start_date, body.topics, body.exam_name)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class EvalIn(BaseModel):
    question: str = Field(min_length=3)
    answer: str = Field(min_length=1, max_length=20000)
    max_marks: float = Field(5, gt=0, le=50)
    rubric: list | str | None = None


@router.post("/courses/{cid}/evaluate")
def evaluate(cid: str, body: EvalIn):
    require_course(cid)
    try:
        return learning.evaluate_answer(cid, body.question, body.answer, body.max_marks, body.rubric)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except LLMError as exc:
        raise HTTPException(502, str(exc))


class QuizSubmit(BaseModel):
    answers: list[dict]


@router.post("/courses/{cid}/quiz/{aid}/submit")
def submit_quiz(cid: str, aid: str, body: QuizSubmit):
    try:
        return learning.record_quiz(cid, aid, body.answers)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.get("/courses/{cid}/dashboard")
def dashboard(cid: str):
    require_course(cid)
    return learning.dashboard(cid)


@router.get("/courses/{cid}/flashcards/due")
def due(cid: str, deck_id: str | None = None):
    return learning.due_cards(cid, deck_id)


@router.get("/courses/{cid}/decks/{deck_id}/cards")
def deck(cid: str, deck_id: str):
    return learning.deck_cards(cid, deck_id)


class ReviewIn(BaseModel):
    grade: int = Field(ge=0, le=5)


@router.post("/courses/{cid}/flashcards/{card_id}/review")
def review(cid: str, card_id: str, body: ReviewIn):
    try:
        return learning.review_card(cid, card_id, body.grade)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


# ----------------------------------------------------------------- artifacts

@router.get("/courses/{cid}/artifacts")
def artifacts(cid: str, kind: str | None = None):
    sql = "SELECT id, course_id, kind, title, created_at FROM artifacts WHERE course_id = ?"
    params: list = [cid]
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    return db.query(sql + " ORDER BY created_at DESC", params)


@router.get("/artifacts/{aid}")
def get_artifact(aid: str):
    art = db.query_one("SELECT * FROM artifacts WHERE id = ?", (aid,))
    if not art:
        raise HTTPException(404, "Not found")
    return art


@router.delete("/artifacts/{aid}")
def delete_artifact(aid: str):
    db.execute("DELETE FROM flashcards WHERE deck_id = ?", (aid,))
    db.execute("DELETE FROM artifacts WHERE id = ?", (aid,))
    return {"ok": True}


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")[:80] or "export"


@router.get("/artifacts/{aid}/export")
def export_artifact(aid: str, format: Literal["docx", "md", "csv"] = "docx", key: bool = False):
    art = get_artifact(aid)
    p, title = art["payload"], art["title"]
    if art["kind"] == "exam":
        name = _safe(title + ("_answer_key" if key else ""))
        if format == "md":
            data, mime, ext = export.exam_markdown(p, key).encode(), "text/markdown", "md"
        else:
            data, mime, ext = export.exam_docx(p, key), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"
    elif art["kind"] == "mcq_set":
        md = export.mcq_markdown(title, p)
        name = _safe(title)
        if format == "md":
            data, mime, ext = md.encode(), "text/markdown", "md"
        else:
            data, mime, ext = export.markdown_docx(title, md), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"
    elif art["kind"] == "flashcard_deck":
        cards = db.query("SELECT * FROM flashcards WHERE deck_id = ?", (aid,))
        data, mime, ext, name = export.flashcards_csv(cards), "text/csv", "csv", _safe(title)
    elif art["kind"] == "summary":
        name = _safe(title)
        if format == "md":
            data, mime, ext = p["markdown"].encode(), "text/markdown", "md"
        else:
            data, mime, ext = export.markdown_docx(title, p["markdown"]), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"
    else:
        data, mime, ext, name = json.dumps(p, indent=2).encode(), "application/json", "json", _safe(title)
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}.{ext}"'})

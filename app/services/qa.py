"""Grounded question answering with verifiable citations.

Flow: (conversation-aware query rewrite) -> hybrid retrieval -> grounded,
cited generation streamed to the client -> persisted with its sources.
"""
from __future__ import annotations

import re
from typing import Iterator

from .. import db
from ..llm import prompts as P
from ..llm.client import LLMError, llm
from ..retrieval.index import confidence, indexes

CITE = re.compile(r"\[S(\d+)\]")


def course_name(course_id: str) -> str:
    c = db.query_one("SELECT name, code FROM courses WHERE id = ?", (course_id,))
    if not c:
        return "this course"
    return f"{c['code']} {c['name']}".strip()


def get_history(session_id: str, limit: int = 6) -> list[dict]:
    rows = db.query(
        "SELECT role, content FROM chat_messages WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
        (session_id, limit),
    )
    return list(reversed(rows))


def rewrite_query(question: str, history: list[dict]) -> str:
    if not history:
        return question
    convo = "\n".join(f"{m['role']}: {m['content'][:600]}" for m in history[-4:])
    try:
        out = llm.chat(
            [
                {"role": "system", "content": P.REWRITE_SYSTEM},
                {"role": "user", "content": f"Conversation:\n{convo}\n\nLatest message: {question}"},
            ],
            task="rewrite",
            temperature=0,
            max_tokens=100,
        ).strip().strip('"')
        return out if 3 < len(out) < 400 else question
    except LLMError:
        return question


def build_messages(course_id: str, question: str, sources: list[dict], history: list[dict],
                   mode: str, marks: int, allow_general: bool) -> list[dict]:
    mode_text = P.QA_MODES.get(mode, P.QA_MODES["tutor"]).format(marks=marks)
    system = P.QA_SYSTEM.format(
        course=course_name(course_id),
        general_rule=P.GENERAL_ALLOWED if allow_general else P.GENERAL_FORBIDDEN,
        mode_instructions=mode_text,
    )
    msgs = [{"role": "system", "content": system}]
    for m in history[-4:]:
        # Old answers cite *their* sources as [S1]..; the new turn reuses those tags for different
        # passages, so stale tags are removed to stop the model copying wrong citations.
        msgs.append({"role": m["role"], "content": CITE.sub("", m["content"])[:1500]})
    msgs.append(
        {
            "role": "user",
            "content": P.QA_USER.format(
                sources=P.format_sources(sources) if sources else "(no relevant sources were found)",
                question=question,
            ),
        }
    )
    return msgs


def ensure_session(course_id: str, session_id: str | None, question: str) -> str:
    if session_id and db.query_one("SELECT id FROM chat_sessions WHERE id = ?", (session_id,)):
        return session_id
    sid = db.new_id("ses_")
    title = question.strip().split("\n")[0][:60] or "New chat"
    db.insert("chat_sessions", {"id": sid, "course_id": course_id, "title": title, "created_at": db.now()})
    return sid


def answer_stream(course_id: str, question: str, session_id: str | None = None, mode: str = "tutor",
                  marks: int = 5, doc_ids: list[str] | None = None, allow_general: bool = False,
                  top_k: int | None = None) -> Iterator[dict]:
    """Yields events: session -> sources -> token* -> done (or error)."""
    sid = ensure_session(course_id, session_id, question)
    yield {"type": "session", "session_id": sid}

    history = get_history(sid)
    search_query = rewrite_query(question, history)
    hits = indexes.get(course_id).search(search_query, k=top_k, doc_ids=doc_ids)
    sources = [h.to_source() for h in hits]
    conf = confidence(hits)
    yield {"type": "sources", "sources": sources, "confidence": conf, "search_query": search_query}

    db.insert("chat_messages", {
        "id": db.new_id("msg_"), "session_id": sid, "role": "user", "content": question,
        "meta": {"mode": mode, "marks": marks}, "created_at": db.now(),
    })

    messages = build_messages(course_id, question, sources, history, mode, marks, allow_general)
    parts: list[str] = []
    try:
        for token in llm.stream(messages, task=f"qa:{mode}"):
            parts.append(token)
            yield {"type": "token", "text": token}
    except LLMError as exc:
        yield {"type": "error", "message": str(exc)}
        return

    answer = "".join(parts)
    used = sorted({int(n) for n in CITE.findall(answer) if 0 < int(n) <= len(sources)})
    mid = db.new_id("msg_")
    db.insert("chat_messages", {
        "id": mid, "session_id": sid, "role": "assistant", "content": answer,
        "meta": {"sources": sources, "confidence": conf, "used": used, "mode": mode,
                 "search_query": search_query},
        "created_at": db.now(),
    })
    yield {"type": "done", "message_id": mid, "used": used, "confidence": conf}


def followups(question: str, answer: str) -> list[str]:
    try:
        data = llm.json(
            [
                {"role": "system", "content": P.FOLLOWUPS_SYSTEM},
                {"role": "user", "content": f"Question: {question}\n\nAnswer: {answer[:3000]}"},
            ],
            task="followups",
            temperature=0.5,
            max_tokens=300,
        )
        return [str(q) for q in data.get("followups", [])][:3]
    except (LLMError, AttributeError):
        return []

"""Helpers shared by the generation services."""
from __future__ import annotations

import re

from .. import db
from ..retrieval.index import Hit, indexes

TAG = re.compile(r"S(\d+)")


def chunk_source(chunk: dict, tag: str, max_words: int | None = None) -> dict:
    src = Hit(chunk=chunk, score=0.0, tag=tag).to_source()
    if max_words:
        words = src["text"].split()
        if len(words) > max_words:
            src["text"] = " ".join(words[:max_words]) + " …"
    return src


def tag_sources(chunks: list[dict], max_words: int | None = None, start: int = 1) -> list[dict]:
    return [chunk_source(c, f"S{i}", max_words) for i, c in enumerate(chunks, start=start)]


def resolve_tags(tags, sources: list[dict]) -> list[dict]:
    """Map model-emitted tags (["S2", "S5"]) to compact citation dicts."""
    by_tag = {s["tag"]: s for s in sources}
    if isinstance(tags, str):
        tags = TAG.findall(tags) and [f"S{n}" for n in TAG.findall(tags)]
    if not isinstance(tags, list):
        tags = []
    out = []
    for t in tags:
        m = TAG.search(str(t))
        if m and f"S{m.group(1)}" in by_tag:
            s = by_tag[f"S{m.group(1)}"]
            out.append({"filename": s["filename"], "pages": s["pages"], "unit_label": s["unit_label"],
                        "heading": s["heading"], "chunk_id": s["chunk_id"]})
    # de-duplicate while keeping order
    seen, uniq = set(), []
    for c in out:
        if c["chunk_id"] not in seen:
            seen.add(c["chunk_id"])
            uniq.append(c)
    return uniq


def gather_context(course_id: str, *, topics: list[str] | None = None, doc_ids: list[str] | None = None,
                   query: str | None = None, n: int = 10, per_topic: int = 3, seed: int | None = None) -> list[dict]:
    """Collect diverse, relevant chunks for a generation task.

    Priority: explicit query > selected topics (each searched separately so all are covered)
    > a stratified sample of the selected documents (whole-syllabus coverage).
    """
    idx = indexes.get(course_id)
    chosen: dict[str, dict] = {}
    if query:
        for h in idx.search(query, k=n, doc_ids=doc_ids, diverse=True):
            chosen[h.chunk["id"]] = h.chunk
    if topics:
        topic_rows = {t["name"]: t for t in db.query("SELECT * FROM topics WHERE course_id = ?", (course_id,))}
        for t in topics:
            row = topic_rows.get(t)
            q = t + (" " + " ".join(row["keywords"][:6]) if row and row.get("keywords") else "")
            for h in idx.search(q, k=per_topic, doc_ids=doc_ids, diverse=True):
                chosen.setdefault(h.chunk["id"], h.chunk)
    if len(chosen) < n and not query:
        for c in idx.sample(n - len(chosen), doc_ids=doc_ids, seed=seed):
            chosen.setdefault(c["id"], c)
    # keep reading order (document, position) so the model sees coherent material
    order = {c["id"]: i for i, c in enumerate(idx.chunks)}
    return sorted(chosen.values(), key=lambda c: order.get(c["id"], 0))[: max(n, len(topics or []) * per_topic)]


def save_artifact(course_id: str, kind: str, title: str, payload: dict) -> dict:
    row = {"id": db.new_id("art_"), "course_id": course_id, "kind": kind, "title": title,
           "payload": payload, "created_at": db.now()}
    db.insert("artifacts", row)
    return row


def batched(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), size)]


# ----------------------------------------------------------------- coercing messy model output
# Real models return numbers as strings ("2", "high"), lists as comma strings, top-level lists
# instead of objects, letters instead of indexes... Everything model-generated passes through these.

def get_list(data, key: str) -> list:
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    value = data.get(key)
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    lists = [v for v in data.values() if isinstance(v, list)]
    return lists[0] if len(lists) == 1 else []


def to_float(value, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    return float(m.group()) if m else default


def to_str_list(value, limit: int = 20) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,;\n]", value)
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()][:limit]


_IMPORTANCE_WORDS = {"critical": 5, "very high": 5, "high": 5, "medium": 3, "moderate": 3, "low": 1, "minor": 1}


def to_importance(value) -> float:
    if isinstance(value, str) and value.strip().lower() in _IMPORTANCE_WORDS:
        return float(_IMPORTANCE_WORDS[value.strip().lower()])
    return min(5.0, max(1.0, to_float(value, 3.0)))


BLOOM_LEVELS = ["Remember", "Understand", "Apply", "Analyze", "Evaluate", "Create"]


def to_bloom(value, default: str = "Understand") -> str:
    v = str(value or "").strip().lower()
    for level in BLOOM_LEVELS:
        if v.startswith(level.lower()[:4]):
            return level
    return default


def canonical_topic(name, known: list[str]) -> str:
    """Map a model-written topic label onto the course topic map so mastery, quizzes and the
    planner all talk about the same topics ("page replacement fifo" -> "Page Replacement: FIFO")."""
    name = str(name or "").strip()
    if not name or not known:
        return name
    low = name.casefold()
    for k in known:
        if k.casefold() == low:
            return k
    from ..retrieval.bm25 import tokenize

    q = set(tokenize(name))
    if not q:
        return name
    best, best_score = name, 0.0
    for k in known:
        kt = set(tokenize(k))
        if not kt:
            continue
        score = len(q & kt) / len(q | kt)
        if q <= kt or kt <= q:
            score = max(score, 0.6)
        if score > best_score:
            best, best_score = k, score
    return best if best_score >= 0.34 else name


def topic_names_for(course_id: str) -> list[str]:
    return [r["name"] for r in db.query("SELECT name FROM topics WHERE course_id = ? ORDER BY ord", (course_id,))]

"""Syllabus / topic-map extraction (map-reduce over the whole course).

The topic map is the backbone for coverage-aware generation: exam papers
spread questions across units, quizzes target weak topics, and the planner
schedules by topic importance x student mastery.
"""
from __future__ import annotations

from .. import db
from ..llm import prompts as P
from ..llm.client import llm
from ..retrieval.index import indexes
from .common import get_list, tag_sources, to_importance, to_str_list

MAX_BATCHES = 8
WORDS_PER_BATCH = 2200


def build_topic_map(course_id: str, progress=lambda *a, **k: None) -> dict:
    idx = indexes.get(course_id)
    pool = [c for c in idx.chunks if c["doc_kind"] in ("material", "syllabus")]
    if not pool:
        raise ValueError("Upload some course material before building the topic map.")
    # Syllabus documents first: when present they define the official structure.
    pool.sort(key=lambda c: 0 if c["doc_kind"] == "syllabus" else 1)
    total_words = sum(min(c["words"], 120) for c in pool)
    if total_words > MAX_BATCHES * WORDS_PER_BATCH:
        keep = int(len(pool) * MAX_BATCHES * WORDS_PER_BATCH / total_words)
        syllabus = [c for c in pool if c["doc_kind"] == "syllabus"]
        pool = syllabus + idx.sample(max(1, keep - len(syllabus)), seed=7)

    batches: list[list[dict]] = []
    cur, words = [], 0
    for c in pool:
        cur.append(c)
        words += min(c["words"], 120)
        if words >= WORDS_PER_BATCH:
            batches.append(cur)
            cur, words = [], 0
    if cur:
        batches.append(cur)

    extracted: list[dict] = []
    for i, batch in enumerate(batches, start=1):
        progress(f"Reading material ({i}/{len(batches)})", i / (len(batches) + 1))
        data = llm.json(
            [
                {"role": "system", "content": P.TOPICS_BATCH_SYSTEM},
                {"role": "user", "content": P.format_sources(tag_sources(batch, max_words=120))},
            ],
            task="topics_batch",
            temperature=0.1,
        )
        extracted.extend(t for t in get_list(data, "topics") if isinstance(t, dict) and t.get("name"))

    progress("Consolidating syllabus map", 0.9)
    merged = llm.json(
        [
            {"role": "system", "content": P.TOPICS_MERGE_SYSTEM},
            {"role": "user", "content": P.dumps(extracted)},
        ],
        task="topics_merge",
        temperature=0.1,
    )
    units = [u for u in get_list(merged, "units") if isinstance(u, dict)]
    if not units or not any(get_list(u, "topics") for u in units):
        units = [{"name": "General", "topics": extracted}]

    rows, ord_, seen = [], 0, set()
    for unit in units:
        for t in get_list(unit, "topics"):
            if isinstance(t, str):
                t = {"name": t}
            name = str((t or {}).get("name", "")).strip()[:120] if isinstance(t, dict) else ""
            if not name or name.casefold() in seen:
                continue
            seen.add(name.casefold())
            rows.append({
                "id": db.new_id("top_"), "course_id": course_id, "unit": str(unit.get("name") or "General")[:120],
                "name": name, "description": str(t.get("description") or "")[:500],
                "weight": to_importance(t.get("importance")), "keywords": to_str_list(t.get("keywords"), 10),
                "prerequisites": to_str_list(t.get("prerequisites"), 6), "ord": ord_,
            })
            ord_ += 1
    if not rows:
        raise ValueError("The model returned no topics. Try building the topic map again.")
    db.execute("DELETE FROM topics WHERE course_id = ?", (course_id,))
    db.insert_many("topics", rows)
    return get_topic_map(course_id)


def get_topic_map(course_id: str) -> dict:
    rows = db.query("SELECT * FROM topics WHERE course_id = ? ORDER BY ord", (course_id,))
    mastery = {m["topic"]: m for m in db.query("SELECT * FROM mastery WHERE course_id = ?", (course_id,))}
    units: dict[str, list] = {}
    for r in rows:
        m = mastery.get(r["name"])
        r["mastery"] = round(m["score"], 3) if m else None
        r["attempts"] = m["attempts"] if m else 0
        units.setdefault(r["unit"], []).append(r)
    return {"units": [{"name": k, "topics": v} for k, v in units.items()], "count": len(rows)}


def topic_names(course_id: str) -> list[str]:
    return [r["name"] for r in db.query("SELECT name FROM topics WHERE course_id = ? ORDER BY ord", (course_id,))]

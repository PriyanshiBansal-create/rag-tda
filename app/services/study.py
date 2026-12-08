"""Study tools: summaries/cheat sheets, past-paper intelligence, and an exam-date study planner."""
from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict

from .. import db
from ..llm import prompts as P
from ..llm.client import llm
from ..retrieval.index import indexes
from .common import canonical_topic, gather_context, get_list, save_artifact, tag_sources, to_float, to_str_list
from .topics import topic_names

# ----------------------------------------------------------------- summaries


def summarize(course_id: str, kind: str = "summary", doc_ids: list[str] | None = None,
              topics: list[str] | None = None, progress=lambda *a, **k: None) -> dict:
    if kind not in P.SUMMARY_KINDS:
        raise ValueError(f"Unknown summary kind '{kind}'")
    idx = indexes.get(course_id)
    if topics:
        chunks = gather_context(course_id, topics=topics, doc_ids=doc_ids, n=12, per_topic=4)
    else:
        chunks = [c for c in idx.chunks if c["doc_kind"] in ("material", "syllabus")
                  and (not doc_ids or c["document_id"] in doc_ids)]
        if len(chunks) > 60:
            chunks = idx.sample(60, doc_ids=doc_ids, seed=1)
            order = {c["id"]: i for i, c in enumerate(idx.chunks)}
            chunks.sort(key=lambda c: order[c["id"]])
    if not chunks:
        raise ValueError("No material found for the selected scope.")
    sources = tag_sources(chunks, max_words=260)
    instructions = P.SUMMARY_KINDS[kind]

    groups, cur, words = [], [], 0
    for s in sources:
        cur.append(s)
        words += len(s["text"].split())
        if words > 2600:
            groups.append(cur)
            cur, words = [], 0
    if cur:
        groups.append(cur)

    partials = []
    for i, g in enumerate(groups, start=1):
        progress(f"Reading part {i}/{len(groups)}", i / (len(groups) + 1))
        partials.append(llm.chat(
            [{"role": "system", "content": P.SUMMARY_SYSTEM.format(instructions=instructions)},
             {"role": "user", "content": P.format_sources(g)}],
            task=f"summary:{kind}", temperature=0.2,
        ))
    if len(partials) == 1:
        text = partials[0]
    else:
        progress("Combining notes", 0.9)
        text = llm.chat(
            [{"role": "system", "content": P.SUMMARY_REDUCE_SYSTEM.format(instructions=instructions)},
             {"role": "user", "content": "\n\n=====\n\n".join(partials)}],
            task=f"summary_reduce:{kind}", temperature=0.2,
        )
    names = sorted({s["filename"] for s in sources})
    label = {"summary": "Revision notes", "cheatsheet": "Cheat sheet", "glossary": "Glossary"}[kind]
    scope = ", ".join(topics[:2]) if topics else (names[0] if len(names) == 1 else f"{len(names)} documents")
    return save_artifact(course_id, "summary", f"{label} · {scope}"[:90],
                         {"kind": kind, "markdown": text, "sources": sources})


# ----------------------------------------------------------------- past papers


def analyze_past_papers(course_id: str, progress=lambda *a, **k: None) -> dict:
    docs = db.query("SELECT * FROM documents WHERE course_id = ? AND kind = 'past_paper' AND status = 'ready' "
                    "ORDER BY created_at", (course_id,))
    if not docs:
        raise ValueError("Upload at least one past paper (choose type 'Past paper' when uploading).")
    known = topic_names(course_id)
    papers = []
    for i, d in enumerate(docs, start=1):
        progress(f"Reading {d['filename']} ({i}/{len(docs)})", 0.1 + 0.6 * i / len(docs))
        text = "\n".join(c["text"] for c in db.query(
            "SELECT text FROM chunks WHERE document_id = ? ORDER BY ord", (d["id"],)))
        data = llm.json(
            [{"role": "system", "content": P.PAST_PAPER_SYSTEM.replace("{topics}", "; ".join(known) or "(none yet)")},
             {"role": "user", "content": text[:14000]}],
            task="past_paper", temperature=0,
        )
        qs = []
        for q in get_list(data, "questions"):
            if isinstance(q, dict) and q.get("text"):
                marks = to_float(q.get("marks"), 0) or None
                qs.append({"number": str(q.get("number") or ""), "text": str(q["text"]), "marks": marks,
                           "topic": canonical_topic(q.get("topic"), known) or "Unclassified"})
        meta = data if isinstance(data, dict) else {}
        papers.append({"document_id": d["id"], "filename": d["filename"], "exam": str(meta.get("exam") or ""),
                       "year": str(meta.get("year") or ""), "questions": qs})

    freq, marks, presence = Counter(), Counter(), defaultdict(set)
    for p in papers:
        for q in p["questions"]:
            t = q.get("topic") or "Unclassified"
            freq[t] += 1
            marks[t] += q["marks"] or 0
            presence[t].add(p["document_id"])
    stats = [{"topic": t, "questions": n, "marks": marks[t],
              "papers_pct": round(100 * len(presence[t]) / len(papers), 1)} for t, n in freq.most_common()]
    weights = {t["name"]: t["weight"] for t in db.query("SELECT name, weight FROM topics WHERE course_id = ?", (course_id,))}
    never = sorted([t for t in known if t not in freq], key=lambda t: -weights.get(t, 0))

    progress("Predicting likely questions", 0.85)
    sample_qs = [f"[{p['year'] or p['filename']}] ({q.get('marks')} marks) {q['text']}"
                 for p in papers for q in p["questions"]][:60]
    pred = llm.json(
        [{"role": "system", "content": P.PREDICT_SYSTEM},
         {"role": "user", "content": P.dumps({"topic_statistics": stats[:30], "important_topics_never_asked": never[:10],
                                              "topic_importance": weights, "past_questions": sample_qs})}],
        task="predict", temperature=0.4,
    )
    predictions = [{"question": str(p.get("question") or ""), "topic": str(p.get("topic") or ""),
                    "marks": to_float(p.get("marks"), 0) or None, "reason": str(p.get("reason") or "")}
                   for p in get_list(pred, "predictions") if isinstance(p, dict) and p.get("question")]
    payload = {"papers": papers, "topic_stats": stats, "never_asked": never, "predictions": predictions,
               "advice": to_str_list(pred.get("advice") if isinstance(pred, dict) else [])}
    return save_artifact(course_id, "past_paper_analysis", f"Past-paper analysis · {len(papers)} paper(s)", payload)


# ----------------------------------------------------------------- planner

ACTIVITY_MINUTES = {"learn": 1.0, "practice": 0.35, "review": 0.2}


def study_plan(course_id: str, exam_date: str, hours_per_day: float = 2.0, start_date: str | None = None,
               topics: list[str] | None = None, exam_name: str = "Exam") -> dict:
    """Deterministic, explainable scheduler (no LLM needed).

    need(topic) = importance x (1 - mastery). Each topic gets a Learn session sized by need,
    then spaced follow-ups (practice quiz at +1 day, flashcard review at +3 days), and the final
    days are reserved for a mock paper and weak-topic revision.
    """
    try:
        today = dt.date.fromisoformat(start_date) if start_date else dt.date.today()
        exam = dt.date.fromisoformat(exam_date)
    except ValueError:
        raise ValueError("Dates must be in YYYY-MM-DD format, e.g. 2027-01-20.") from None
    days = (exam - today).days
    if days < 1:
        raise ValueError("The exam date must be after the start date.")
    cap = max(30, int(hours_per_day * 60))
    rows = db.query("SELECT * FROM topics WHERE course_id = ? ORDER BY ord", (course_id,))
    if topics:
        rows = [r for r in rows if r["name"] in set(topics)] or rows
    if not rows:
        raise ValueError("Build the topic map first (Topics tab) so the planner knows what to schedule.")
    mastery = {m["topic"]: m["score"] for m in db.query("SELECT * FROM mastery WHERE course_id = ?", (course_id,))}

    if days == 1:  # exam tomorrow: one focused revision day, no new material
        return _cram_plan(course_id, today, exam_date, exam_name, cap, rows, mastery)
    reserve = 1 if days <= 4 else 2  # final days: mock exam + revision
    study_days = max(1, days - reserve)
    needs = {r["name"]: r["weight"] * (1 - mastery.get(r["name"], 0.35)) + 0.2 for r in rows}
    budget = study_days * cap
    total_need = sum(needs.values())
    # Learn time ~60% of budget; the remainder goes to spaced practice/review.
    learn_minutes = {t: max(20, int(0.6 * budget * n / total_need / 5) * 5) for t, n in needs.items()}

    calendar: dict[int, list[dict]] = defaultdict(list)
    load = defaultdict(int)

    def place(day: int, item: dict) -> None:
        d = day
        while d < study_days - 1 and load[d] + item["minutes"] > cap:
            d += 1
        calendar[d].append(item)
        load[d] += item["minutes"]

    day = 0
    for r in rows:  # teaching order respects prerequisites
        t, m = r["name"], learn_minutes[r["name"]]
        while load[day] >= cap and day < study_days - 1:
            day += 1
        place(day, {"topic": t, "activity": "Learn", "minutes": m,
                    "detail": "Read the material, then ask the tutor to explain anything unclear."})
        place(min(day + 1, study_days - 1), {"topic": t, "activity": "Practice quiz", "minutes": max(10, int(m * 0.35)),
                                              "detail": "Generate 5-10 MCQs on this topic and review every mistake."})
        place(min(day + 3, study_days - 1), {"topic": t, "activity": "Flashcard review", "minutes": max(10, int(m * 0.2)),
                                              "detail": "Spaced-repetition review (due cards)."})
    weakest = sorted(needs, key=lambda t: -needs[t])[:5]
    mock = {"topic": "All topics", "activity": "Mock exam", "minutes": min(cap, 180),
            "detail": f"Generate a full {exam_name} paper and attempt it under timed conditions; grade long answers with the evaluator."}
    revise = [{"topic": t, "activity": "Revise weak topic", "minutes": max(15, cap // 6),
               "detail": "Cheat sheet, then one exam-style answer graded by the evaluator."} for t in weakest]
    if reserve == 2:
        calendar[study_days].append(mock)
        calendar[study_days + 1].extend(revise)
    else:
        mock["minutes"] = min(cap // 2, 90)
        calendar[study_days].extend([mock] + revise[:3])

    plan_days = []
    for d in range(days):
        date = today + dt.timedelta(days=d)
        items = calendar.get(d, [])
        plan_days.append({"date": date.isoformat(), "weekday": date.strftime("%a"), "sessions": items,
                          "minutes": sum(i["minutes"] for i in items)})
    overflow = sum(max(0, load[d] - cap) for d in load)
    payload = {"exam_date": exam_date, "exam_name": exam_name, "hours_per_day": hours_per_day, "days": plan_days,
               "priority_topics": weakest,
               "warning": (f"Your available time is short by about {overflow // 60}h {overflow % 60}m; consider more "
                           "hours per day or narrowing topics.") if overflow > 0 else ""}
    return save_artifact(course_id, "plan", f"Study plan → {exam_name} on {exam_date}", payload)


def _cram_plan(course_id, today, exam_date, exam_name, cap, rows, mastery) -> dict:
    need = sorted(rows, key=lambda r: -r["weight"] * (1 - mastery.get(r["name"], 0.35)))
    mock_minutes = min(90, cap // 2)
    sessions = [{"topic": "All topics", "activity": "Mock exam", "minutes": mock_minutes,
                 "detail": f"Attempt a short {exam_name} paper under timed conditions."}]
    left = cap - mock_minutes
    for r in need:
        if left < 15:
            break
        m = min(30, left)
        sessions.append({"topic": r["name"], "activity": "Revise weak topic", "minutes": m,
                         "detail": "Cheat sheet, then flashcards for this topic."})
        left -= m
    day = {"date": today.isoformat(), "weekday": today.strftime("%a"), "sessions": sessions,
           "minutes": sum(x["minutes"] for x in sessions)}
    payload = {"exam_date": exam_date, "exam_name": exam_name, "hours_per_day": cap / 60, "days": [day],
               "priority_topics": [r["name"] for r in need[:5]],
               "warning": "Only one day left: the plan focuses on revision and practice, not new material."}
    return save_artifact(course_id, "plan", f"Study plan → {exam_name} on {exam_date}", payload)

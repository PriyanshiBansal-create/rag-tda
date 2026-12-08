"""Learner model: quiz attempts -> per-topic mastery; flashcards with SM-2 spaced repetition."""
from __future__ import annotations

from .. import db
from ..llm import prompts as P
from ..llm.client import llm
from .common import (canonical_topic, gather_context, get_list, resolve_tags, save_artifact, tag_sources,
                     to_float, to_str_list, topic_names_for)

DAY = 86400.0

# ----------------------------------------------------------------- mastery

# Asymmetric update: a correct HARD answer is strong evidence of mastery; a wrong
# EASY answer is strong evidence of a gap.
ALPHA_CORRECT = {"easy": 0.15, "medium": 0.25, "hard": 0.35}
ALPHA_WRONG = {"easy": 0.35, "medium": 0.25, "hard": 0.15}


def update_mastery(course_id: str, topic: str, correct: bool, difficulty: str = "medium") -> float:
    topic = topic or "General"
    row = db.query_one("SELECT * FROM mastery WHERE course_id = ? AND topic = ?", (course_id, topic))
    score = row["score"] if row else 0.5
    alpha = (ALPHA_CORRECT if correct else ALPHA_WRONG).get(difficulty, 0.25)
    score = score + alpha * ((1.0 if correct else 0.0) - score)
    if row:
        db.execute(
            "UPDATE mastery SET score = ?, attempts = attempts + 1, correct = correct + ?, updated_at = ? "
            "WHERE course_id = ? AND topic = ?",
            (score, int(correct), db.now(), course_id, topic),
        )
    else:
        db.insert("mastery", {"course_id": course_id, "topic": topic, "score": score, "attempts": 1,
                              "correct": int(correct), "updated_at": db.now()})
    return score


def record_quiz(course_id: str, artifact_id: str, answers: list[dict]) -> dict:
    """answers: [{question_id, chosen_index, time_ms}] -> graded result + mastery deltas."""
    art = db.query_one("SELECT * FROM artifacts WHERE id = ? AND course_id = ?", (artifact_id, course_id))
    if not art:
        raise ValueError("Quiz not found")
    qs = {q["id"]: q for q in art["payload"]["questions"]}
    results, correct_n = [], 0
    topic_before = {m["topic"]: m["score"] for m in db.query("SELECT * FROM mastery WHERE course_id = ?", (course_id,))}
    for a in answers:
        q = qs.get(a.get("question_id"))
        if not q:
            continue
        chosen = a.get("chosen_index")
        ok = chosen is not None and int(chosen) == q["answer_index"]
        correct_n += ok
        db.insert("quiz_attempts", {
            "id": db.new_id("att_"), "course_id": course_id, "artifact_id": artifact_id, "question_id": q["id"],
            "topic": q.get("topic", ""), "difficulty": q.get("difficulty", ""), "correct": int(ok),
            "chosen": "" if chosen is None else str(chosen), "time_ms": int(a.get("time_ms") or 0),
            "created_at": db.now(),
        })
        update_mastery(course_id, q.get("topic", ""), ok, q.get("difficulty", "medium"))
        results.append({"question_id": q["id"], "correct": ok, "answer_index": q["answer_index"]})
    after = {m["topic"]: m["score"] for m in db.query("SELECT * FROM mastery WHERE course_id = ?", (course_id,))}
    deltas = {t: round(after[t] - topic_before.get(t, 0.5), 3) for t in after
              if t in {qs[r["question_id"]].get("topic") or "General" for r in results}}
    return {"score": correct_n, "total": len(results), "results": results, "mastery_change": deltas}


def dashboard(course_id: str) -> dict:
    mastery = db.query("SELECT * FROM mastery WHERE course_id = ? ORDER BY score ASC", (course_id,))
    attempts = db.query(
        "SELECT date(created_at, 'unixepoch') AS day, COUNT(*) AS n, SUM(correct) AS c FROM quiz_attempts "
        "WHERE course_id = ? GROUP BY day ORDER BY day", (course_id,))
    topics = db.query("SELECT name, unit, weight FROM topics WHERE course_id = ? ORDER BY ord", (course_id,))
    seen = {m["topic"] for m in mastery}
    due = db.query_one("SELECT COUNT(*) AS n FROM flashcards WHERE course_id = ? AND due_at <= ?",
                       (course_id, db.now()))
    totals = db.query_one("SELECT COUNT(*) AS n, COALESCE(SUM(correct),0) AS c FROM quiz_attempts WHERE course_id = ?",
                          (course_id,))
    weight = {t["name"]: t["weight"] for t in topics}
    # Priority = importance x knowledge gap: what to study next.
    priorities = sorted(
        [{"topic": m["topic"], "mastery": round(m["score"], 3), "importance": weight.get(m["topic"], 3),
          "priority": round(weight.get(m["topic"], 3) * (1 - m["score"]), 3)} for m in mastery],
        key=lambda x: -x["priority"])
    return {
        "mastery": [{"topic": m["topic"], "score": round(m["score"], 3), "attempts": m["attempts"],
                     "accuracy": round(m["correct"] / m["attempts"], 3) if m["attempts"] else None} for m in mastery],
        "untested_topics": [t["name"] for t in topics if t["name"] not in seen],
        "activity": attempts,
        "cards_due": due["n"] if due else 0,
        "total_attempts": totals["n"] if totals else 0,
        "overall_accuracy": round(totals["c"] / totals["n"], 3) if totals and totals["n"] else None,
        "study_next": priorities[:5],
    }


# ----------------------------------------------------------------- flashcards (SM-2)

def generate_flashcards(course_id: str, n: int = 20, topics: list[str] | None = None,
                        doc_ids: list[str] | None = None, query: str | None = None,
                        progress=lambda *a, **k: None) -> dict:
    n = max(4, min(int(n), 60))
    chunks = gather_context(course_id, topics=topics, doc_ids=doc_ids, query=query, n=min(20, n))
    if not chunks:
        raise ValueError("No course material found for the selected scope.")
    sources = tag_sources(chunks, max_words=220)
    progress("Writing flashcards", 0.3)
    data = llm.json(
        [{"role": "system", "content": P.FLASHCARD_SYSTEM},
         {"role": "user", "content": f"Create {n} flashcards." + (f" Focus: {', '.join(topics)}." if topics else "")
          + f"\n\nCourse sources:\n\n{P.format_sources(sources)}"}],
        task="flashcards", temperature=0.4,
    )
    known = topic_names_for(course_id)
    cards = [c for c in get_list(data, "cards") if isinstance(c, dict) and c.get("front") and c.get("back")][:n]
    if not cards:
        raise ValueError("The model returned no usable flashcards. Try again or narrow the scope.")
    title = f"Flashcards · {', '.join(topics[:2]) if topics else (query or 'All material')}"[:80]
    art = save_artifact(course_id, "flashcard_deck", title, {"count": len(cards)})
    now = db.now()
    rows = []
    for c in cards:
        cites = resolve_tags([c.get("source")], sources)
        rows.append({"id": db.new_id("card_"), "course_id": course_id, "deck_id": art["id"],
                     "front": str(c["front"]), "back": str(c["back"]),
                     "topic": canonical_topic(c.get("topic"), known),
                     "source": cites[0] if cites else {}, "ease": 2.5, "interval_days": 0.0,
                     "repetitions": 0, "due_at": now, "last_reviewed": None})
    db.insert_many("flashcards", rows)
    art["payload"] = {"count": len(rows)}
    return art


def sm2(ease: float, interval: float, reps: int, grade: int) -> tuple[float, float, int]:
    """SuperMemo-2. grade: 0-5 (UI uses 1=Again, 3=Hard, 4=Good, 5=Easy)."""
    grade = max(0, min(5, int(grade)))
    if grade < 3:
        return max(1.3, ease - 0.2), 10 / 1440, 0  # relearn in ~10 minutes
    if reps == 0:
        interval = 1.0
    elif reps == 1:
        interval = 6.0
    else:
        interval = interval * ease
    if grade == 3:
        interval *= 0.8
    ease = max(1.3, ease + (0.1 - (5 - grade) * (0.08 + (5 - grade) * 0.02)))
    return ease, interval, reps + 1


def review_card(course_id: str, card_id: str, grade: int) -> dict:
    card = db.query_one("SELECT * FROM flashcards WHERE id = ? AND course_id = ?", (card_id, course_id))
    if not card:
        raise ValueError("Card not found")
    ease, interval, reps = sm2(card["ease"], card["interval_days"], card["repetitions"], grade)
    due = db.now() + interval * DAY
    db.update("flashcards", card_id, {"ease": ease, "interval_days": interval, "repetitions": reps,
                                      "due_at": due, "last_reviewed": db.now()})
    if card["topic"]:
        update_mastery(course_id, card["topic"], grade >= 4, "easy")
    return {"id": card_id, "ease": round(ease, 2), "interval_days": round(interval, 3), "due_at": due}


def due_cards(course_id: str, deck_id: str | None = None, limit: int = 50) -> list[dict]:
    sql = "SELECT * FROM flashcards WHERE course_id = ? AND due_at <= ?"
    params: list = [course_id, db.now()]
    if deck_id:
        sql += " AND deck_id = ?"
        params.append(deck_id)
    return db.query(sql + " ORDER BY due_at LIMIT ?", params + [limit])


def deck_cards(course_id: str, deck_id: str) -> list[dict]:
    return db.query("SELECT * FROM flashcards WHERE course_id = ? AND deck_id = ? ORDER BY rowid", (course_id, deck_id))


# ----------------------------------------------------------------- answer evaluation

def evaluate_answer(course_id: str, question: str, answer: str, max_marks: float = 5,
                    rubric: list | str | None = None) -> dict:
    if not answer.strip():
        raise ValueError("Write an answer to evaluate.")
    chunks = gather_context(course_id, query=question, n=6)
    sources = tag_sources(chunks, max_words=220)
    if isinstance(rubric, list):
        rubric_txt = "\n".join(f"- {r.get('point')} ({r.get('marks')} marks)" for r in rubric if isinstance(r, dict))
    else:
        rubric_txt = rubric or "(none: derive a fair scheme from the sources and the marks)"
    data = llm.json(
        [{"role": "system", "content": P.EVAL_SYSTEM},
         {"role": "user", "content": P.EVAL_USER.format(max_marks=max_marks, question=question, rubric=rubric_txt,
                                                        sources=P.format_sources(sources), answer=answer)}],
        task="evaluate", temperature=0.1,
    )
    if not isinstance(data, dict):
        raise ValueError("The model returned an unexpected format. Try again.")
    rubric_rows = []
    for r in get_list(data, "rubric"):
        if isinstance(r, dict):
            rubric_rows.append({"criterion": str(r.get("criterion") or ""), "awarded": to_float(r.get("awarded")),
                                "max": to_float(r.get("max")), "comment": str(r.get("comment") or "")})
    data["rubric"] = rubric_rows
    for key in ("strengths", "missing_points", "misconceptions", "next_steps"):
        data[key] = to_str_list(data.get(key))
    data["verdict"] = str(data.get("verdict") or "")
    data["improved_answer"] = str(data.get("improved_answer") or "")
    data["score"] = max(0.0, min(float(max_marks), round(to_float(data.get("score")) * 2) / 2))
    data["max_marks"] = max_marks
    data["sources"] = sources
    db.insert("evaluations", {"id": db.new_id("ev_"), "course_id": course_id, "question": question,
                              "max_marks": max_marks, "student_answer": answer, "result": data,
                              "created_at": db.now()})
    return data

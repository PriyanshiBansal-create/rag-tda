"""Blueprint-driven question-paper generation (Mid-Semester, End-Semester, class tests).

A paper is generated the way a good examiner sets one:
1. Blueprint: sections x (count, marks, Bloom levels, choice pattern).
2. Topic allocation: questions are spread over the syllabus in proportion to
   topic importance (largest-remainder apportionment), with heavier sections
   going to more important topics and no topic repeated within a section.
3. Per-section generation with targeted retrieval for each slot's topic.
4. Validation: marks/marking-scheme sums repaired, citations resolved.
5. A quality report: Bloom/CO/topic/difficulty distribution of marks.
"""
from __future__ import annotations

import copy
import math
from collections import Counter

from .. import db
from ..llm import prompts as P
from ..llm.client import llm
from .common import (batched, gather_context, get_list, resolve_tags, save_artifact, tag_sources, to_bloom,
                     to_float)
from .topics import build_topic_map

BLOOM = ["Remember", "Understand", "Apply", "Analyze", "Evaluate", "Create"]

PRESETS: dict[str, dict] = {
    "mid": {
        "exam_name": "Mid-Semester Examination",
        "duration": "1 hour 30 minutes",
        "instructions": ["Answer all questions.", "Draw neat diagrams wherever necessary.",
                         "Assume suitable data if missing and state assumptions clearly."],
        "sections": [
            {"name": "Section A", "title": "Short answer questions", "count": 5, "marks": 2,
             "bloom": ["Remember", "Understand"], "choice": "none", "type": "short"},
            {"name": "Section B", "title": "Descriptive / problem questions", "count": 4, "marks": 5,
             "bloom": ["Understand", "Apply", "Analyze"], "choice": "none", "type": "long"},
        ],
    },
    "end": {
        "exam_name": "End-Semester Examination",
        "duration": "3 hours",
        "instructions": ["Answer all questions from Part A.",
                         "Part B: answer either (a) or (b) of each question.",
                         "Part C: answer all questions.", "Draw neat diagrams wherever necessary."],
        "sections": [
            {"name": "Part A", "title": "Short answer questions", "count": 10, "marks": 2,
             "bloom": ["Remember", "Understand"], "choice": "none", "type": "short"},
            {"name": "Part B", "title": "Descriptive questions (internal choice)", "count": 5, "marks": 10,
             "bloom": ["Understand", "Apply", "Analyze"], "choice": "either_or", "type": "long"},
            {"name": "Part C", "title": "Analytical / design questions", "count": 2, "marks": 15,
             "bloom": ["Analyze", "Evaluate", "Create"], "choice": "none", "type": "long"},
        ],
    },
    "quiz": {
        "exam_name": "Class Test",
        "duration": "45 minutes",
        "instructions": ["Answer all questions."],
        "sections": [
            {"name": "Section A", "title": "Short answer questions", "count": 5, "marks": 2,
             "bloom": ["Remember", "Understand", "Apply"], "choice": "none", "type": "short"},
            {"name": "Section B", "title": "Problem", "count": 2, "marks": 5,
             "bloom": ["Apply", "Analyze"], "choice": "none", "type": "long"},
        ],
    },
}

SECTION_INSTRUCTIONS = {
    "short": "Short-answer questions: each answerable in 2-6 lines; precise and examinable.",
    "long": "Descriptive/problem questions; may be split into sub-parts (a), (b) whose marks sum to the total.",
    "numerical": "Numerical / problem-solving questions with concrete values; the answer key must show working.",
    "mixed": "A balanced mix of conceptual and problem-solving questions.",
}


def preset(kind: str) -> dict:
    return copy.deepcopy(PRESETS.get(kind, PRESETS["mid"]))


def total_marks(blueprint: dict) -> float:
    return sum(s["count"] * s["marks"] for s in blueprint["sections"])


# ----------------------------------------------------------------- allocation

def apportion(topics: list[dict], slots: int) -> list[str]:
    """Largest-remainder apportionment of slots to topics by weight (every topic once if possible)."""
    if not topics:
        return [""] * slots
    topics = sorted(topics, key=lambda t: -t["weight"])
    if slots <= len(topics):
        return [t["name"] for t in topics[:slots]]
    base = {t["name"]: 1 for t in topics}
    rest = slots - len(topics)
    total_w = sum(t["weight"] for t in topics) or 1
    quotas = {t["name"]: rest * t["weight"] / total_w for t in topics}
    for name, q in quotas.items():
        base[name] += math.floor(q)
    left = slots - sum(base.values())
    for name, _ in sorted(quotas.items(), key=lambda kv: -(kv[1] - math.floor(kv[1])))[:left]:
        base[name] += 1
    weight = {t["name"]: t["weight"] for t in topics}
    tickets = [n for n, c in base.items() for _ in range(c)]
    return sorted(tickets, key=lambda n: -weight[n])


def plan_slots(blueprint: dict, topics: list[dict], difficulty_mix: dict[str, float]) -> list[dict]:
    """Assign (topic, bloom, difficulty) to every printed question slot."""
    sections = blueprint["sections"]
    n_slots = [s["count"] * (2 if s.get("choice") == "either_or" else 1) for s in sections]
    tickets = apportion(topics, sum(n_slots))
    # Heaviest sections pick first so major topics get the high-mark questions.
    order = sorted(range(len(sections)), key=lambda i: -sections[i]["marks"])
    pool = list(tickets)
    by_section: dict[int, list[str]] = {}
    for si in order:
        picked: list[str] = []
        for _ in range(n_slots[si]):
            choice = next((t for t in pool if t not in picked), pool[0] if pool else "")
            if pool:
                pool.remove(choice)
            picked.append(choice)
        by_section[si] = picked

    diffs = _difficulty_sequence(sum(n_slots), difficulty_mix)
    slots, number, d = [], 0, 0
    for si, sec in enumerate(sections):
        levels = sec.get("bloom") or ["Understand"]
        for j, topic in enumerate(by_section[si]):
            either = sec.get("choice") == "either_or"
            if not either or j % 2 == 0:
                number += 1
            slots.append({
                "slot": len(slots) + 1, "section": si, "number": number,
                "alt": ("a" if j % 2 == 0 else "b") if either else "",
                "topic": topic, "bloom": levels[(j // (2 if either else 1)) % len(levels)],
                "marks": sec["marks"], "difficulty": diffs[d],
            })
            d += 1
    return slots


def _difficulty_sequence(n: int, mix: dict[str, float]) -> list[str]:
    mix = {k: v for k, v in (mix or {"easy": 0.3, "medium": 0.5, "hard": 0.2}).items() if v > 0}
    total = sum(mix.values()) or 1
    counts = {k: int(n * v / total) for k, v in mix.items()}
    for k in sorted(mix, key=lambda k: -mix[k]):
        if sum(counts.values()) >= n:
            break
        counts[k] += 1
    seq = [k for k in ("easy", "medium", "hard") for _ in range(counts.get(k, 0))]
    return (seq + ["medium"] * n)[:n]


# ----------------------------------------------------------------- generation

def generate_exam(course_id: str, blueprint: dict, topics: list[str] | None = None,
                  doc_ids: list[str] | None = None, difficulty_mix: dict | None = None,
                  extra_instructions: str = "", progress=lambda *a, **k: None) -> dict:
    course = db.query_one("SELECT * FROM courses WHERE id = ?", (course_id,)) or {}
    topic_rows = db.query("SELECT * FROM topics WHERE course_id = ? ORDER BY ord", (course_id,))
    if not topic_rows:
        progress("Building the course topic map first", 0.05)
        build_topic_map(course_id, progress=lambda m, f=None: progress(m, 0.05 + 0.15 * (f or 0)))
        topic_rows = db.query("SELECT * FROM topics WHERE course_id = ? ORDER BY ord", (course_id,))
    if topics:
        chosen = [t for t in topic_rows if t["name"] in set(topics)] or topic_rows
    else:
        chosen = topic_rows

    slots = plan_slots(blueprint, chosen, difficulty_mix or {})
    outcomes = course.get("outcomes") or []
    out_text = "; ".join(f"CO{i + 1}: {o}" for i, o in enumerate(outcomes)) or "(none provided — leave co empty)"
    sections_out = []
    n_sections = len(blueprint["sections"])
    for si, sec in enumerate(blueprint["sections"]):
        sec_slots = [s for s in slots if s["section"] == si]
        produced: list[dict] = []
        for part in batched(sec_slots, 6):
            progress(f"Writing {sec['name']} ({si + 1}/{n_sections})", 0.2 + 0.75 * si / n_sections)
            chunks = gather_context(course_id, topics=[s["topic"] for s in part if s["topic"]] or None,
                                    doc_ids=doc_ids, n=max(4, len(part) * 2), per_topic=2)
            sources = tag_sources(chunks, max_words=200)
            system = P.EXAM_SECTION_SYSTEM.format(
                exam_name=blueprint.get("exam_name", "Examination"),
                course=f"{course.get('code', '')} {course.get('name', '')}".strip(),
                section_instructions=SECTION_INSTRUCTIONS.get(sec.get("type", "mixed"), SECTION_INSTRUCTIONS["mixed"]),
                extra=(f"Additional examiner instructions: {extra_instructions}" if extra_instructions else ""),
            )
            slot_lines = "\n".join(
                f"- slot {s['slot']}: {s['marks']} marks · Bloom: {s['bloom']} · difficulty: {s['difficulty']}"
                f" · topic: {s['topic'] or 'any topic from the sources'}" for s in part
            )
            data = llm.json(
                [{"role": "system", "content": system},
                 {"role": "user", "content": P.EXAM_SECTION_USER.format(
                     outcomes=out_text, slots=slot_lines, sources=P.format_sources(sources))}],
                task="exam_section", temperature=0.5,
            )
            produced.extend(_merge_slots(part, get_list(data, "questions"), sources))
        sections_out.append({**{k: sec[k] for k in sec}, "questions": produced})

    paper = {
        "course": {"name": course.get("name", ""), "code": course.get("code", "")},
        "exam_name": blueprint.get("exam_name", "Examination"),
        "duration": blueprint.get("duration", ""),
        "instructions": blueprint.get("instructions", []),
        "total_marks": total_marks(blueprint),
        "sections": sections_out,
        "blueprint": blueprint,
    }
    paper["report"] = quality_report(paper)
    title = f"{paper['exam_name']} · {paper['total_marks']:g} marks"
    return save_artifact(course_id, "exam", title, paper)


def _merge_slots(slots: list[dict], generated: list, sources: list[dict]) -> list[dict]:
    """Pair generated questions with planned slots.

    Models are asked to echo slot ids but often renumber them 1..n: questions whose slot id
    matches are placed first, the rest fill the remaining slots in order.
    """
    items = [q for q in generated if isinstance(q, dict) and str(q.get("text") or q.get("question") or "").strip()]
    wanted = {s["slot"] for s in slots}
    by_slot: dict[int, dict] = {}
    leftovers: list[dict] = []
    for q in items:
        n = int(to_float(q.get("slot"), -1))
        if n in wanted and n not in by_slot:
            by_slot[n] = q
        else:
            leftovers.append(q)
    out = []
    for s in slots:
        q = by_slot.get(s["slot"]) or (leftovers.pop(0) if leftovers else None)
        if q is None:
            continue
        marks = s["marks"]
        subs = [{"label": str(p.get("label") or chr(97 + i)), "text": str(p.get("text")), "marks": to_float(p.get("marks"))}
                for i, p in enumerate(get_list(q, "sub_parts")) if isinstance(p, dict) and p.get("text")]
        if subs:
            _rescale(subs, "marks", marks)
        scheme = [{"point": str(m.get("point")), "marks": to_float(m.get("marks"))}
                  for m in get_list(q, "marking_scheme") if isinstance(m, dict) and m.get("point")]
        if scheme:
            _rescale(scheme, "marks", marks)
        diff = str(q.get("difficulty") or s["difficulty"]).lower()
        out.append({
            "number": s["number"], "alt": s["alt"], "text": str(q.get("text") or q.get("question")).strip(),
            "marks": marks, "bloom": to_bloom(q.get("bloom"), s["bloom"]),
            # the planned topic is canonical (it comes from the topic map); fall back to the model's label
            "topic": s["topic"] or str(q.get("topic") or ""),
            "co": str(q.get("co") or ""), "difficulty": diff if diff in ("easy", "medium", "hard") else s["difficulty"],
            "sub_parts": subs, "answer_key": str(q.get("answer_key") or ""), "marking_scheme": scheme,
            "citations": resolve_tags(q.get("sources"), sources),
        })
    return out


def _rescale(items: list[dict], key: str, target: float) -> None:
    """Make item[key] values sum exactly to target (rounded to 0.5)."""
    vals = [max(0.0, to_float(it.get(key))) for it in items]
    total = sum(vals)
    if total <= 0:
        vals = [target / len(items)] * len(items)
        total = target
    scaled = [round(v * target / total * 2) / 2 for v in vals]
    scaled[-1] = round((target - sum(scaled[:-1])) * 2) / 2
    for it, v in zip(items, scaled):
        it[key] = v


def quality_report(paper: dict) -> dict:
    bloom, diff, topics, cos = Counter(), Counter(), Counter(), Counter()
    answered_total = 0.0
    for sec in paper["sections"]:
        for q in sec["questions"]:
            if q.get("alt") == "b":
                continue  # only count one side of an either/or pair
            m = q["marks"]
            answered_total += m
            bloom[q["bloom"]] += m
            diff[q["difficulty"]] += m
            topics[q["topic"] or "Unspecified"] += m
            if q.get("co"):
                cos[q["co"]] += m
    pct = lambda c: {k: round(100 * v / (answered_total or 1), 1) for k, v in c.most_common()}
    higher = sum(v for k, v in bloom.items() if k in ("Apply", "Analyze", "Evaluate", "Create"))
    warnings = []
    if answered_total and higher / answered_total < 0.3:
        warnings.append("Less than 30% of marks test higher-order thinking (Apply and above).")
    if topics and max(topics.values()) / (answered_total or 1) > 0.35:
        warnings.append(f"Topic '{topics.most_common(1)[0][0]}' carries over 35% of the marks.")
    return {"bloom_pct": pct(bloom), "difficulty_pct": pct(diff), "topic_marks": dict(topics.most_common()),
            "co_pct": pct(cos), "higher_order_pct": round(100 * higher / (answered_total or 1), 1),
            "warnings": warnings, "counted_marks": answered_total}


def regenerate_question(course_id: str, artifact_id: str, section_index: int, question_index: int,
                        instruction: str = "") -> dict:
    """Replace one question in a saved paper (examiner-in-the-loop editing)."""
    art = db.query_one("SELECT * FROM artifacts WHERE id = ? AND course_id = ?", (artifact_id, course_id))
    if not art:
        raise ValueError("Paper not found")
    paper = art["payload"]
    sec = paper["sections"][section_index]
    old = sec["questions"][question_index]
    slot = {"slot": 1, "section": section_index, "number": old["number"], "alt": old.get("alt", ""),
            "topic": old.get("topic", ""), "bloom": old["bloom"], "marks": old["marks"], "difficulty": old["difficulty"]}
    chunks = gather_context(course_id, topics=[slot["topic"]] if slot["topic"] else None, n=4, per_topic=4)
    sources = tag_sources(chunks, max_words=200)
    others = [q["text"] for s in paper["sections"] for q in s["questions"] if q is not old]
    system = P.EXAM_SECTION_SYSTEM.format(
        exam_name=paper["exam_name"], course=f"{paper['course']['code']} {paper['course']['name']}".strip(),
        section_instructions=SECTION_INSTRUCTIONS.get(sec.get("type", "mixed"), SECTION_INSTRUCTIONS["mixed"]),
        extra=("Write a DIFFERENT question from the one being replaced: " + old["text"][:300]
               + ("\nExaminer request: " + instruction if instruction else "")
               + "\nDo not duplicate any of these existing questions: " + " | ".join(o[:120] for o in others[:20])),
    )
    data = llm.json(
        [{"role": "system", "content": system},
         {"role": "user", "content": P.EXAM_SECTION_USER.format(
             outcomes="(keep the same CO if applicable: " + (old.get("co") or "none") + ")",
             slots=f"- slot 1: {slot['marks']} marks · Bloom: {slot['bloom']} · difficulty: {slot['difficulty']} · topic: {slot['topic']}",
             sources=P.format_sources(sources))}],
        task="exam_section", temperature=0.8,
    )
    new = _merge_slots([slot], get_list(data, "questions"), sources)
    if not new:
        raise ValueError("The model did not produce a replacement question; try again.")
    sec["questions"][question_index] = new[0]
    paper["report"] = quality_report(paper)
    db.update("artifacts", artifact_id, {"payload": paper})
    return new[0]

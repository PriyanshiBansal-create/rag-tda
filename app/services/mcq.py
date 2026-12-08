"""Self-verifying MCQ generation.

1. Gather diverse context (topics / documents / query / weak areas).
2. Generate in batches (smaller batches = better quality per question).
3. Verify every question in a separate pass against the sources; fix or drop
   ones that are ambiguous or wrongly keyed.
4. Shuffle options in code — LLMs strongly over-place the answer in option B/C,
   which students learn to exploit.
"""
from __future__ import annotations

import random
import re

from .. import db
from ..llm import prompts as P
from ..llm.client import llm
from .common import (batched, canonical_topic, gather_context, get_list, resolve_tags, save_artifact,
                     tag_sources, to_bloom, to_float, topic_names_for)

BATCH = 5


def weak_topics(course_id: str, limit: int = 5) -> list[str]:
    rows = db.query(
        "SELECT topic FROM mastery WHERE course_id = ? AND attempts >= 1 ORDER BY score ASC LIMIT ?",
        (course_id, limit),
    )
    return [r["topic"] for r in rows]


_LETTER_PREFIX = re.compile(r"^\s*(?:\(?[A-Da-d][).:]|[A-Da-d]\s*[-–]|option\s+[A-Da-d][:.)]?)\s+")


def _answer_index(q: dict, options: list[str]) -> int:
    """Accept 2, "2", "B", "b)", "Option B", or the answer text itself."""
    for key in ("answer_index", "correct_index", "answer", "correct_answer", "correct_option", "correct"):
        if key not in q or q[key] is None or isinstance(q[key], bool):
            continue
        v = q[key]
        if isinstance(v, (int, float)):
            return int(v)
        txt = str(v).strip()
        if txt.isdigit():
            return int(txt)
        m = re.fullmatch(r"(?:option\s*)?\(?([A-Da-d])\)?[.):]?", txt, re.I)
        if m:
            return "abcd".index(m.group(1).lower())
        stripped = _LETTER_PREFIX.sub("", txt).strip().lower()
        for i, o in enumerate(options):
            if o.lower() == stripped:
                return i
    return -1


def _normalise(q: dict, known_topics: list[str]) -> dict | None:
    raw = [str(o).strip() for o in get_list(q, "options")][:4]
    if len(raw) != 4:
        return None
    # Strip "A) ", "b. " style prefixes only when every option has one (avoids eating real text).
    opts = [_LETTER_PREFIX.sub("", o).strip() for o in raw] if all(_LETTER_PREFIX.match(o) for o in raw) else raw
    ans = _answer_index(q, opts)
    if not (0 <= ans < 4) or len({o.lower() for o in opts}) != 4 or not all(opts):
        return None
    if any(o.lower().strip(". ") in ("all of the above", "none of the above") for o in opts):
        return None
    question = str(q.get("question") or q.get("text") or "").strip()
    if not question:
        return None
    diff = str(q.get("difficulty") or "medium").strip().lower()
    return {"question": question, "options": opts, "answer_index": ans,
            "explanation": str(q.get("explanation") or "").strip(),
            "topic": canonical_topic(q.get("topic"), known_topics) or "General",
            "difficulty": diff if diff in ("easy", "medium", "hard") else "medium",
            "bloom": to_bloom(q.get("bloom")), "sources": q.get("sources")}


def generate_mcqs(course_id: str, n: int = 10, difficulty: str = "mixed", topics: list[str] | None = None,
                  doc_ids: list[str] | None = None, query: str | None = None, adaptive: bool = False,
                  verify: bool = True, title: str | None = None, progress=lambda *a, **k: None) -> dict:
    n = max(1, min(int(n), 50))
    if adaptive:
        weak = weak_topics(course_id)
        topics = list(dict.fromkeys((weak or []) + (topics or []))) or None
    chunks = gather_context(course_id, topics=topics, doc_ids=doc_ids, query=query,
                            n=min(24, max(6, n + 2)), seed=random.randint(0, 10**6))
    if not chunks:
        raise ValueError("No course material found for the selected scope.")

    focus = ""
    if topics:
        focus = f" Focus on these topics: {', '.join(topics)}."
    if query:
        focus += f" Focus on: {query}."

    system = P.MCQ_SYSTEM.format(
        difficulty=difficulty, difficulty_note=P.MCQ_DIFFICULTY_NOTES.get(difficulty, P.MCQ_DIFFICULTY_NOTES["mixed"]),
        extra="",
    )
    questions: list[dict] = []
    known = topic_names_for(course_id)
    chunk_groups = batched(chunks, max(1, -(-len(chunks) // max(1, -(-n // BATCH)))))
    remaining = n
    rounds = 0
    # Extra rounds top up questions dropped by verification.
    while remaining > 0 and rounds < len(chunk_groups) + 2:
        group = chunk_groups[rounds % len(chunk_groups)]
        rounds += 1
        want = min(BATCH, remaining)
        progress(f"Writing questions {n - remaining + 1}-{n - remaining + want} of {n}",
                 0.1 + 0.6 * (n - remaining) / n)
        sources = tag_sources(group, max_words=220)
        data = llm.json(
            [{"role": "system", "content": system},
             {"role": "user", "content": P.MCQ_USER.format(n=want, focus=focus, sources=P.format_sources(sources))}],
            task="mcq", temperature=0.6,
        )
        batch = [q for q in (_normalise(q, known) for q in get_list(data, "questions") if isinstance(q, dict)) if q]
        if verify and batch:
            progress("Verifying answers against your material", 0.75)
            batch = _verify(batch, sources)
        for q in batch:
            q["citations"] = resolve_tags(q.pop("sources", []), sources)
        seen = {q["question"].lower() for q in questions}
        questions.extend([q for q in batch if q["question"].lower() not in seen][:want])
        remaining = n - len(questions)

    rng = random.Random()
    for i, q in enumerate(questions, start=1):
        correct = q["options"][q["answer_index"]]
        rng.shuffle(q["options"])
        q["answer_index"] = q["options"].index(correct)
        q["id"] = f"q{i}"

    payload = {"questions": questions, "difficulty": difficulty, "topics": topics or [], "adaptive": adaptive,
               "verified": verify, "requested": n}
    label = title or (f"Adaptive quiz · {len(questions)} Qs" if adaptive else
                      f"MCQs · {', '.join(topics[:2]) if topics else 'All material'} · {difficulty}")
    return save_artifact(course_id, "mcq_set", label, payload)


def _verify(batch: list[dict], sources: list[dict]) -> list[dict]:
    listing = [
        {"index": i, "question": q["question"], "options": q["options"], "marked_index": q["answer_index"]}
        for i, q in enumerate(batch)
    ]
    try:
        data = llm.json(
            [{"role": "system", "content": P.MCQ_VERIFY_SYSTEM},
             {"role": "user", "content": f"Sources:\n\n{P.format_sources(sources)}\n\nMCQs:\n{P.dumps(listing)}"}],
            task="mcq_verify", temperature=0,
        )
    except Exception:
        return batch  # verification is best-effort; never lose the batch
    reviews = {}
    for r in get_list(data, "reviews"):
        if isinstance(r, dict) and r.get("index") is not None:
            reviews[int(to_float(r.get("index"), -1))] = r
    kept = []
    for i, q in enumerate(batch):
        r = reviews.get(i)
        if r is None:  # reviewer skipped it: keep, but unverified
            q["verified"] = False
            kept.append(q)
            continue
        issue = str(r.get("issue") or "")
        ci = int(to_float(r.get("correct_index"), -1))
        valid = r.get("valid") in (True, "true", "True", 1, "yes")
        if valid:
            q["verified"] = True
            kept.append(q)
        elif 0 <= ci < 4 and ci != q["answer_index"] and "ambig" not in issue.lower():
            q["answer_index"] = ci  # reviewer found the key was wrong: fix it
            q["verified"] = True
            q["review_note"] = issue
            kept.append(q)
        # otherwise: ambiguous / unsupported -> dropped
    return kept

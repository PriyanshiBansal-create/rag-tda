"""Deterministic offline "LLM" (LLM_PROVIDER=mock).

It is extractive, not intelligent: it reads the sources embedded in the prompt
and assembles schema-valid outputs from them. Purpose: run the full app,
UI and test-suite with zero API keys, and give reproducible tests.
"""
from __future__ import annotations

import json
import re
from collections import Counter

from ..retrieval.bm25 import tokenize

_SRC = re.compile(r"\[(S\d+)\] ([^\n]*)\n(.*?)(?=\n\n---\n\n\[S\d+\] |\n\n===|\Z)", re.S)
_SENT = re.compile(r"(?<=[.!?])\s+")


def _user(messages: list[dict]) -> str:
    return next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")


def _system(messages: list[dict]) -> str:
    return next((m["content"] for m in messages if m["role"] == "system"), "")


def _sources(text: str) -> list[dict]:
    out = []
    for tag, header, body in _SRC.findall(text):
        parts = [p.strip() for p in header.split("·")]
        heading = parts[2] if len(parts) > 2 else ""
        out.append({"tag": tag, "file": parts[0], "heading": heading, "text": body.strip()})
    return out


def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\s*\n\s*", " ", text)
    return [s.strip(" -") for s in _SENT.split(flat) if len(s.split()) >= 5]


def _concept(src: dict) -> str:
    if src["heading"]:
        return src["heading"].split(" / ")[0][:80]
    toks = Counter(t for t in tokenize(src["text"]) if len(t) > 3)
    return " ".join(w for w, _ in toks.most_common(2)) or "this concept"


def _best(sources: list[dict], query: str, n: int = 2) -> list[dict]:
    q = set(tokenize(query))
    return sorted(sources, key=lambda s: -len(q & set(tokenize(s["heading"] + " " + s["text"]))))[:n]


def _keywords(text: str, n: int = 5) -> list[str]:
    return [w for w, _ in Counter(t for t in tokenize(text) if len(t) > 3).most_common(n)]


# ----------------------------------------------------------------- tasks

def _qa(task: str, messages: list[dict]) -> str:
    user = _user(messages)
    question = user.split("Student question:", 1)[-1].strip()
    sources = _sources(user)
    q = set(tokenize(question))
    relevant = [s for s in _best(sources, question, 3) if q & set(tokenize(s["heading"] + " " + s["text"]))]
    if not relevant:
        return "This isn't covered in your uploaded materials. Try rephrasing, or upload the relevant lecture."
    lines = []
    for s in relevant:
        sents = sorted(_sentences(s["text"]), key=lambda x: -len(q & set(tokenize(x))))[:2]
        for sent in sents:
            lines.append(f"{sent} [{s['tag']}]")
    mode = task.split(":", 1)[-1]
    head = "_Offline demo mode: this answer is extracted from your sources, not written by an LLM._\n\n"
    if mode == "socratic":
        c = _concept(relevant[0])
        return head + (f"Let's reason it out. What problem do you think **{c}** is trying to solve? "
                       f"Hint: look at this idea — {lines[0]}\n\nTry answering in one sentence and I'll check it.")
    if mode == "concise":
        return head + " ".join(lines[:2])
    if mode == "exam":
        bullets = "\n".join(f"- {l}" for l in lines[:5])
        return head + f"### Answer\n{lines[0]}\n\n### Explanation\n{bullets}\n\n**Key points the examiner looks for:**\n" + \
            "\n".join(f"- {_concept(s)}" for s in relevant)
    return head + "\n\n".join(lines[:5])


def _topics_batch(messages):
    srcs = _sources(_user(messages))
    topics, seen = [], set()
    for s in srcs:
        name = _concept(s)
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        unit = re.sub(r"\.[a-z]+$", "", s["file"]).replace("_", " ")
        topics.append({"name": name, "unit": unit, "description": (_sentences(s["text"]) or [s["text"][:150]])[0][:200],
                       "keywords": _keywords(s["text"]), "importance": 3 + (len(s["text"]) > 600)})
    return {"topics": topics}


def _topics_merge(messages):
    try:
        items = json.loads(_user(messages))
    except json.JSONDecodeError:
        items = []
    units: dict[str, list] = {}
    seen = set()
    for t in items:
        if t["name"].lower() in seen:
            continue
        seen.add(t["name"].lower())
        units.setdefault(t.get("unit") or "General", []).append(
            {k: t.get(k) for k in ("name", "description", "keywords", "importance")} | {"prerequisites": []})
    return {"units": [{"name": u, "topics": ts} for u, ts in units.items()]}


_BLOOM_TEMPLATES = {
    "Remember": "Define {c} and state its key characteristics.",
    "Understand": "Explain {c} with a suitable example.",
    "Apply": "Apply the concept of {c} to a practical scenario of your choice and show each step.",
    "Analyze": "Analyze the advantages and limitations of {c}.",
    "Evaluate": "Critically evaluate when {c} is the most appropriate choice, justifying your answer.",
    "Create": "Design a solution that uses {c} for a real-world problem and justify your design.",
}


def _exam_section(messages):
    user = _user(messages)
    srcs = _sources(user)
    slots = re.findall(r"- slot (\d+): ([\d.]+) marks · Bloom: (\w+) · difficulty: (\w+) · topic: ([^\n]*)", user)
    out = []
    for i, (slot, marks, bloom, diff, topic) in enumerate(slots):
        cand = _best(srcs, topic, 1) if srcs else []
        src = cand[0] if cand else {"tag": "S1", "heading": topic, "text": topic, "file": ""}
        c = topic if topic and not topic.startswith("any topic") else _concept(src)
        sents = _sentences(src["text"]) or [src["text"][:200]]
        m = float(marks)
        points = sents[: max(1, min(4, int(m)))]
        out.append({
            "slot": int(slot), "text": _BLOOM_TEMPLATES.get(bloom, _BLOOM_TEMPLATES["Understand"]).format(c=c),
            "marks": m, "bloom": bloom, "topic": c, "co": "", "difficulty": diff, "sub_parts": [],
            "answer_key": " ".join(sents[:3]),
            "marking_scheme": [{"point": p[:140], "marks": m / len(points)} for p in points],
            "sources": [src["tag"]],
        })
    return {"questions": out}


def _mcq(messages):
    user = _user(messages)
    srcs = _sources(user)
    n = int((re.search(r"Write (\d+) MCQs", user) or [0, 5])[1])
    pool = [(s, sent) for s in srcs for sent in _sentences(s["text"])[:3]]
    out = []
    for i in range(min(n, len(pool))):
        s, correct = pool[i * max(1, len(pool) // max(n, 1)) % len(pool)]
        others = [sent for (s2, sent) in pool if s2["tag"] != s["tag"] and sent != correct]
        if len(others) < 3:
            others += [f"It is unrelated to {_concept(s)}.", "It applies only to hardware, never software.",
                       "It was deprecated and is no longer used."]
        picks = others[i: i + 3] if len(others) >= i + 3 else others[:3]
        opts = [correct[:160]] + [o[:160] for o in picks]
        if len({o.lower() for o in opts}) < 4:
            continue
        out.append({"question": f"Which statement about {_concept(s)} is supported by the course material?",
                    "options": opts, "answer_index": 0,
                    "explanation": f"The material states: \"{correct[:160]}\"; the other options describe different ideas.",
                    "topic": _concept(s), "difficulty": "medium", "bloom": "Understand", "sources": [s["tag"]]})
    return {"questions": out}


def _flashcards(messages):
    srcs = _sources(_user(messages))
    cards = []
    for s in srcs:
        for sent in _sentences(s["text"])[:2]:
            cards.append({"front": f"{_concept(s)}: complete the idea — \"{' '.join(sent.split()[:6])} …\"",
                          "back": sent[:220], "topic": _concept(s), "source": s["tag"]})
    return {"cards": cards}


def _evaluate(messages):
    user = _user(messages)
    max_marks = float((re.search(r"\(([\d.]+) marks\)", user) or [0, 5])[1])
    answer = user.split("Student answer:", 1)[-1]
    key = set()
    for s in _sources(user):
        key |= set(_keywords(s["text"], 8))
    hit = key & set(tokenize(answer))
    ratio = len(hit) / (len(key) or 1)
    score = round(min(1.0, ratio * 1.6) * max_marks * 2) / 2
    missing = sorted(key - hit)[:5]
    return {"score": score, "max_marks": max_marks,
            "verdict": f"Covers {len(hit)} of {len(key)} key ideas from the material (offline keyword grading).",
            "rubric": [{"criterion": "Coverage of key concepts", "awarded": score, "max": max_marks,
                        "comment": f"Mentioned: {', '.join(sorted(hit)[:6]) or 'none'}"}],
            "strengths": [f"Uses the term '{w}'" for w in sorted(hit)[:3]],
            "missing_points": [f"Discuss '{w}'" for w in missing], "misconceptions": [],
            "improved_answer": " ".join(" ".join(_sentences(s["text"])[:2]) for s in _sources(user)[:2]),
            "next_steps": ["Review the cited slides, then re-attempt the answer from memory."]}


def _summary(messages):
    srcs = _sources(_user(messages))
    lines = ["## Overview", "_Offline demo mode: extractive notes._", "", "## Key concepts"]
    for s in srcs:
        first = (_sentences(s["text"]) or [s["text"][:200]])[0]
        lines.append(f"- **{_concept(s)}** — {first} [{s['tag']}]")
    lines += ["", "## Likely exam questions"] + [f"{i}. Explain {_concept(s)}." for i, s in enumerate(srcs[:5], 1)]
    return "\n".join(lines)


def _closest_topic(text: str, topics: list[str]) -> str:
    q = set(tokenize(text))
    best = max(topics, key=lambda t: len(q & set(tokenize(t))), default="")
    if best and q & set(tokenize(best)):
        return best
    return " ".join(_keywords(text, 2)).title() or "General"


def _past_paper(messages):
    text = _user(messages)
    listing = _system(messages).split("from this list, or a short new topic name if none fit:", 1)[-1]
    topics = [t.strip() for t in listing.split(";") if t.strip() and t.strip() != "(none yet)"]
    qs = []
    for m in re.finditer(r"(?m)^\s*(?:Q\.?\s*)?(\d{1,2}[a-z]?)[.)]\s+(.{15,}?)(?:\[(\d+)\s*(?:M|marks?)\])?\s*$", text):
        qs.append({"number": m.group(1), "text": m.group(2).strip(), "marks": float(m.group(3)) if m.group(3) else None,
                   "topic": _closest_topic(m.group(2), topics)})
    year = (re.search(r"(20\d\d)", text) or [None, ""])[1]
    return {"exam": "Past paper", "year": year, "questions": qs}


def _predict(messages):
    data = json.loads(_user(messages))
    stats = data.get("topic_statistics", [])
    never = data.get("important_topics_never_asked", [])
    preds = [{"question": f"Explain {s['topic']} with an example.", "topic": s["topic"], "marks": 5,
              "reason": f"Asked {s['questions']} time(s), in {s['papers_pct']}% of papers."} for s in stats[:5]]
    preds += [{"question": f"Discuss {t}.", "topic": t, "marks": 5,
               "reason": "Important syllabus topic that has not appeared yet."} for t in never[:3]]
    return {"predictions": preds, "advice": ["Prioritise topics that appear in most papers.",
                                             "Predictions are probabilistic — cover the whole syllabus."]}


def mock_respond(task: str, messages: list[dict]) -> str:
    base = task.split(":", 1)[0]
    if base == "qa":
        return _qa(task, messages)
    if base == "rewrite":
        return _user(messages).split("Latest message:", 1)[-1].strip()
    if base in ("summary", "summary_reduce"):
        return _summary(messages)
    handlers = {
        "followups": lambda m: {"followups": ["Can you give an example?", "How is this applied in practice?",
                                              "How might this be asked in an exam?"]},
        "topics_batch": _topics_batch, "topics_merge": _topics_merge, "exam_section": _exam_section,
        "mcq": _mcq, "mcq_verify": lambda m: {"reviews": []}, "flashcards": _flashcards,
        "evaluate": _evaluate, "past_paper": _past_paper, "predict": _predict,
    }
    fn = handlers.get(base)
    return json.dumps(fn(messages) if fn else {"text": "mock"})

"""All prompt templates in one place, so behaviour is auditable and easy to tune.

Conventions shared by every prompt:
* Retrieved material is shown as numbered sources `[S1] file · slide N · heading`.
* Models must cite sources with the same tags; the server maps tags back to
  exact files/slides, so citations are verifiable rather than decorative.
"""
from __future__ import annotations

import json


def format_sources(sources: list[dict]) -> str:
    """`sources` are dicts with tag, filename, pages, unit_label, heading, text."""
    blocks = []
    for s in sources:
        loc = f"{s['unit_label']} {s['pages']}"
        head = f" · {s['heading']}" if s.get("heading") else ""
        blocks.append(f"[{s['tag']}] {s['filename']} · {loc}{head}\n{s['text'].strip()}")
    return "\n\n---\n\n".join(blocks)


# --------------------------------------------------------------------------- Q&A

QA_MODES = {
    "tutor": (
        "Explain clearly like an excellent university tutor. Start with the direct answer, then the "
        "reasoning or mechanism, then a short example if the sources provide one. Use headings or "
        "bullets only when they help."
    ),
    "concise": "Answer in at most 4 sentences or 5 bullets. No preamble.",
    "eli5": (
        "Explain as simply as possible, as if to a first-year student meeting the idea for the first time. "
        "Use an everyday analogy, then connect it back to the precise terms used in the sources."
    ),
    "socratic": (
        "Act as a Socratic tutor. Do NOT give the full answer immediately. Ask 1-2 guiding questions that "
        "lead the student toward the answer, give a hint grounded in the sources, and invite them to try. "
        "If the student has already attempted an answer in the conversation, assess it honestly, correct "
        "misconceptions, and then confirm the full answer."
    ),
    "exam": (
        "Write a model answer that would earn FULL MARKS in a university written exam worth {marks} marks. "
        "Scale depth to marks: 1-2 marks = precise definition/statement (2-4 lines); 3-5 marks = definition, "
        "explanation of key points, example or labelled diagram description, ~150-250 words; 6-10 marks = "
        "structured answer with headings, all key points, diagrams described in words, advantages/"
        "limitations or comparison where relevant, and a conclusion. Use the terminology examiners look for. "
        "End with a line '**Key points the examiner looks for:**' followed by bullets."
    ),
}

QA_SYSTEM = """You are RAG-SLCM, a study assistant for the course "{course}". You answer using ONLY the numbered course sources provided in the user's message.

Rules:
1. Ground every factual statement in the sources and cite them inline with their tags, e.g. "Paging removes external fragmentation [S2]." Cite the most specific source; multiple tags like [S1][S3] are fine.
2. If the sources do not contain the answer, say plainly: "This isn't covered in your uploaded materials." {general_rule}
3. Never invent citations, page numbers, formulas or facts. If sources conflict, point out the conflict.
4. Write mathematics in LaTeX: inline $...$ and display $$...$$. Use fenced code blocks for code.
5. Style: {mode_instructions}
"""

GENERAL_ALLOWED = (
    "You may then add a brief answer from general knowledge under a heading '**Beyond your materials:**', "
    "clearly separated and without citations."
)
GENERAL_FORBIDDEN = "Do not answer from general knowledge."

QA_USER = """Course sources:

{sources}

===
Student question: {question}"""

REWRITE_SYSTEM = (
    "Rewrite the student's latest message into a single standalone search query for the course material, "
    "resolving pronouns and references using the conversation. Output ONLY the query text, nothing else."
)

FOLLOWUPS_SYSTEM = (
    "Given a student's question and the answer they received, propose 3 short, specific follow-up questions "
    "that deepen understanding of the same course material (one conceptual, one applied, one exam-style). "
    'Return JSON: {"followups": ["...", "...", "..."]}'
)

# --------------------------------------------------------------------------- Topic map

TOPICS_BATCH_SYSTEM = """You analyse university course material and extract the syllabus topics it teaches.
Return JSON: {"topics": [{"name": str, "unit": str, "description": str, "keywords": [str], "importance": 1-5}]}
- "name": a concise topic title an instructor would use (e.g. "Page replacement algorithms"), not a sentence.
- "unit": the larger chapter/unit this topic belongs to (infer from document names and headings).
- "importance": 5 = central concept likely to be examined heavily, 1 = passing mention.
- Merge near-duplicates. Ignore administrative content (attendance, grading policy, references, thank-you slides)."""

TOPICS_MERGE_SYSTEM = """You are given topic lists extracted from different parts of one course. Consolidate them into a single clean syllabus map.
Return JSON: {"units": [{"name": str, "topics": [{"name": str, "description": str, "keywords": [str], "importance": 1-5, "prerequisites": [topic names]}]}]}
- At most 10 units and 45 topics overall; merge duplicates and overly fine-grained items.
- Order units and topics in a sensible teaching order. Prerequisites must reference names in your output."""

# --------------------------------------------------------------------------- Exam paper

EXAM_SECTION_SYSTEM = """You are a senior university examiner setting a {exam_name} question paper for "{course}".
Write original, unambiguous exam questions that are answerable from the provided course sources.

Return JSON: {{"questions": [{{
  "slot": int,                     // copy from the slot list
  "text": str,                     // the question as printed on the paper (may contain LaTeX $...$)
  "marks": number,
  "bloom": str,                    // Remember | Understand | Apply | Analyze | Evaluate | Create
  "topic": str,
  "co": str,                       // course outcome code if provided, else ""
  "difficulty": str,               // easy | medium | hard
  "sub_parts": [{{"label": "a", "text": str, "marks": number}}],   // [] if not split; marks must sum to "marks"
  "answer_key": str,               // concise model answer / solution
  "marking_scheme": [{{"point": str, "marks": number}}],  // must sum to "marks"
  "sources": [str]                 // source tags the question is based on, e.g. ["S3"]
}}]}}

Quality bar:
- Match each slot's Bloom level with the right verb: Remember (define/list/state), Understand (explain/compare/illustrate), Apply (solve/compute/trace/demonstrate on a NEW instance), Analyze (differentiate/examine/justify), Evaluate (critique/assess/recommend), Create (design/propose/construct).
- Apply-and-above questions must use a fresh scenario, numbers or example — never copy a worked example from the sources verbatim.
- Questions in a paper must not overlap or give away each other's answers.
- Marks must match the depth demanded. Section instructions: {section_instructions}
{extra}"""

EXAM_SECTION_USER = """Course outcomes: {outcomes}

Slots to fill (one question per slot):
{slots}

Course sources:

{sources}"""

# --------------------------------------------------------------------------- MCQs

MCQ_SYSTEM = """You write high-quality multiple-choice questions for university students from the provided course sources.
Return JSON: {{"questions": [{{
  "question": str,
  "options": [str, str, str, str],
  "answer_index": int,           // 0-3
  "explanation": str,            // why the answer is right AND why the tempting distractor is wrong
  "topic": str,
  "difficulty": str,             // easy | medium | hard
  "bloom": str,
  "sources": [str]               // e.g. ["S2"]
}}]}}

Rules:
- Exactly one option is correct according to the sources. Distractors must be plausible and reflect real misconceptions; similar length and grammar to the answer.
- Never use "All of the above", "None of the above", or trick wording such as double negatives.
- Prefer conceptual, application and analysis questions over trivia; for "{difficulty}" difficulty {difficulty_note}
- Cover different ideas; do not ask two questions about the same fact.
{extra}"""

MCQ_DIFFICULTY_NOTES = {
    "easy": "test recall and basic understanding of key definitions.",
    "medium": "require understanding and application of concepts to simple scenarios.",
    "hard": "require multi-step reasoning, applying concepts to new scenarios, or distinguishing closely related ideas.",
    "mixed": "mix roughly 30% easy, 50% medium, 20% hard.",
}

MCQ_USER = """Write {n} MCQs.{focus}

Course sources:

{sources}"""

MCQ_VERIFY_SYSTEM = """You are a meticulous reviewer checking MCQs against course sources.
For each question decide: is exactly one option correct according to the sources, is the marked answer that option, and is it free of ambiguity?
Return JSON: {"reviews": [{"index": int, "valid": bool, "correct_index": int, "issue": str}]}
"correct_index" is the option you believe is right (may differ from the marked one). "issue" is "" when valid."""

# --------------------------------------------------------------------------- Flashcards

FLASHCARD_SYSTEM = """Create spaced-repetition flashcards from course sources, following the minimum-information principle: one atomic fact or idea per card.
Return JSON: {"cards": [{"front": str, "back": str, "topic": str, "source": str}]}
- Fronts are specific questions or cloze prompts (not "What is X?" for vague X). Backs are short (under 40 words).
- Include definitions, distinctions between similar concepts, formulas (LaTeX), steps of algorithms, and cause→effect relations.
- "source" is the tag of the source used, e.g. "S4"."""

# --------------------------------------------------------------------------- Answer evaluation

EVAL_SYSTEM = """You are a fair but strict university examiner. Grade the student's answer against the question, the marking scheme (if any) and the course sources.
Return JSON: {
  "score": number,                   // may use 0.5 steps, never above max_marks
  "max_marks": number,
  "verdict": str,                    // one sentence overall judgement
  "rubric": [{"criterion": str, "awarded": number, "max": number, "comment": str}],
  "strengths": [str],
  "missing_points": [str],           // important points absent from the answer (cite sources like [S2])
  "misconceptions": [str],           // factually wrong statements in the answer, with correction
  "improved_answer": str,            // a model answer at the right length for the marks
  "next_steps": [str]                // 1-3 concrete study actions
}
Grade what is written, not what was probably meant. Do not reward length or padding. Rubric "awarded" must sum to "score"."""

EVAL_USER = """Question ({max_marks} marks): {question}

Marking scheme: {rubric}

Course sources:
{sources}

===
Student answer:
{answer}"""

# --------------------------------------------------------------------------- Summaries

SUMMARY_KINDS = {
    "summary": (
        "Write structured revision notes in Markdown: '## Overview' (3-4 sentences), '## Key concepts' "
        "(each concept as a bold term with 1-3 sentence explanation), '## How it fits together', and "
        "'## Likely exam questions' (5 questions)."
    ),
    "cheatsheet": (
        "Write a dense one-page cheat sheet in Markdown for last-minute revision: definitions, formulas "
        "(LaTeX), algorithm steps, comparison tables, and 'common mistakes'. No filler prose."
    ),
    "glossary": (
        "Write an alphabetical glossary in Markdown of every technical term in the material: "
        "'**Term** — precise definition (one line)'."
    ),
}

SUMMARY_SYSTEM = """You produce study material from university course content. Use only the provided content; cite sources with their tags like [S3] after key statements.
{instructions}"""

SUMMARY_REDUCE_SYSTEM = """Combine the partial notes below (each written from a different part of the same material) into one coherent, de-duplicated document. Keep source tags exactly as written.
{instructions}"""

# --------------------------------------------------------------------------- Past papers

PAST_PAPER_SYSTEM = """Extract every question from this past exam paper text.
Return JSON: {"exam": str, "year": str, "questions": [{"number": str, "text": str, "marks": number|null, "topic": str}]}
- Split sub-questions (1a, 1b) into separate entries.
- "topic": choose the closest topic from this list, or a short new topic name if none fit: {topics}"""

PREDICT_SYSTEM = """You help students prepare for an upcoming exam using past-paper statistics and the course syllabus.
Return JSON: {"predictions": [{"question": str, "topic": str, "marks": number, "reason": str}], "advice": [str]}
- Propose likely questions in the examiner's style seen in the past papers.
- Reasons must reference evidence (frequency, recency, topic importance, or topics never asked yet).
- Be honest that these are probabilistic predictions, not certainties."""


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)

# Architecture and design decisions

This document explains *why* RAG-SLCM is built the way it is: each decision, the alternative it beat, and the trade-off accepted. Use it to defend the design in reviews and to extend it safely.

## 1. System overview

```
                ┌───────────────────────────── FastAPI (app/main.py) ─────────────────────────────┐
 Browser  ───►  │  api/courses.py  (courses, uploads, topics, search)                              │
 (frontend/)    │  api/study.py    (chat SSE, generators → jobs, learning loop, artifacts, export) │
                └───────┬──────────────────────────┬───────────────────────────┬──────────────────┘
                        │                          │                           │
              ingestion/pipeline          services/* (qa, exam, mcq,      jobs.py (thread pool,
              extract → chunk → DB        learning, study, topics)        progress, results)
                        │                          │
                 retrieval/index  ◄───────────────┘            llm/client ──► any OpenAI-compatible API
                 BM25 + Chroma vectors (RRF, MMR, rerank)       llm/prompts, llm/jsonutil, llm/mock
                        │
                 SQLite (data/slcm.sqlite3) + Chroma (data/vectors) + files (data/uploads)
```

Everything runs in one process with no external services: a student can run it on a laptop, and a reviewer can run the full test-suite in seconds.

## 2. Ingestion

| Decision | Why | Alternative rejected |
|---|---|---|
| Structure-preserving extractors (slide = unit) | Students and examiners think in slides; citations must point to one. | Generic "load PDF as text" loaders lose slide boundaries and titles. |
| PyMuPDF for PDF | Fast, accurate reading order (`sort=True`), font sizes for title detection, ships Windows wheels. | pdfminer/pypdf: slower, weaker layout. |
| Slide-title heuristic: largest font in the top 40% of the page | Exported slide decks lose the "title" semantics; font size recovers it. | No titles → worse retrieval and vaguer citations. |
| Boilerplate removal by cross-page frequency (≥60% of pages), stripping a trailing number only if it equals the page number | Removes "Dept. of CSE 14" footers without deleting real repeated content such as "Example 2". | Fixed regex lists: brittle across universities. |
| Speaker notes and tables included from PPTX | Lecturers often put the explanation in the notes. | — |
| SHA-256 duplicate detection per course | Re-uploading the same deck would double-weight it in retrieval. | — |

## 3. Chunking

- **One slide/page per chunk.** A slide is already a coherent unit; splitting it hurts meaning, merging several blurs citations.
- **Merge only tiny pages** (under ~27 words: title slides, "Questions?"), recording the page range.
- **Split long pages** on sentence boundaries with ~40 words of overlap.
- **Contextual header at index time**: `"<file> — <slide title>\n<body>"`. On slides the title often names the topic the bullets never repeat ("Thrashing" → bullets about paging and frames), so indexing the title with the body measurably improves recall.

## 4. Retrieval

**Hybrid BM25 + dense, fused with Reciprocal Rank Fusion (k = 60).** BM25 uses a Unicode-aware tokenizer and a small stemmer that maps word families to one stem (process/processes/processing, page/paging/paged, cache/caches/caching).
- BM25 wins on exact technical tokens (acronyms, algorithm names, symbols); dense wins on paraphrase ("why does the system slow down when memory is full?" → thrashing). Fusion keeps both.
- RRF fuses *ranks*, so no fragile score normalisation between two very different scoring functions.
- Embeddings: `BAAI/bge-small-en-v1.5` via FastEmbed (ONNX). Strong for its size, CPU-only, ~130 MB, no PyTorch download. Vectors are persisted in a local Chroma database under `data/vectors`, in collections isolated by course and embedding model. Missing chunk vectors are embedded on load.
- Graceful degradation: if the model can't load (offline), the app keeps working on BM25 and the UI says so.
- Optional cross-encoder reranking (`RERANKER_ENABLED=true`) for higher precision at extra latency.

**Coverage for generators.** Q&A wants the *most* relevant passages; a question paper wants the *whole syllabus*. Generators therefore use (a) per-topic retrieval so every selected topic is represented, (b) MMR to avoid near-duplicate passages, and (c) stratified sampling across documents and positions when no topic is chosen.

**Isolation of past papers.** Past papers are stored with `kind = past_paper` and excluded from Q&A and generation by default; otherwise a question about paging could be "answered" by a past exam question.

**Grounding signal.** `confidence()` combines query-term coverage of the best passage with its calibrated cosine similarity. Below 0.3 the UI warns the student to check the answer. It is a heuristic signal, not a probability.

## 5. Generation

- **Citation protocol.** Sources are presented as numbered tags; the model cites tags; the server resolves tags to `{file, slide/page, heading, chunk_id}`. Tags the model invents are dropped. This makes every citation checkable.
- **Refusal over hallucination.** The Q&A prompt forbids general knowledge unless the student opts in, and then requires it under a separate heading without citations.
- **Conversation-aware retrieval.** Follow-ups ("how is *it* prevented?") are rewritten into standalone search queries using recent history before retrieval.
- **Structured output.** JSON mode when the provider supports it, tolerant parsing (code fences, prose, trailing commas), and one repair retry with the error fed back.
- **Provider adaptation (llm/client.py).** One client speaks to every OpenAI-compatible provider and adapts instead of failing: it switches to `max_completion_tokens` or drops `temperature` when a model rejects them (remembered for the session), retries a single call in plain mode on Groq's `json_validate_failed`, disables JSON mode only if the provider lacks it entirely, strips `<think>…</think>` reasoning and chat-template control tokens from both full replies and token streams (tags can be split across stream chunks), and explains an empty reply caused by a reasoning model exhausting `LLM_MAX_TOKENS`. All of this is tested against a scripted fake server (`tests/test_robustness.py`).
- **Output coercion (services/common.py).** Every model-generated field goes through small coercers: `get_list` (top-level lists, single objects), `to_float` ("5M", "2 marks"), `to_importance` ("high" → 5), `to_str_list` (comma strings), `to_bloom` ("analyse" → Analyze), and answer-index parsing that accepts 2, "2", "B", "(b)" or the option text. Exam questions are matched to planned slots by id first, then in order, because models often renumber.
- **Canonical topics.** MCQ, flashcard and past-paper topic labels are mapped onto the course topic map (exact, then token-overlap match). Without this, "thrashing" and "Thrashing in OS" would be different topics, and mastery tracking, adaptive quizzes and the planner would silently disagree.
- **Background jobs.** Multi-call generations run in a thread pool and report progress, avoiding HTTP timeouts and giving honest feedback.

### Question papers
1. **Blueprint** — sections × (count, marks, Bloom levels, choice pattern, style). Presets for Mid-Sem, End-Sem and class tests are editable.
2. **Apportionment** — largest-remainder method: every topic gets at least one slot when slots ≥ topics; remaining slots follow importance weights.
3. **Assignment** — the highest-mark sections draw first, so central topics carry long questions; topics don't repeat within a section; Bloom levels cycle through the section's allowed levels; difficulty follows the requested mix.
4. **Per-section generation** with retrieval targeted at each slot's topic, in batches of ≤ 6 questions.
5. **Validation** — sub-part and marking-scheme marks are rescaled to sum exactly to the question's marks (in 0.5 steps).
6. **Quality report** — marks by Bloom level, difficulty, topic and CO; warnings when < 30% of marks test Apply-or-above or one topic carries > 35%.
7. **Examiner-in-the-loop** — any question can be replaced with an optional instruction; the replacement is told not to duplicate the rest of the paper.

### MCQs
Generate in batches of 5 → independent verification pass (is exactly one option correct per the sources? is the key right?) → fix wrong keys, drop ambiguous items, top up dropped questions → shuffle options in code → de-duplicate. "All/None of the above" are rejected structurally.

## 6. Learner model

- **Mastery** per topic: `score ← score + α (outcome − score)` with α depending on difficulty and correctness (correct-hard α = .35, wrong-easy α = .35, others smaller). Simple, explainable, and it converges.
- **Flashcards**: SuperMemo-2 (ease factor, interval growth 1 → 6 → interval × ease; failures relearn in 10 minutes).
- **Study plan**: deterministic, no LLM. `need = importance × (1 − mastery) + 0.2`; ~60% of the time budget goes to learning, split by need, then spaced follow-ups at +1 and +3 days; the final one or two days hold a mock paper and weak-topic revision. Determinism makes the plan explainable and reproducible.

## 7. Front-end

No-build vanilla JS: nothing to compile, easy to read for reviewers, and served by FastAPI. Markdown via `marked` + `DOMPurify` (LLM output is sanitised before insertion), maths via KaTeX (math is protected from the Markdown parser first). All libraries and fonts are vendored, so the UI works offline.

Visual language: ink, paper, highlighter and red pen. Highlighter yellow marks *evidence* (citations and their source cards); red appears only where *marking* happens (Answer check, wrong quiz answers). Generated papers render as a printed university paper (table with Q.No, Marks, CO, BL) with print styles for PDF.

## 8. Data model (SQLite)

`courses` · `documents` (kind, status, warnings, sha256) · `chunks` (page range, heading, text) · `topics` (unit, weight, keywords, prerequisites) · `chat_sessions` / `chat_messages` (with sources in `meta`) · `artifacts` (papers, quizzes, decks, notes, plans, analyses as JSON) · `quiz_attempts` · `mastery` · `flashcards` (SM-2 state) · `evaluations`.

## 9. Extending

- **New file type:** add an extractor returning `Extraction(pages=[Page(...)])` in `ingestion/extractors.py` and register its extension.
- **New LLM provider:** add a preset to `PROVIDER_PRESETS` in `config.py` (any OpenAI-compatible endpoint).
- **New generator:** a service function `fn(course_id, ..., progress)` using `gather_context` + a prompt in `llm/prompts.py`, saved with `save_artifact`; expose it via `jobs.submit` in `api/study.py`; add a handler to `llm/mock.py` so tests stay offline.

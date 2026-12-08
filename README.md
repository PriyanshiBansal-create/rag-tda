# RAG-SLCM

**Retrieval-Augmented Generation for Student Learning and Course Management.**
Upload lecture slides and study material; get a tutor that answers only from your material and cites the exact slide, a question-paper setter for Mid-Semester and End-Semester exams, self-verified MCQs, spaced-repetition flashcards, an answer marker, past-paper analysis and a study planner — all driven by one shared model of your syllabus and of what you've mastered.

```
Upload slides ──► structure-aware chunks ──► hybrid index (BM25 + embeddings)
                                                    │
   ┌──────────────┬───────────────┬─────────────────┼──────────────┬───────────────┐
   Ask (cited)    Question paper  MCQ quiz          Flashcards     Answer check   Past papers
   5 answer modes Bloom/CO/marks  verified + key-   SM-2 spaced    rubric marking frequency +
                  + marking sch.  balanced          repetition     + model answer predictions
                                       │                 │              │
                                       └──── learner model (topic mastery) ────► study plan
```

---

## Contents
1. [What it does](#what-it-does)
2. [How to run](#how-to-run): requirements, API keys, Windows one-click start, offline, Docker, configuration, [troubleshooting](#troubleshooting)
3. [How it works](#how-it-works)
4. [Project structure](#project-structure)
5. [Testing and evaluation](#testing-and-evaluation)
6. [API](#api)
7. [Limitations and roadmap](#limitations-and-roadmap)

---

## What it does

### Core requirements (from the project brief)

| Requirement | How RAG-SLCM meets it |
|---|---|
| Upload lecture slides and study materials | PDF, PPTX (incl. speaker notes and tables), DOCX, TXT/Markdown. Drag-and-drop, background indexing, duplicate detection, warnings for scanned/image-only slides. Files are tagged *Lecture material*, *Syllabus* or *Past paper*. |
| Answer questions about the material | Streaming chat grounded **only** in your material. Every claim carries a highlighted citation (`slide 8`) that jumps to the exact passage; a match-strength meter warns when retrieval is weak; out-of-scope questions are refused instead of hallucinated. Follow-up questions are understood in context. |
| Generate question papers (End-Sem, Mid-Sem) | Blueprint-driven: editable sections, question counts, marks, Bloom's levels, "either/or" internal choice, difficulty mix, topic scope and course outcomes (CO1…). Produces the paper **plus** an answer key and marking scheme, a paper-quality review (marks by Bloom level / topic / CO / difficulty), per-question "replace", and exports to Word (university table layout), Markdown and print/PDF. |
| Generate MCQs | Generated in small batches, then **independently verified** against the source by a second pass that fixes wrong keys and drops ambiguous items. Options are shuffled in code (LLMs over-place answers in B/C). Every question has an explanation and a source. Playable as a quiz; exportable to Word/Markdown. |
| Other study features | Revision notes, one-page cheat sheets and glossaries; flashcards; topic map; progress dashboard; study planner. |

### Distinctive features

1. **Exact slide citations, verifiable in one click.** Chunking keeps slide boundaries, so a citation means "slide 8 of OS_Unit2.pdf", not "somewhere in chunk 37".
2. **Five answer modes.** *Tutor*, *Concise*, *Simple* (analogy first), *Socratic* (guides you with questions instead of telling), and **Exam answer** — a model answer sized for 2, 5, 10 or 15 marks, ending with the points examiners look for.
3. **Answer check (red-pen marking).** Write an answer from memory; it's marked against your material (and the paper's marking scheme when it came from a generated paper): score, rubric breakdown, what earned marks, what's missing, corrections, and a full-marks answer.
4. **Past-paper intelligence.** Upload previous papers: questions are extracted and mapped to your syllabus topics, giving topic frequency across years, *important topics never asked yet*, and likely questions with the evidence for each.
5. **Adaptive learning loop.** Quiz answers and flashcard reviews update per-topic mastery (asymmetric: a wrong *easy* answer is stronger evidence of a gap than a wrong *hard* one). "Quiz my weak topics" targets the gaps; the dashboard ranks what to study next by *importance × gap*.
6. **Spaced-repetition flashcards** (SuperMemo-2) with a daily due count, and Anki-compatible CSV export.
7. **Study planner to the exam date.** A deterministic, explainable scheduler: learn sessions sized by need, spaced follow-ups (+1 day quiz, +3 days review), and the final days reserved for a timed mock paper and weak-topic revision. Rebuild it after practice and it adapts.
8. **Syllabus topic map.** Extracted by map-reduce over the whole course (syllabus documents take precedence), with importance and prerequisites. It drives balanced papers, targeted quizzes and the planner.
9. **Runs anywhere, free.** Works with free Groq/Gemini keys or fully offline with Ollama; front-end libraries and fonts are vendored (no CDN). An offline **demo mode** needs no key at all.
10. **Robust to real model output.** Model replies are validated and repaired: numbers written as words, answer letters instead of indexes, renumbered questions, hidden reasoning, invalid JSON, and parameters some providers reject.

---

## How to run

### Deploy on Render

This app can be deployed as a Docker web service using the repository's `render.yaml` Blueprint. Push the project to a GitHub repository, then in Render choose **New → Blueprint**, connect that repository, and apply the Blueprint. The Blueprint uses Render's Free web service tier and does not attach a paid persistent disk. **Free-tier storage is temporary:** the SQLite database, uploaded files, and local Chroma database can be lost after a restart, redeploy, or service replacement. Use it for a demo with disposable data; reliable persistent storage requires an external database/storage service or a paid disk.

In the Render dashboard, set `LLM_API_KEY` under the service's **Environment** settings (use a key for the provider selected by `LLM_PROVIDER`, default `groq`). Keep the key in Render's secret environment variable field; do not commit it to `.env` or `render.yaml`. Render provides the public `onrender.com` URL after the first successful deploy. The health endpoint is `/api/health`.

> **Short version (Windows):** install Python 3.12 → get a free Groq API key → double-click `start.bat` → paste the key into the `.env` file that opens → double-click `start.bat` again. The app opens at http://localhost:8000.

### 1. What you need

| | Requirement | Notes |
|---|---|---|
| Operating system | Windows 10/11, macOS or Linux | Commands below are for Windows; macOS/Linux equivalents are in [section 7](#7-macos--linux). |
| Python | **3.10, 3.11, 3.12 or 3.13** (3.12 recommended) | Newer versions may lack a pre-built package for the embedding library; the app then falls back to keyword search (see [Troubleshooting](#troubleshooting)). |
| Disk space | ~1 GB | Python packages (~600 MB) and the embedding model (~130 MB, downloaded once). |
| Internet | Needed for the first install, the first upload (model download) and for cloud LLMs | Fully offline use is possible with Ollama ([section 6](#6-run-fully-offline-with-ollama)). |
| An LLM | A free API key from Groq or Gemini, **or** Ollama on your PC, **or** nothing (offline demo mode) | See [section 3](#3-get-an-llm-api-key). |
| Browser | Any current Chrome, Edge or Firefox | |

### 2. Install Python (skip if `py --version` already shows 3.10–3.13)

1. Download Python 3.12 from https://www.python.org/downloads/windows/ ("Windows installer (64-bit)").
2. Run the installer. **On the first screen tick "Add python.exe to PATH"**, then click *Install Now*.
3. Open a new Command Prompt (Win + R → `cmd` → Enter) and check:
   ```bat
   py --version
   ```
   It should print `Python 3.12.x`. If it says the command isn't found, restart the PC and try again.

> Don't use the Python from the Microsoft Store: typing `python` may open the Store instead of running Python. `start.bat` detects this and uses the `py` launcher.

### 3. Get an LLM API key

Pick **one** provider. Groq is recommended: it's free and very fast.

| Provider | Steps | Put in `.env` |
|---|---|---|
| **Groq** (free) | 1. Sign in at https://console.groq.com · 2. *API Keys* → *Create API Key* · 3. Copy the key (starts with `gsk_`). It's shown only once. | `LLM_PROVIDER=groq` · `LLM_API_KEY=gsk_...` |
| **Gemini** (free tier) | 1. Sign in at https://aistudio.google.com/apikey · 2. *Create API key* · 3. Copy it. | `LLM_PROVIDER=gemini` · `LLM_API_KEY=...` |
| **OpenAI** (paid) | https://platform.openai.com/api-keys → *Create new secret key*. Needs billing set up. | `LLM_PROVIDER=openai` · `LLM_API_KEY=sk-...` |
| **OpenRouter** (many models) | https://openrouter.ai/keys → *Create key*. | `LLM_PROVIDER=openrouter` · `LLM_API_KEY=sk-or-...` |
| **Ollama** (offline, no key) | See [section 6](#6-run-fully-offline-with-ollama). | `LLM_PROVIDER=ollama` |
| **Demo mode** (no key) | Nothing to do. Answers are copied from your slides, not written by an AI, so use it only to explore the interface. | `LLM_PROVIDER=mock` |

Treat the key like a password: never commit `.env` to GitHub (it's already in `.gitignore`).

### 4. Start the app (Windows, one click)

1. Open the project folder (`RAG-SLCM`) in File Explorer.
2. Double-click **`start.bat`**. On the **first run** it:
   - finds Python and creates a private environment in `.venv` (nothing is installed system-wide);
   - installs the dependencies (2–5 minutes);
   - creates `.env` from `.env.example` and opens it in Notepad, then stops.
3. In Notepad, set your provider and paste your key, for example:
   ```ini
   LLM_PROVIDER=groq
   LLM_API_KEY=gsk_your_key_here
   ```
   No quotes or spaces around `=`. Save (Ctrl + S) and close Notepad.
4. Double-click **`start.bat`** again. A console window shows
   `RAG-SLCM is starting at http://localhost:8000`, and your browser opens the app.
5. **Keep the console window open** while you use the app. To stop it, press **Ctrl + C** in that window (or close it). To start again later, just double-click `start.bat`. Later runs take a few seconds.

If Windows SmartScreen warns about `start.bat`, click *More info* → *Run anyway* (it's a plain text script you can open in Notepad to read).

### 5. First use: a 3-minute walkthrough

1. **Create a course**: name, optional code, and optional course outcomes (one per line; used to tag questions CO1, CO2…).
2. **Materials → Upload**: drop your lecture PDFs/PPTX. Choose *Upload as: Past paper* for previous exam papers and *Syllabus* for the syllabus document.
   - No slides at hand? Use the files in `sample_data/` (a small Operating Systems course). If that folder is empty, create them with `.venv\Scripts\python scripts\make_sample_data.py`.
   - The **first upload downloads the embedding model (~130 MB)**, so it can take a minute. After that, indexing takes seconds. Wait until each file shows **Ready**.
3. **Topics → Build topic map** (about a minute). Question papers, targeted quizzes and the study plan use it.
4. Try **Ask** (and the *Exam answer* and *Socratic* modes), **Question paper → Generate**, **Quiz**, **Answer check**, **Flashcards**, **Past papers** and **Study plan**.

The sidebar footer shows which model is active and whether search is *hybrid* (embeddings working) or *keyword* (fallback).

### 6. Run fully offline with Ollama

1. Install Ollama from https://ollama.com/download and start it.
2. In a Command Prompt: `ollama pull llama3.1:8b` (about 5 GB). With 16 GB+ RAM or a good GPU, a larger model such as `qwen2.5:14b` writes better question papers.
3. In `.env`:
   ```ini
   LLM_PROVIDER=ollama
   LLM_MODEL=llama3.1:8b
   ```
4. Start with `start.bat`. Ollama must be running; no API key is needed.

8B models handle chat and MCQs well, but are noticeably weaker at full question papers and past-paper analysis than the cloud models.

### 7. macOS / Linux

```bash
cd RAG-SLCM
./start.sh          # first run: creates .venv, installs, creates .env and stops
nano .env           # set LLM_PROVIDER and LLM_API_KEY, save
./start.sh          # starts the app and opens the browser
```

### 8. Manual setup (any OS, without the start scripts)

```bat
cd "C:\path\to\RAG-SLCM"
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
notepad .env
.venv\Scripts\python run.py --open
```

Calling `.venv\Scripts\python` directly means you never need to "activate" the environment, which also avoids PowerShell's script-execution policy error. On macOS/Linux use `python3 -m venv .venv`, `.venv/bin/python ...` and `cp` instead of `copy`.

### 9. Docker (optional)

```bash
cp .env.example .env      # then edit it and add your key
docker compose up --build
```
Open http://localhost:8000. Data is kept in the `slcm-data` Docker volume. To use Ollama on the host from inside Docker, set `LLM_BASE_URL=http://host.docker.internal:11434/v1`.

### 10. Day-to-day

| Task | How |
|---|---|
| Start / stop | Double-click `start.bat` / press Ctrl + C in its window |
| Use another port | `PORT=8010` in `.env` |
| Open from your phone on the same Wi-Fi | `HOST=0.0.0.0` in `.env`, then browse to `http://<your-PC-IP>:8000`. There's no login, so only do this on a network you trust. |
| Where your data lives | `data/`: SQLite (`slcm.sqlite3`), uploaded files (`uploads/`), Chroma vector database (`vectors/`) and embedding model (`models/`) |
| Back up | Copy the `data` folder while the app is stopped |
| Start from scratch | Stop the app and delete the `data` folder |
| Change model or provider | Edit `.env`, then restart the app |
| Reinstall dependencies | Delete the `.venv` folder and run `start.bat` |
| API documentation | http://localhost:8000/docs (interactive) |

### Configuration reference (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `mock` (the `.env.example` template sets `groq`) | `groq`, `gemini`, `openai`, `openrouter`, `ollama` or `mock` |
| `LLM_API_KEY` | empty | Your provider key (not needed for `ollama`/`mock`) |
| `LLM_MODEL` | provider default (below) | Override the model name |
| `LLM_BASE_URL` | provider default | Any OpenAI-compatible server (LM Studio, vLLM, a university gateway…). With a custom URL, any `LLM_PROVIDER` name works. |
| `LLM_TEMPERATURE` | `0.2` | Randomness for answers; generators set their own |
| `LLM_MAX_TOKENS` | `8192` | Max output per call. Raise it if you see "the model returned no answer text" |
| `LLM_TIMEOUT` | `120` | Seconds per LLM call |
| `EMBEDDING_BACKEND` | `fastembed` | `fastembed` = hybrid search; `none` = keyword search only |
| `EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` | Any FastEmbed text model; changing it re-embeds automatically |
| `RERANKER_ENABLED` | `false` | `true` adds cross-encoder re-ranking (more precise, slower, ~80 MB download) |
| `TOP_K` | `6` | Passages retrieved per question |
| `CHUNK_TARGET_WORDS` / `CHUNK_OVERLAP_WORDS` | `220` / `40` | Chunk sizing for long pages (slides stay one per chunk). Affects new uploads only. |
| `DATA_DIR` | `./data` | Storage folder; relative paths are relative to the project folder |
| `MAX_UPLOAD_MB` | `50` | Per-file upload limit |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Web server address |

**Default models** (checked December 2026; providers retire models regularly, so set `LLM_MODEL` if you get "model not found"):

| Provider | Default `LLM_MODEL` | Alternatives |
|---|---|---|
| groq | `openai/gpt-oss-120b` | `openai/gpt-oss-20b` (faster). Groq shut down `llama-3.3-70b-versatile` for free accounts in August 2026. |
| gemini | `gemini-3.6-flash` | `gemini-3.5-flash-lite` (cheaper). `gemini-2.0-flash` has been shut down. |
| openai | `gpt-6-luna` | any chat model on your account |
| openrouter | `openai/gpt-oss-120b` | any model id from openrouter.ai/models |
| ollama | `llama3.1:8b` | any model you've pulled (`ollama list`) |

Reasoning models (gpt-oss, Gemini 3+, Qwen3) "think" before answering. The app hides that thinking and adapts automatically when a model rejects `max_tokens` or `temperature`.

### Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `start.bat` says *Python was not found* | Install Python 3.12 with "Add python.exe to PATH" ticked ([step 2](#2-install-python-skip-if-py---version-already-shows-310313)), then open a new window. |
| Typing `python` opens the Microsoft Store | Windows' Store alias. Use `py` instead, or turn the alias off: Settings → Apps → Advanced app settings → App execution aliases → switch off *python.exe*. |
| Install stops with an error about `onnxruntime` or `fastembed` | No pre-built package for your Python version. `start.bat` automatically retries without it, and the app runs with keyword search. For hybrid search, install Python 3.12, delete `.venv` and run `start.bat` again. |
| Install errors mentioning *Microsoft Visual C++* | pip is trying to compile a package because no pre-built wheel matches your Python. Same fix: use Python 3.12. |
| Red banner: *No API key is set* | `LLM_API_KEY` is empty or `.env` wasn't saved. Edit `.env`, save, **restart** the app (settings are read at start-up). |
| *The LLM provider rejected the API key* | Key mistyped, revoked or for a different provider than `LLM_PROVIDER`. Create a new key. |
| *Model '…' was not found* | The provider retired the default model. Set `LLM_MODEL` to a current one from the provider's model list. |
| *The LLM provider is rate-limiting requests* | Free tiers limit requests per minute/day. Wait a minute; generating big papers on a free tier may need a pause between runs. |
| *The model returned no answer text* | A reasoning model used up its output budget thinking. Set `LLM_MAX_TOKENS=16000`. |
| *Could not reach the LLM at …* | No internet, a college firewall or proxy blocking the API, or (Ollama) Ollama isn't running. Try another network or run Ollama locally. |
| Sidebar shows **Search: keyword** | The embedding model couldn't load (no internet on first run, a firewall blocking huggingface.co, or `fastembed` not installed). The app still works. Fix the network and restart to get hybrid search. To stop retrying, set `EMBEDDING_BACKEND=none`. |
| First upload stays on *Indexing* for a while | First-time model download (~130 MB). Later uploads are fast. |
| A file shows **Failed** | The message says why: scanned PDF (run OCR first), password-protected PDF, damaged file, or old `.ppt`/`.doc` format (re-save as `.pptx`/`.docx`). Click *Retry* after fixing, or delete and re-upload. |
| Answers say "This isn't covered in your uploaded materials" | Retrieval found nothing relevant: check the file shows *Ready*, rephrase using the lecture's terms, or tick *Allow general knowledge*. |
| *Could not start on port 8000* | Another program (or a second copy of the app) uses the port. Close it or set `PORT=8010` in `.env`. |
| Browser shows "This site can't be reached" | The console window was closed, so the server stopped. Run `start.bat` again. |
| The page looks unstyled or stale after an update | Hard-refresh with Ctrl + F5. |
| Warnings about *symlinks* in the console on first run | Harmless Hugging Face cache notice on Windows; ignore it. |
| Something else | Check the console window: errors are logged there with the reason. |

---

## How it works

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full design rationale. In short:

**Ingestion.** Extractors preserve structure: slide titles, slide numbers, speaker notes, tables. Landscape PDFs are recognised as slide decks; the largest-font line near the top becomes the slide title. Repeated boilerplate (university logo text, "Dept. of CSE", page numbers) is detected across pages and removed. Scanned pages are flagged.

**Chunking.** One slide or page per chunk (citations stay exact). Only tiny slides (title slides, one-liners) are merged; long pages are split on sentence boundaries with overlap. Each chunk is indexed with a *contextual header* (document + slide title), because slide bullets rarely repeat the topic their title names.

**Retrieval.** Hybrid: BM25 (exact terms like "TLB", "SRTF", "B+ tree") and dense embeddings (`bge-small-en-v1.5` via ONNX, CPU-only, no PyTorch) stored in local Chroma collections and fused with Reciprocal Rank Fusion. Optional cross-encoder reranking. Generators use Maximal Marginal Relevance and stratified sampling so material from the whole syllabus is covered, not just the most similar passages. Past papers are indexed separately so they never contaminate answers. If the embedding model can't load, the system falls back to BM25 instead of failing.

**Generation.** Every prompt shows sources as `[S1] file · slide 8 · title`; the model must cite these tags, and the server maps tags back to files and slides — so citations are verifiable rather than decorative. Structured outputs use JSON mode with tolerant parsing and one repair retry. Long jobs (papers, topic maps) run as background jobs with real progress messages.

**Question papers.** Topics are apportioned to question slots by importance (largest-remainder method), heavier sections get the most important topics, no topic repeats within a section, Bloom levels and difficulty follow the blueprint. Marking schemes are rescaled to sum exactly to the question's marks.

**Learner model.** Exponential-moving-average mastery per topic with difficulty-asymmetric updates; SM-2 for flashcards; the planner allocates time by `importance × (1 − mastery)`.

---

## Project structure

```
RAG-SLCM/
├── app/
│   ├── main.py              FastAPI app; serves the UI and API
│   ├── config.py            All settings and provider presets (.env)
│   ├── db.py                SQLite schema and helpers
│   ├── jobs.py              Background jobs with progress for long generations
│   ├── ingestion/           extractors (PDF/PPTX/DOCX/TXT) · chunker · pipeline
│   ├── retrieval/           bm25 · embeddings (fastembed) · index (hybrid, RRF, MMR)
│   ├── llm/                 client (any OpenAI-compatible API) · prompts · JSON repair · offline mock
│   ├── services/            qa · topics · exam · mcq · learning (mastery, SM-2, evaluator) · study (notes, past papers, planner) · export
│   └── api/                 REST endpoints
├── frontend/                No-build web app (HTML/CSS/JS) + vendored libraries and fonts
├── tests/                   Unit, end-to-end API and robustness tests (offline)
├── scripts/                 make_sample_data.py · eval_retrieval.py
├── start.bat / start.sh     One-click setup and start
├── requirements.txt         Full install (core + embeddings); requirements-core.txt = without embeddings
├── sample_data/             Sample Operating Systems course
└── docs/ARCHITECTURE.md
```

---

## Testing and evaluation

```bat
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
.venv\Scripts\python scripts\eval_retrieval.py
.venv\Scripts\python scripts\eval_retrieval.py --files path\to\your\slides.pdf
```

**57 tests**, all offline and deterministic (no key needed):
- `tests/test_core.py`: extraction (PPTX/PDF), boilerplate removal, chunking, BM25, JSON repair, SM-2, exam allocation and marks.
- `tests/test_api.py`: the full flow through the HTTP API, from upload through ask, topic map, papers, quizzes, flashcards, evaluation, notes, past papers, plan and exports.
- `tests/test_robustness.py`: messy real-model output (renumbered slots, letter answers, word-valued numbers, top-level lists), the real HTTP client against a fake OpenAI-compatible server (hidden reasoning in chat and streams, `json_validate_failed`, `max_tokens`/`temperature` rejection, auth and model errors, exhausted reasoning budget), DOCX/Markdown extraction, stemming, configuration and edge cases.

`scripts/eval_retrieval.py` writes one question per passage and checks whether that passage comes back in the top *k* (Hit@k, MRR), comparing keyword-only against hybrid search. With a real LLM configured the questions are paraphrased, so the test is fair. Offline, they are copied word for word from the slides, so offline numbers are only a smoke test.

## API

Interactive documentation is served at **http://localhost:8000/docs**. Main endpoints:

| Method & path | Purpose |
|---|---|
| `POST /api/courses` · `GET /api/courses` | Create / list courses |
| `POST /api/courses/{id}/documents` | Upload files (`kind`: material, syllabus, past_paper) |
| `POST /api/courses/{id}/chat` | Cited answer, streamed as Server-Sent Events |
| `GET /api/courses/{id}/search?q=` | Inspect retrieval directly |
| `POST /api/courses/{id}/topics/build` | Build the topic map (job) |
| `POST /api/courses/{id}/exam` | Generate a paper from a preset or custom blueprint (job) |
| `POST /api/courses/{id}/artifacts/{aid}/regenerate` | Replace one question in a paper |
| `POST /api/courses/{id}/mcq` | Generate verified MCQs; `adaptive: true` targets weak topics (job) |
| `POST /api/courses/{id}/quiz/{aid}/submit` | Grade a quiz and update mastery |
| `POST /api/courses/{id}/flashcards` · `.../flashcards/{card}/review` | Make a deck · review a card (SM-2) |
| `POST /api/courses/{id}/evaluate` | Mark a written answer |
| `POST /api/courses/{id}/summary` | Notes, cheat sheet or glossary (job) |
| `POST /api/courses/{id}/past-papers/analyze` | Past-paper analysis and predictions (job) |
| `POST /api/courses/{id}/plan` | Study plan to an exam date |
| `GET /api/artifacts/{aid}/export?format=docx\|md\|csv&key=true` | Exports |
| `GET /api/jobs/{job_id}` | Job progress and result |

---

## Limitations and roadmap

**Known limitations**
- **Scanned PDFs and diagrams:** text is extracted, images are not understood. Scanned pages are flagged; run OCR first. *Next:* OCR plus a vision model to caption diagrams so they become searchable.
- **`.ppt` (old PowerPoint)** is not supported; save as `.pptx`.
- **Single user, local:** no login or multi-tenant isolation. *Next:* authentication and per-student data for a class deployment.
- **Generated papers need a human examiner's review** before real use. The quality review and per-question replace exist for exactly that.
- **Answer marking** is a strong study aid, not an official grade.

**Roadmap ideas**
- Retrieval: query decomposition for multi-part questions; late-chunking or parent-document retrieval for long notes.
- Evaluation: answer faithfulness scoring (claim-level citation checks) in CI.
- Handwritten answer upload (photo → OCR → Answer check).
- Instructor mode: share a course, publish papers to students, class-wide weak-topic analytics.

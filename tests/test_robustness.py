"""Robustness tests: messy real-model output, the real HTTP client path, edge cases and config.

These reproduce bugs found in review; each test documents the failure it guards against.
"""
import json
import socket
import threading
import time
from pathlib import Path

import pytest

from app import db
from app.config import settings
from app.llm import client as client_mod
from app.retrieval.bm25 import tokenize

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data"


# --------------------------------------------------------------------------- tokenizer

@pytest.mark.parametrize("family", [
    ["process", "processes", "processing"],
    ["page", "pages", "paging", "paged"],
    ["schedule", "scheduling", "scheduled", "schedules"],
    ["cache", "caches", "caching"],
    ["frequency", "frequencies"],
    ["queue", "queues"],
])
def test_stemmer_conflates_word_families(family):
    stems = {tokenize(w)[0] for w in family}
    assert len(stems) == 1, f"{family} -> {stems}"


def test_tokenizer_keeps_non_ascii_words():
    assert "schrödinger" in " ".join(tokenize("Schrödinger equation"))
    assert tokenize("c++ and c#") == ["c++", "c#"]


# --------------------------------------------------------------------------- config

def test_relative_data_dir_resolves_against_project_root(monkeypatch, tmp_path):
    from app import config

    monkeypatch.setenv("DATA_DIR", "./data-rel-test")
    monkeypatch.chdir(tmp_path)  # run from somewhere else
    s = config.Settings()
    assert s.data_dir == (config.ROOT_DIR / "data-rel-test").resolve()
    import shutil
    shutil.rmtree(s.data_dir, ignore_errors=True)


def test_env_example_has_no_inline_comments():
    # docker compose env_file does not strip inline comments ("TOP_K=6  # ..." breaks parsing)
    for line in (Path(__file__).resolve().parent.parent / ".env.example").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            assert "#" not in line.split("=", 1)[1], line


def test_provider_defaults_are_not_retired_models():
    from app.config import PROVIDER_PRESETS

    retired = {"llama-3.3-70b-versatile", "llama-3.1-8b-instant", "gemini-2.0-flash", "gemini-2.0-flash-lite"}
    assert not {p["model"] for p in PROVIDER_PRESETS.values()} & retired


# --------------------------------------------------------------------------- messy model output

def _course(name="robust"):
    db.init_db()
    cid = db.new_id("crs_")
    db.insert("courses", {"id": cid, "name": name, "code": "X1", "description": "", "outcomes": ["Explain"],
                          "created_at": db.now()})
    from app.ingestion.pipeline import process_document, sha256_of
    for f in sorted(SAMPLE.glob("OS_Unit*")):
        did = db.new_id("doc_")
        db.insert("documents", {"id": did, "course_id": cid, "filename": f.name, "stored_path": str(f),
                                "kind": "material", "status": "processing", "sha256": sha256_of(f),
                                "created_at": db.now()})
        process_document(did)
    return cid


@pytest.fixture(scope="module")
def cid():
    return _course()


def test_exam_survives_renumbered_slots(cid, monkeypatch):
    """Real models often number questions 1..n instead of echoing the slot ids they were given."""
    from app.services import exam

    def fake_json(messages, task, **kw):
        if task == "topics_batch":
            return {"topics": [{"name": "Paging", "importance": "high", "keywords": "pages, frames"}]}
        if task == "topics_merge":  # top-level list instead of an object, importance as words/None
            return [{"name": "Memory", "topics": [{"name": "Paging", "importance": "high", "keywords": "pages, frames"},
                                                  {"name": "Thrashing", "importance": None},
                                                  {"name": "Page Replacement: FIFO"}]}]
        n = messages[-1]["content"].count("- slot ")
        return {"questions": [{"slot": i + 1, "text": f"Question {i}", "marks": "2", "bloom": "understand",
                               "marking_scheme": [{"point": "x", "marks": "1"}], "sources": "S1"} for i in range(n)]}

    monkeypatch.setattr(exam.llm, "json", fake_json)
    art = exam.generate_exam(cid, exam.preset("end"))
    paper = art["payload"]
    expected = sum(s["count"] * (2 if s["choice"] == "either_or" else 1) for s in paper["blueprint"]["sections"])
    assert sum(len(s["questions"]) for s in paper["sections"]) == expected
    q = paper["sections"][0]["questions"][0]
    assert q["bloom"] == "Understand" and q["marks"] == 2


def test_topic_map_coerces_strings(cid):
    rows = db.query("SELECT * FROM topics WHERE course_id = ?", (cid,))
    paging = next(r for r in rows if r["name"] == "Paging")
    assert paging["keywords"] == ["pages", "frames"] and paging["weight"] == 5


def test_mcq_accepts_letter_answers_and_null_review_fields(cid, monkeypatch):
    from app.services import mcq

    def fake_json(messages, task, **kw):
        if task == "mcq_verify":
            return {"reviews": [{"index": None, "valid": False, "issue": None}, {"index": "1", "valid": True}]}
        return {"questions": [
            {"question": "Which replaces the oldest page?", "options": ["A) FIFO", "B) LRU", "C) OPT", "D) Clock"],
             "answer": "A", "topic": "page replacement fifo", "difficulty": "Easy"},
            {"question": "What causes thrashing?", "options": ["Too few frames", "Too many frames", "Large TLB", "Paging"],
             "answer_index": "0", "topic": "thrashing"},
        ]}

    monkeypatch.setattr(mcq.llm, "json", fake_json)
    art = mcq.generate_mcqs(cid, n=2, difficulty="easy")
    qs = art["payload"]["questions"]
    assert len(qs) == 2
    first = next(q for q in qs if "oldest" in q["question"])
    assert first["options"][first["answer_index"]] == "FIFO"           # letter prefix stripped, key preserved
    assert first["difficulty"] == "easy"


def test_mcq_topics_are_mapped_onto_topic_map(cid):
    art = db.query("SELECT payload FROM artifacts WHERE course_id = ? AND kind = 'mcq_set'", (cid,))[-1]
    topics = {q["topic"] for q in art["payload"]["questions"]}
    assert "Thrashing" in topics  # "thrashing" canonicalised to the topic-map name


def test_plan_for_exam_tomorrow_still_has_a_session(cid):
    import datetime as dt
    from app.services import study

    today = dt.date(2027, 1, 1)
    art = study.study_plan(cid, (today + dt.timedelta(days=1)).isoformat(), 2, today.isoformat())
    days = art["payload"]["days"]
    assert len(days) == 1 and days[0]["sessions"], days
    assert {s["activity"] for s in days[0]["sessions"]} >= {"Mock exam", "Revise weak topic"}


def test_chat_history_does_not_leak_old_citation_tags(cid):
    from app.services import qa

    msgs = qa.build_messages(cid, "and then?", [], [{"role": "assistant", "content": "Paging [S1][S2] works."}],
                             "tutor", 5, False)
    assert "[S1]" not in msgs[1]["content"]


def test_indexing_failure_does_not_mark_document_failed(cid, monkeypatch):
    from app.ingestion import pipeline

    def boom(_):
        raise PermissionError("vector file locked by antivirus")

    monkeypatch.setattr(pipeline.indexes, "get", boom)
    f = SAMPLE / "OS_PastPaper_EndSem_2024.txt"
    did = db.new_id("doc_")
    db.insert("documents", {"id": did, "course_id": cid, "filename": f.name, "stored_path": str(f), "kind": "past_paper",
                            "status": "processing", "sha256": "x", "created_at": db.now()})
    pipeline.process_document(did)
    assert db.query_one("SELECT status FROM documents WHERE id = ?", (did,))["status"] == "ready"


# --------------------------------------------------------------------------- other formats

def test_docx_and_markdown_extraction(tmp_path):
    import docx
    from app.ingestion.extractors import extract

    d = docx.Document()
    d.add_heading("Deadlocks", 1)
    d.add_paragraph("A deadlock occurs when processes wait on each other forever.")
    d.add_heading("Banker's algorithm", 1)
    d.add_paragraph("It avoids deadlock by checking for a safe state before granting requests.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Condition", "Meaning"
    t.cell(1, 0).text, t.cell(1, 1).text = "Mutual exclusion", "Only one process uses a resource"
    p = tmp_path / "n.docx"
    d.save(p)
    ex = extract(p)
    assert [pg.title for pg in ex.pages][:2] == ["Deadlocks", "Banker's algorithm"]
    assert any("Mutual exclusion" in pg.text for pg in ex.pages)

    m = tmp_path / "n.md"
    m.write_text("Intro line here.\n\n# Paging\nFrames and pages.\n\n## TLB\nA cache of translations.\n", encoding="utf-8")
    ex = extract(m)
    assert [pg.title for pg in ex.pages] == ["", "Paging", "TLB"]


# --------------------------------------------------------------------------- real HTTP client via a fake server

class FakeOpenAI:
    """Minimal OpenAI-compatible server whose behaviour each test scripts."""

    def __init__(self):
        from fastapi import FastAPI, Request
        from fastapi.responses import JSONResponse, StreamingResponse

        self.script: list = []
        self.requests: list[dict] = []
        app = FastAPI()

        @app.post("/v1/chat/completions")
        async def completions(request: Request):
            body = await request.json()
            self.requests.append(body)
            step = self.script.pop(0) if self.script else {"content": "ok"}
            if "error" in step:
                status, msg = step["error"]
                return JSONResponse({"error": {"message": msg, "type": "invalid_request_error"}}, status_code=status)
            if body.get("stream"):
                def gen():
                    for piece in step["stream"]:
                        yield "data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m",
                                                     "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}) + "\n\n"
                    yield "data: [DONE]\n\n"
                return StreamingResponse(gen(), media_type="text/event-stream")
            return {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": step["content"]}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}

        import uvicorn

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        sock.close()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning"))
        threading.Thread(target=self.server.run, daemon=True).start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)


@pytest.fixture(scope="module")
def fake_server():
    srv = FakeOpenAI()
    yield srv
    srv.server.should_exit = True


@pytest.fixture
def real_llm(fake_server, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_base_url", f"http://127.0.0.1:{fake_server.port}/v1")
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_model", "test-model")
    fake_server.script.clear()
    fake_server.requests.clear()
    return client_mod.LLM(), fake_server


def test_client_strips_reasoning_from_chat_and_stream(real_llm):
    llm, srv = real_llm
    srv.script = [{"content": "<think>let me reason</think>\nPaging uses frames [S1]."},
                  {"stream": ["<thi", "nk>hidden ", "reasoning</think>", "Visible ", "answer."]}]
    assert llm.chat([{"role": "user", "content": "q"}]) == "Paging uses frames [S1]."
    assert "".join(llm.stream([{"role": "user", "content": "q"}])) == "Visible answer."


def test_client_json_validate_failed_falls_back_for_that_call_only(real_llm):
    llm, srv = real_llm
    srv.script = [{"error": (400, "Failed to generate JSON. Please adjust your prompt. code: json_validate_failed")},
                  {"content": 'Here you go: {"a": 1}'},
                  {"content": '{"b": 2}'}]
    assert llm.json([{"role": "user", "content": "json please"}], task="t") == {"a": 1}
    assert llm.json([{"role": "user", "content": "json please"}], task="t") == {"b": 2}
    assert "response_format" in srv.requests[-1]  # JSON mode still used on later calls


def test_client_adapts_to_models_rejecting_max_tokens_and_temperature(real_llm):
    llm, srv = real_llm
    srv.script = [{"error": (400, "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead.")},
                  {"error": (400, "Unsupported value: 'temperature' does not support 0.2 with this model. Only the default (1) value is supported.")},
                  {"content": "fine"}]
    assert llm.chat([{"role": "user", "content": "q"}]) == "fine"
    last = srv.requests[-1]
    assert "max_completion_tokens" in last and "max_tokens" not in last and "temperature" not in last


def test_client_repairs_malformed_json_with_retry(real_llm):
    llm, srv = real_llm
    srv.script = [{"content": "{not json"}, {"content": '{"fixed": true}'}]
    assert llm.json([{"role": "user", "content": "json"}], task="t") == {"fixed": True}


def test_client_friendly_errors(real_llm):
    llm, srv = real_llm
    srv.script = [{"error": (401, "Invalid API Key")}]
    with pytest.raises(client_mod.LLMError, match="API key"):
        llm.chat([{"role": "user", "content": "q"}])
    srv.script = [{"error": (404, "The model `x` does not exist")}]
    with pytest.raises(client_mod.LLMError, match="LLM_MODEL"):
        llm.chat([{"role": "user", "content": "q"}])


def test_client_empty_answer_from_reasoning_budget_is_explained(real_llm):
    llm, srv = real_llm
    srv.script = [{"content": "<think>endless reasoning"}]
    with pytest.raises(client_mod.LLMError, match="LLM_MAX_TOKENS"):
        llm.chat([{"role": "user", "content": "q"}])


def test_evaluator_coerces_messy_output(cid, monkeypatch):
    from app.services import learning

    monkeypatch.setattr(learning.llm, "json", lambda m, task, **k: {
        "score": "3.7 out of 5", "rubric": [{"criterion": "Definition", "awarded": "2", "max": "2"}, "junk"],
        "strengths": "Clear definition; good example", "missing_points": None})
    r = learning.evaluate_answer(cid, "What is thrashing?", "Paging too much.", 5)
    assert r["score"] == 3.5 and r["rubric"][0]["awarded"] == 2.0
    assert r["strengths"] == ["Clear definition", "good example"] and r["missing_points"] == []


def test_past_papers_accept_top_level_lists(cid, monkeypatch):
    from app.services import study

    def fake(m, task, **k):
        if task == "past_paper":
            return [{"number": "1a", "text": "Explain thrashing.", "marks": "5M", "topic": "thrashing"}]
        return {"predictions": [{"question": "Explain LRU", "marks": "6"}], "advice": "Revise paging"}

    monkeypatch.setattr(study.llm, "json", fake)
    art = study.analyze_past_papers(cid)
    p = art["payload"]
    assert p["papers"][0]["questions"][0]["marks"] == 5.0 and p["papers"][0]["questions"][0]["topic"] == "Thrashing"
    assert p["predictions"][0]["marks"] == 6.0 and p["advice"] == ["Revise paging"]

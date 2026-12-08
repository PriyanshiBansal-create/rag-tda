"""End-to-end API flow on the offline mock model: upload -> ask -> generate -> learn -> export."""
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data"
client = TestClient(app)


def wait_job(job_id: str, timeout: float = 30) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] != "running":
            assert job["status"] == "done", job.get("error")
            return job["result"]
        time.sleep(0.05)
    raise TimeoutError(job_id)


@pytest.fixture(scope="module")
def course():
    c = client.post("/api/courses", json={"name": "Operating Systems", "code": "CSE 3101",
                                          "outcomes": ["Explain process management", "Analyse memory management"]}).json()
    files = [("files", (f.name, f.read_bytes())) for f in SAMPLE.glob("OS_Unit*")]
    r = client.post(f"/api/courses/{c['id']}/documents", files=files, data={"kind": "material"})
    assert r.status_code == 200 and len(r.json()) == 2
    paper = SAMPLE / "OS_PastPaper_EndSem_2024.txt"
    client.post(f"/api/courses/{c['id']}/documents", files=[("files", (paper.name, paper.read_bytes()))],
                data={"kind": "past_paper"})
    for _ in range(200):
        docs = client.get(f"/api/courses/{c['id']}/documents").json()
        if all(d["status"] != "processing" for d in docs):
            break
        time.sleep(0.05)
    assert all(d["status"] == "ready" for d in docs), docs
    return c


def test_health():
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["llm_provider"] == "mock" and "llm_api_key" not in h


def test_duplicate_upload_detected(course):
    f = SAMPLE / "OS_Unit1_Process_Management.pptx"
    r = client.post(f"/api/courses/{course['id']}/documents", files=[("files", (f.name, f.read_bytes()))])
    assert r.json()[0].get("duplicate") is True


def test_rejects_unsupported(course):
    r = client.post(f"/api/courses/{course['id']}/documents", files=[("files", ("old.ppt", b"x"))])
    assert r.json()[0]["status"] == "rejected"


def test_search_finds_right_slide(course):
    r = client.get(f"/api/courses/{course['id']}/search", params={"q": "time quantum round robin"}).json()
    top = r["results"][0]
    assert top["filename"].endswith(".pptx") and top["pages"] == "9" and top["unit_label"] == "slide"


def test_search_excludes_past_papers_from_material(course):
    r = client.get(f"/api/courses/{course['id']}/search", params={"q": "Max Marks Time 3 Hours"}).json()
    assert all("PastPaper" not in x["filename"] for x in r["results"])


def _chat(course, **body):
    events = []
    with client.stream("POST", f"/api/courses/{course['id']}/chat", json=body) as resp:
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def test_chat_streams_with_citations_and_history(course):
    ev = _chat(course, question="What is thrashing?")
    kinds = [e["type"] for e in ev]
    assert kinds[0] == "session" and "sources" in kinds and kinds[-1] == "done"
    answer = "".join(e["text"] for e in ev if e["type"] == "token")
    assert "[S" in answer and ev[-1]["used"]
    sid = ev[0]["session_id"]
    ev2 = _chat(course, question="How can it be prevented?", session_id=sid, mode="exam", marks=5)
    assert ev2[0]["session_id"] == sid
    msgs = client.get(f"/api/sessions/{sid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[1]["meta"]["sources"]


def test_chat_out_of_scope(course):
    ev = _chat(course, question="Who won the football world cup?")
    answer = "".join(e["text"] for e in ev if e["type"] == "token")
    assert "isn't covered" in answer


def test_topic_map(course):
    r = client.post(f"/api/courses/{course['id']}/topics/build").json()
    tm = wait_job(r["job_id"])
    assert tm["count"] >= 10 and tm["units"]


def test_exam_paper_mid_and_end(course):
    for preset, marks in (("mid", 30), ("end", 100)):
        job = client.post(f"/api/courses/{course['id']}/exam", json={"preset": preset}).json()
        art = wait_job(job["job_id"])
        paper = art["payload"]
        assert paper["total_marks"] == marks
        n_expected = sum(s["count"] * (2 if s["choice"] == "either_or" else 1) for s in paper["blueprint"]["sections"])
        assert sum(len(s["questions"]) for s in paper["sections"]) == n_expected
        q = paper["sections"][-1]["questions"][0]
        assert abs(sum(m["marks"] for m in q["marking_scheme"]) - q["marks"]) < 1e-6
        assert q["citations"] and paper["report"]["bloom_pct"]
        for fmt in ("docx", "md"):
            r = client.get(f"/api/artifacts/{art['id']}/export", params={"format": fmt, "key": True})
            assert r.status_code == 200 and len(r.content) > 500
    # examiner-in-the-loop: replace one question
    new_q = client.post(f"/api/courses/{course['id']}/artifacts/{art['id']}/regenerate",
                        json={"section_index": 0, "question_index": 0}).json()
    assert new_q["marks"] == paper["sections"][0]["questions"][0]["marks"]


def test_custom_blueprint_validation(course):
    r = client.post(f"/api/courses/{course['id']}/exam", json={"blueprint": {"sections": [{"count": 0, "marks": 2}]}})
    assert r.status_code == 400


def test_mcq_quiz_and_mastery_loop(course):
    job = client.post(f"/api/courses/{course['id']}/mcq", json={"n": 6, "difficulty": "medium"}).json()
    art = wait_job(job["job_id"])
    qs = art["payload"]["questions"]
    assert len(qs) == 6
    for q in qs:
        assert len(q["options"]) == 4 and 0 <= q["answer_index"] < 4 and q["citations"]
    # answers shuffled away from always-A
    assert len({q["answer_index"] for q in qs}) > 1 or len(qs) < 3
    answers = [{"question_id": q["id"], "chosen_index": (q["answer_index"] + (i % 2)) % 4} for i, q in enumerate(qs)]
    res = client.post(f"/api/courses/{course['id']}/quiz/{art['id']}/submit", json={"answers": answers}).json()
    assert res["total"] == 6 and res["score"] == 3
    dash = client.get(f"/api/courses/{course['id']}/dashboard").json()
    assert dash["total_attempts"] == 6 and dash["mastery"] and dash["study_next"]
    adaptive = wait_job(client.post(f"/api/courses/{course['id']}/mcq", json={"n": 3, "adaptive": True}).json()["job_id"])
    assert adaptive["payload"]["adaptive"] and adaptive["payload"]["topics"]


def test_flashcards_srs(course):
    art = wait_job(client.post(f"/api/courses/{course['id']}/flashcards", json={"n": 8}).json()["job_id"])
    cards = client.get(f"/api/courses/{course['id']}/decks/{art['id']}/cards").json()
    assert len(cards) == 8
    due_before = len(client.get(f"/api/courses/{course['id']}/flashcards/due").json())
    r = client.post(f"/api/courses/{course['id']}/flashcards/{cards[0]['id']}/review", json={"grade": 4}).json()
    assert r["interval_days"] == 1.0
    assert len(client.get(f"/api/courses/{course['id']}/flashcards/due").json()) == due_before - 1
    csv = client.get(f"/api/artifacts/{art['id']}/export", params={"format": "csv"})
    assert csv.status_code == 200 and csv.text.count("\n") == 8


def test_answer_evaluator(course):
    r = client.post(f"/api/courses/{course['id']}/evaluate", json={
        "question": "What is thrashing and how can it be prevented?", "max_marks": 5,
        "answer": "Thrashing is when a process spends more time paging than executing. Use the working-set model."}).json()
    assert 0 < r["score"] <= 5 and r["rubric"] and "improved_answer" in r


def test_summary_and_past_papers_and_plan(course):
    s = wait_job(client.post(f"/api/courses/{course['id']}/summary", json={"kind": "cheatsheet"}).json()["job_id"])
    assert "[S" in s["payload"]["markdown"]
    pp = wait_job(client.post(f"/api/courses/{course['id']}/past-papers/analyze").json()["job_id"])
    assert len(pp["payload"]["papers"][0]["questions"]) >= 8 and pp["payload"]["topic_stats"]
    plan = client.post(f"/api/courses/{course['id']}/plan",
                       json={"exam_date": "2027-01-20", "start_date": "2027-01-06", "hours_per_day": 3}).json()
    days = plan["payload"]["days"]
    assert len(days) == 14 and any(s["activity"] == "Mock exam" for d in days for s in d["sessions"])
    assert all(d["minutes"] <= 180 for d in days[:-2])
    bad = client.post(f"/api/courses/{course['id']}/plan", json={"exam_date": "2020-01-01"})
    assert bad.status_code == 400


def test_artifacts_listing_and_delete(course):
    arts = client.get(f"/api/courses/{course['id']}/artifacts").json()
    kinds = {a["kind"] for a in arts}
    assert {"exam", "mcq_set", "flashcard_deck", "summary", "plan", "past_paper_analysis"} <= kinds
    aid = arts[-1]["id"]
    assert client.delete(f"/api/artifacts/{aid}").json()["ok"]
    assert client.get(f"/api/artifacts/{aid}").status_code == 404

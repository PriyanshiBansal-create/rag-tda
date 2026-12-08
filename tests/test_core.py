"""Unit tests for the deterministic core: extraction, chunking, BM25, fusion, JSON repair, SM-2, exam allocation."""
from collections import Counter
from pathlib import Path

import pytest

from app.ingestion.chunker import chunk_pages
from app.ingestion.extractors import ExtractionError, Page, clean_text, extract, strip_repeated_lines
from app.llm.jsonutil import parse_json
from app.retrieval.bm25 import BM25, tokenize
from app.services.exam import _rescale, apportion, plan_slots, preset, total_marks
from app.services.learning import sm2

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data"


def test_pptx_keeps_slide_titles_and_numbers():
    ex = extract(SAMPLE / "OS_Unit1_Process_Management.pptx")
    titles = [p.title for p in ex.pages]
    assert "Round Robin (RR)" in titles
    assert all(p.kind == "slide" for p in ex.pages)
    rr = next(p for p in ex.pages if p.title == "Round Robin (RR)")
    assert rr.number == 9 and "time quantum" in rr.text


def test_pdf_slides_detected_and_footer_removed():
    ex = extract(SAMPLE / "OS_Unit2_Memory_Management.pdf")
    assert ex.pages[0].kind == "slide"
    assert not any("Dept. of Computer Science" in p.text for p in ex.pages)
    assert ex.pages[1].title == "Paging"


def test_unsupported_and_empty_files(tmp_path):
    bad = tmp_path / "x.ppt"
    bad.write_bytes(b"junk")
    with pytest.raises(ExtractionError, match="pptx"):
        extract(bad)
    empty = tmp_path / "e.txt"
    empty.write_text("   ")
    with pytest.raises(ExtractionError):
        extract(empty)


def test_clean_text_dehyphenates_and_normalises_bullets():
    assert clean_text("pro-\ncess  is\n▪ item") == "process is\n- item"


def test_strip_repeated_lines_removes_boilerplate():
    pages = [Page(i, f"Slide body about idea {chr(64 + i)}\nExample {i % 2 + 1}\nUniversity Logo\nDept. of CSE {i}\n{i}")
             for i in range(1, 7)]
    strip_repeated_lines(pages)
    assert all("University Logo" not in p.text and "Dept. of CSE" not in p.text for p in pages)
    # genuine numbered content survives even though it repeats
    assert pages[2].text == "Slide body about idea C\nExample 2"


def test_chunker_splits_long_and_merges_tiny():
    long_text = " ".join(f"Sentence number {i} explains a concept." for i in range(200))
    pages = [Page(1, "Title only"), Page(2, "Tiny too"), Page(3, long_text, "Long"), Page(4, "word " * 60, "Mid")]
    chunks = chunk_pages(pages, target_words=100, overlap_words=20)
    assert chunks[0].page_start == 1 and chunks[0].page_end == 2  # tiny pages merged
    long_chunks = [c for c in chunks if c.heading == "Long"]
    assert len(long_chunks) > 3 and all(c.words <= 140 for c in long_chunks)
    # overlap: consecutive pieces share text
    assert set(long_chunks[0].text.split()[-10:]) & set(long_chunks[1].text.split()[:30])


def test_bm25_ranks_exact_term_first():
    docs = ["Round robin uses a time quantum", "Paging uses frames and pages", "Segmentation uses segments"]
    scores = BM25(docs).scores("what is a time quantum")
    assert max(range(3), key=lambda i: scores[i]) == 0
    assert "the" not in tokenize("the process")


@pytest.mark.parametrize("raw", [
    '{"a": 1}', '```json\n{"a": 1}\n```', 'Sure! Here it is: {"a": 1} hope it helps', '{"a": 1,}',
])
def test_parse_json_recovers(raw):
    assert parse_json(raw) == {"a": 1}


def test_parse_json_raises_on_garbage():
    with pytest.raises(ValueError):
        parse_json("no json here")


def test_sm2_intervals_grow_and_reset():
    e, i, r = sm2(2.5, 0, 0, 4)
    assert (i, r) == (1.0, 1)
    e, i, r = sm2(e, i, r, 4)
    assert i == 6.0
    e2, i2, r2 = sm2(e, i, r, 5)
    assert i2 > 6.0 and e2 >= e
    e3, i3, r3 = sm2(e2, i2, r2, 1)
    assert r3 == 0 and i3 < 0.01 and e3 < e2


def test_apportion_covers_all_topics_and_respects_weight():
    topics = [{"name": "A", "weight": 5}, {"name": "B", "weight": 1}, {"name": "C", "weight": 3}]
    tickets = apportion(topics, 10)
    c = Counter(tickets)
    assert len(tickets) == 10 and set(c) == {"A", "B", "C"}
    assert c["A"] > c["C"] > c["B"]


def test_plan_slots_end_sem_either_or():
    bp = preset("end")
    topics = [{"name": f"T{i}", "weight": 3} for i in range(12)]
    slots = plan_slots(bp, topics, {})
    assert total_marks(bp) == 100
    part_b = [s for s in slots if s["section"] == 1]
    assert len(part_b) == 10 and {s["alt"] for s in part_b} == {"a", "b"}
    # within a section no topic repeats when there are enough topics
    for si in range(3):
        names = [s["topic"] for s in slots if s["section"] == si]
        assert len(names) == len(set(names))


def test_rescale_marks_sum_exactly():
    items = [{"marks": 1}, {"marks": 1}, {"marks": 1}]
    _rescale(items, "marks", 5)
    assert sum(i["marks"] for i in items) == 5

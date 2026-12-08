"""Retrieval evaluation: does the right slide come back for a student's question?

For each passage in the corpus we create a question whose answer lives in that passage
(an LLM writes a natural, paraphrased student question when one is configured; offline it
falls back to a key sentence with the title removed). Then we measure:

  Hit@k  – share of questions whose source passage is in the top-k results
  MRR    – mean reciprocal rank of the source passage

and compare keyword-only (BM25) against hybrid retrieval (BM25 + dense + RRF).

    python scripts/eval_retrieval.py                 # sample OS course
    python scripts/eval_retrieval.py --files a.pdf b.pptx --k 5
"""
from __future__ import annotations

import argparse
import os
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="slcm-eval-"))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.ingestion.pipeline import process_document, sha256_of  # noqa: E402
from app.llm.client import LLMError, llm  # noqa: E402
from app.retrieval import embeddings  # noqa: E402
from app.retrieval.index import CourseIndex  # noqa: E402

QUESTION_PROMPT = (
    "Write ONE question a student might ask whose answer is in this lecture passage. Paraphrase: do not copy "
    "phrases from the passage. Output only the question.\n\nPassage:\n{text}"
)


def make_question(chunk: dict) -> str:
    if not settings.is_mock:
        try:
            return llm.chat([{"role": "user", "content": QUESTION_PROMPT.format(text=chunk["text"][:1500])}],
                            task="eval_q", temperature=0.7, max_tokens=80).strip()
        except LLMError as exc:
            print("LLM unavailable, using offline questions:", exc)
    sents = [s for s in chunk["text"].replace("\n", " ").split(". ") if len(s.split()) > 6]
    return random.Random(chunk["id"]).choice(sents) if sents else chunk["text"][:120]


def evaluate(idx: CourseIndex, qa: list[tuple[str, str]], k: int) -> dict:
    hits, rr, t0 = 0, 0.0, time.time()
    for q, cid in qa:
        ids = [h.chunk["id"] for h in idx.search(q, k=max(k, 10), kinds=None)]
        if cid in ids[:k]:
            hits += 1
        if cid in ids:
            rr += 1 / (ids.index(cid) + 1)
    n = len(qa) or 1
    return {"hit@k": hits / n, "mrr": rr / n, "ms_per_query": 1000 * (time.time() - t0) / n}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="*", type=Path)
    ap.add_argument("--k", type=int, default=5)
    args = ap.parse_args()
    files = args.files or sorted((ROOT / "sample_data").glob("OS_Unit*"))

    db.init_db()
    cid = db.new_id("crs_")
    db.insert("courses", {"id": cid, "name": "eval", "code": "", "description": "", "outcomes": [], "created_at": db.now()})
    for f in files:
        did = db.new_id("doc_")
        db.insert("documents", {"id": did, "course_id": cid, "filename": f.name, "stored_path": str(f), "kind": "material",
                                "status": "processing", "sha256": sha256_of(f), "created_at": db.now()})
        process_document(did)

    lexical = CourseIndex.load(cid)
    chunks = [c for c in lexical.chunks if c["words"] >= 15]
    print(f"{len(files)} files, {len(chunks)} passages. Writing questions with: {settings.llm_provider}")
    qa = [(make_question(c), c["id"]) for c in chunks]

    emb = embeddings.get_embedder()
    results = {}
    if emb is not None:
        results[f"hybrid (BM25 + {emb.name})"] = evaluate(lexical, qa, args.k)  # loaded with vectors
    lexical.vectors = None
    saved = embeddings._embedder
    embeddings._embedder, embeddings._embedder_failed = None, True  # force keyword-only
    results["keyword only (BM25)"] = evaluate(lexical, qa, args.k)
    embeddings._embedder, embeddings._embedder_failed = saved, False

    print(f"\n{'method':45} {'hit@' + str(args.k):>8} {'MRR':>6} {'ms/q':>6}")
    for name, r in results.items():
        print(f"{name:45} {r['hit@k']:8.1%} {r['mrr']:6.3f} {r['ms_per_query']:6.1f}")
    if emb is None:
        print("\n(Dense embeddings unavailable here, so only BM25 was measured.)")


if __name__ == "__main__":
    main()

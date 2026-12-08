"""FastAPI application entrypoint: `uvicorn app.main:app --reload` or `python run.py`."""
from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .api import courses, study
from .config import ROOT_DIR, settings
from .retrieval.embeddings import get_embedder

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="RAG-SLCM", version="1.0.0",
              description="Retrieval-Augmented Generation for Student Learning and Course Management")
db.init_db()
app.include_router(courses.router)
app.include_router(study.router)


@app.get("/api/health")
def health():
    emb = get_embedder()
    return {"status": "ok", **settings.public_dict(), "dense_retrieval": emb is not None,
            "embedding_dim": emb.dim if emb else None}


FRONTEND = ROOT_DIR / "frontend"
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND / "index.html")

"""Dense embedding backends.

Default: FastEmbed (ONNX runtime, CPU-only, no PyTorch) with BAAI/bge-small-en-v1.5
— small (~130 MB), fast and strong on retrieval benchmarks for its size.
If the model can't be loaded (offline, install issues) the system degrades
gracefully to BM25-only retrieval instead of failing.
"""
from __future__ import annotations

import logging
import threading

import numpy as np

from ..config import settings

log = logging.getLogger(__name__)


class Embedder:
    name = "none"
    dim = 0

    def embed_documents(self, texts: list[str]) -> np.ndarray:  # pragma: no cover - interface
        raise NotImplementedError

    def embed_query(self, text: str) -> np.ndarray:  # pragma: no cover - interface
        raise NotImplementedError


class FastEmbedEmbedder(Embedder):
    def __init__(self, model_name: str) -> None:
        from fastembed import TextEmbedding  # type: ignore

        self.model = TextEmbedding(model_name=model_name, cache_dir=str(settings.data_dir / "models"))
        self.name = model_name
        self.dim = len(next(iter(self.model.embed(["probe"]))))

    @staticmethod
    def _norm(m: np.ndarray) -> np.ndarray:
        n = np.linalg.norm(m, axis=-1, keepdims=True)
        return (m / np.clip(n, 1e-12, None)).astype(np.float32)

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return self._norm(np.array(list(self.model.passage_embed(texts, batch_size=32))))

    def embed_query(self, text: str) -> np.ndarray:
        return self._norm(np.array(list(self.model.query_embed([text])))[0])


class Reranker:
    """Optional cross-encoder reranker (more accurate, slower)."""

    def __init__(self, model_name: str) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder  # type: ignore

        self.model = TextCrossEncoder(model_name=model_name, cache_dir=str(settings.data_dir / "models"))

    def score(self, query: str, docs: list[str]) -> list[float]:
        return [float(s) for s in self.model.rerank(query, docs)]


_lock = threading.Lock()
_embedder: Embedder | None = None
_embedder_failed = False
_reranker: Reranker | None = None
_reranker_failed = False


def get_embedder() -> Embedder | None:
    global _embedder, _embedder_failed
    if settings.embedding_backend in {"none", "off", "bm25"} or _embedder_failed:
        return None
    if _embedder is not None:
        return _embedder
    with _lock:
        if _embedder is None and not _embedder_failed:
            try:
                _embedder = FastEmbedEmbedder(settings.embedding_model)
                log.info("Loaded embedding model %s (dim=%d)", _embedder.name, _embedder.dim)
            except Exception as exc:  # pragma: no cover - environment dependent
                _embedder_failed = True
                log.warning("Dense embeddings unavailable (%s). Falling back to BM25-only retrieval.", exc)
    return _embedder


def get_reranker() -> Reranker | None:
    global _reranker, _reranker_failed
    if not settings.reranker_enabled or _reranker_failed:
        return None
    if _reranker is None:
        with _lock:
            if _reranker is None and not _reranker_failed:
                try:
                    _reranker = Reranker(settings.reranker_model)
                except Exception as exc:  # pragma: no cover
                    _reranker_failed = True
                    log.warning("Reranker unavailable (%s); continuing without it.", exc)
    return _reranker

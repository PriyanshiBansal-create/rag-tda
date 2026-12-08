"""Tiny in-process job runner for long LLM tasks (exam papers, topic maps, ...).

The client starts a job, then polls `/api/jobs/{id}` for progress messages and
the final result. That avoids HTTP timeouts on multi-call generations and lets
the UI show honest progress ("Writing Section B (2/3)").
"""
from __future__ import annotations

import logging
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .llm.client import LLMError

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="job")
_jobs: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


class Progress:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id

    def __call__(self, message: str, fraction: float | None = None) -> None:
        with _lock:
            job = _jobs[self.job_id]
            job["message"] = message
            if fraction is not None:
                job["progress"] = max(0.0, min(1.0, fraction))


def submit(kind: str, fn: Callable[..., Any], *args, **kwargs) -> str:
    job_id = uuid.uuid4().hex[:12]
    with _lock:
        _jobs[job_id] = {"id": job_id, "kind": kind, "status": "running", "message": "Starting…",
                         "progress": 0.0, "result": None, "error": None, "started": time.time()}

    def run() -> None:
        try:
            result = fn(*args, progress=Progress(job_id), **kwargs)
            with _lock:
                _jobs[job_id].update(status="done", result=result, progress=1.0, message="Done")
        except (LLMError, ValueError) as exc:
            with _lock:
                _jobs[job_id].update(status="failed", error=str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            log.error("Job %s failed:\n%s", kind, traceback.format_exc())
            with _lock:
                _jobs[job_id].update(status="failed", error=f"{type(exc).__name__}: {exc}")

    _pool.submit(run)
    _gc()
    return job_id


def get(job_id: str) -> dict | None:
    with _lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None


def _gc(max_age: float = 3600) -> None:
    cutoff = time.time() - max_age
    with _lock:
        for jid in [j for j, v in _jobs.items() if v["started"] < cutoff and v["status"] != "running"]:
            _jobs.pop(jid, None)

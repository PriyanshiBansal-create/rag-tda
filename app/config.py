"""Central configuration, loaded from environment variables / a .env file.

Every knob lives here so the rest of the code never reads os.environ directly.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv is optional at runtime
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


ROOT_DIR = Path(__file__).resolve().parent.parent

# Provider presets for any OpenAI-compatible chat endpoint.
# Provider presets for any OpenAI-compatible chat endpoint (checked December 2026).
# Providers retire models regularly: override with LLM_MODEL in .env when a default disappears.
PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "model": "gemini-3.6-flash"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-6-luna"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-oss-120b"},
    "ollama": {"base_url": "http://localhost:11434/v1", "model": "llama3.1:8b"},
    "mock": {"base_url": "", "model": "mock"},
}


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name, "1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    # --- LLM -------------------------------------------------------------
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "mock").lower())
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL"))
    llm_temperature: float = field(default_factory=lambda: float(_env("LLM_TEMPERATURE", "0.2")))
    llm_max_tokens: int = field(default_factory=lambda: _env_int("LLM_MAX_TOKENS", 8192))
    llm_timeout: int = field(default_factory=lambda: _env_int("LLM_TIMEOUT", 120))

    # --- Retrieval ---------------------------------------------------------
    embedding_backend: str = field(default_factory=lambda: _env("EMBEDDING_BACKEND", "fastembed").lower())
    embedding_model: str = field(default_factory=lambda: _env("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"))
    reranker_enabled: bool = field(default_factory=lambda: _env_bool("RERANKER_ENABLED", False))
    reranker_model: str = field(
        default_factory=lambda: _env("RERANKER_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2")
    )
    chunk_target_words: int = field(default_factory=lambda: _env_int("CHUNK_TARGET_WORDS", 220))
    chunk_overlap_words: int = field(default_factory=lambda: _env_int("CHUNK_OVERLAP_WORDS", 40))
    top_k: int = field(default_factory=lambda: _env_int("TOP_K", 6))
    # Below this fused relevance the answer is flagged as weakly grounded.
    min_relevance: float = field(default_factory=lambda: float(_env("MIN_RELEVANCE", "0.25")))

    # --- Storage -----------------------------------------------------------
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(ROOT_DIR / "data"))))
    max_upload_mb: int = field(default_factory=lambda: _env_int("MAX_UPLOAD_MB", 50))

    def __post_init__(self) -> None:
        preset = PROVIDER_PRESETS.get(self.llm_provider, {})
        if not self.llm_base_url:
            self.llm_base_url = preset.get("base_url", "")
        if not self.llm_model:
            self.llm_model = preset.get("model", "")
        if self.llm_provider == "ollama" and not self.llm_api_key:
            self.llm_api_key = "ollama"  # Ollama ignores the key but the client needs one.
        if self.llm_provider not in PROVIDER_PRESETS and not self.llm_base_url:
            raise SystemExit(
                f"Unknown LLM_PROVIDER '{self.llm_provider}'. Use one of {', '.join(PROVIDER_PRESETS)}, "
                "or set LLM_BASE_URL and LLM_MODEL for another OpenAI-compatible server."
            )
        # A relative DATA_DIR (e.g. ./data) is relative to the project folder, not to wherever
        # the server happened to be started from.
        if not self.data_dir.is_absolute():
            self.data_dir = (ROOT_DIR / self.data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "uploads").mkdir(exist_ok=True)
        (self.data_dir / "vectors").mkdir(exist_ok=True)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "slcm.sqlite3"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def vector_db_dir(self) -> Path:
        return self.data_dir / "vectors"

    @property
    def is_mock(self) -> bool:
        return self.llm_provider == "mock"

    def public_dict(self) -> dict:
        """Safe-to-expose summary (never includes the API key)."""
        return {
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model,
            "embedding_backend": self.embedding_backend,
            "embedding_model": self.embedding_model,
            "reranker_enabled": self.reranker_enabled,
            "top_k": self.top_k,
            "has_api_key": bool(self.llm_api_key),
        }


settings = Settings()

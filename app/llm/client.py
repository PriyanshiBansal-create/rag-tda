"""Provider-agnostic LLM client.

Any OpenAI-compatible endpoint works (Groq, OpenAI, Gemini, OpenRouter, Ollama,
LM Studio, vLLM). `LLM_PROVIDER=mock` runs a deterministic offline model so the
whole app, demo and test-suite work with no API key.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Iterator

from ..config import settings
from .jsonutil import parse_json

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """User-presentable LLM failure."""


def _friendly(exc: Exception) -> LLMError:
    name = type(exc).__name__
    msg = str(exc)
    if "AuthenticationError" in name or "401" in msg:
        return LLMError("The LLM provider rejected the API key. Check LLM_API_KEY in your .env file.")
    if "RateLimit" in name or "429" in msg:
        return LLMError("The LLM provider is rate-limiting requests. Wait a moment and try again.")
    if "NotFound" in name or "404" in msg:
        return LLMError(f"Model '{settings.llm_model}' was not found at the provider. Check LLM_MODEL.")
    if "Connection" in name or "Timeout" in name:
        return LLMError(
            f"Could not reach the LLM at {settings.llm_base_url}. Is it running / is the network up?"
        )
    return LLMError(f"LLM request failed: {msg[:300]}")


_THINK = re.compile(r"<think>.*?(</think>|$)", re.S | re.I)
_CONTROL = re.compile(r"<\|[a-z_]+\|>")
EMPTY_ANSWER = (
    "The model returned no answer text. Reasoning models can spend their whole output budget thinking: "
    "increase LLM_MAX_TOKENS in .env (e.g. 16000) or choose a non-reasoning model."
)


def strip_reasoning(text: str) -> str:
    """Remove <think>…</think> blocks (also unclosed ones) and chat-template control tokens."""
    return _CONTROL.sub("", _THINK.sub("", text or "")).strip()


class LLM:
    """Thin wrapper that adapts to provider quirks instead of hard-coding one API dialect."""

    def __init__(self) -> None:
        self._client = None
        self.json_mode_supported = True
        self.use_max_completion_tokens = False  # newer OpenAI models reject max_tokens
        self.send_temperature = True            # some reasoning models only allow the default

    # ------------------------------------------------------------------ plumbing
    @property
    def client(self):
        if self._client is None:
            if not settings.llm_api_key and settings.llm_provider not in {"ollama"}:
                raise LLMError(
                    f"No API key set for provider '{settings.llm_provider}'. Add LLM_API_KEY to .env "
                    "and restart (or set LLM_PROVIDER=mock to try the app offline)."
                )
            from openai import OpenAI  # imported lazily so mock mode needs no network libs

            self._client = OpenAI(
                api_key=settings.llm_api_key or "none",
                base_url=settings.llm_base_url or None,
                timeout=settings.llm_timeout,
                max_retries=2,
            )
        return self._client

    def _create(self, messages: list[dict], *, temperature: float | None, max_tokens: int | None,
                stream: bool = False, json_mode: bool = False):
        """One completion call, transparently adapting to parameters the provider rejects."""
        for _ in range(5):
            kwargs: dict = {"model": settings.llm_model, "messages": messages}
            if self.send_temperature:
                kwargs["temperature"] = settings.llm_temperature if temperature is None else temperature
            kwargs["max_completion_tokens" if self.use_max_completion_tokens else "max_tokens"] = (
                max_tokens or settings.llm_max_tokens)
            if json_mode and self.json_mode_supported:
                kwargs["response_format"] = {"type": "json_object"}
            if stream:
                kwargs["stream"] = True
            try:
                return self.client.chat.completions.create(**kwargs)
            except LLMError:
                raise
            except Exception as exc:
                msg = str(exc).lower()
                if "max_tokens" in msg and "max_completion_tokens" in msg and not self.use_max_completion_tokens:
                    self.use_max_completion_tokens = True
                    continue
                if "temperature" in msg and any(w in msg for w in ("unsupported", "not support", "only the default")) \
                        and self.send_temperature:
                    self.send_temperature = False
                    continue
                if "response_format" in kwargs and "json_validate_failed" in msg:
                    json_mode = False  # the model produced invalid JSON: retry this call in plain mode
                    continue
                if "response_format" in kwargs and ("response_format" in msg or "json_object" in msg):
                    self.json_mode_supported = False  # provider has no JSON mode at all
                    continue
                raise _friendly(exc) from exc
        raise LLMError("The LLM provider kept rejecting the request parameters.")

    # ------------------------------------------------------------------ API
    def chat(self, messages: list[dict], *, task: str = "chat", temperature: float | None = None,
             max_tokens: int | None = None) -> str:
        if settings.is_mock:
            from .mock import mock_respond

            return mock_respond(task, messages)
        t0 = time.time()
        resp = self._create(messages, temperature=temperature, max_tokens=max_tokens)
        log.info("LLM %s took %.1fs", task, time.time() - t0)
        text = strip_reasoning(resp.choices[0].message.content or "")
        if not text:
            raise LLMError(EMPTY_ANSWER)
        return text

    def stream(self, messages: list[dict], *, task: str = "chat", temperature: float | None = None) -> Iterator[str]:
        if settings.is_mock:
            from .mock import mock_respond

            text = mock_respond(task, messages)
            for i in range(0, len(text), 12):
                time.sleep(0.005)
                yield text[i : i + 12]
            return
        stream = self._create(messages, temperature=temperature, max_tokens=None, stream=True)
        emitted = False
        try:
            for piece in _hide_thinking(
                e.choices[0].delta.content for e in stream
                if e.choices and e.choices[0].delta and e.choices[0].delta.content
            ):
                piece = _CONTROL.sub("", piece)
                if not emitted:
                    piece = piece.lstrip()
                if piece:
                    emitted = True
                    yield piece
        except LLMError:
            raise
        except Exception as exc:
            raise _friendly(exc) from exc
        if not emitted:
            raise LLMError(EMPTY_ANSWER)

    def json(self, messages: list[dict], *, task: str, temperature: float | None = None,
             max_tokens: int | None = None, retries: int = 1):
        """Ask for JSON; repair and retry on malformed output."""
        if settings.is_mock:
            from .mock import mock_respond

            return parse_json(mock_respond(task, messages))
        attempt_msgs = list(messages)
        last_err: Exception | None = None
        for _ in range(retries + 1):
            resp = self._create(attempt_msgs, temperature=temperature, max_tokens=max_tokens, json_mode=True)
            raw = resp.choices[0].message.content or ""
            text = strip_reasoning(raw)
            if not text:
                raise LLMError(EMPTY_ANSWER)
            try:
                return parse_json(text)
            except ValueError as exc:
                last_err = exc
                attempt_msgs = messages + [
                    {"role": "assistant", "content": text[:2000]},
                    {"role": "user", "content": "That was not valid JSON. Reply with ONLY the corrected JSON object."},
                ]
        raise LLMError(f"The model did not return valid JSON for '{task}' ({last_err}). Try again.")


def _hide_thinking(pieces) -> Iterator[str]:
    """Drop <think>…</think> spans from a token stream, even when tags are split across chunks."""
    open_t, close_t = "<think>", "</think>"
    buf, inside = "", False
    for piece in pieces:
        buf += piece
        while True:
            if inside:
                i = buf.find(close_t)
                if i < 0:
                    buf = buf[-(len(close_t) - 1):]
                    break
                buf, inside = buf[i + len(close_t):], False
            else:
                i = buf.find(open_t)
                if i >= 0:
                    if i:
                        yield buf[:i]
                    buf, inside = buf[i + len(open_t):], True
                    continue
                keep = next((k for k in range(len(open_t) - 1, 0, -1) if buf.endswith(open_t[:k])), 0)
                if len(buf) > keep:
                    yield buf[: len(buf) - keep]
                buf = buf[len(buf) - keep:]
                break
    if buf and not inside:
        yield buf


llm = LLM()

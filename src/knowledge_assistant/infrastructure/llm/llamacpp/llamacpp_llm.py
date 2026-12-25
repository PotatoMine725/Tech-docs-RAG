"""Local answer model through `llama-server` (llama.cpp), its OpenAI-style `/v1/chat/completions` endpoint.

Standard library HTTP only (no new dependency). The server is started outside the app for now (the evaluation and the
benchmark start it themselves); starting and stopping it from the app is a later step of the plan (§9).

- `response_schema` set: sent as `response_format: json_schema`, which `llama-server` enforces with a grammar.
- Thinking: `chat_template_kwargs` (default `{"enable_thinking": false}`) and an optional system line come from
  configuration. A leading `<think>...</think>` block that still reaches the content is removed from the answer.
- Failures map to the core LLM errors: no server / timeout / 5xx -> LLMUnavailableError, any other HTTP error or an
  unreadable reply -> LLMRequestError. No retries, no fallback.
- `finish_reason: length` marks the answer as cut (`LLMResponse.cut`); it is still an answer.
- `measure` (PromptMeter, U2) asks the server for its context size (`/props`, the size of one slot) and for the exact
  token count of the same chat request `generate` sends (`/v1/chat/completions/input_tokens`). The reserve is the
  `max_tokens` sent, so an answer reaches its own limit before the context ends.
- `time_to_first_token_ms` is the server's own prompt-processing time (`timings.prompt_ms`), the cost a streamed
  answer would wait before its first word; None when the server does not report it.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from knowledge_assistant.config import LlamaCppSettings, get_llamacpp_settings
from knowledge_assistant.core.exceptions import LLMRequestError, LLMUnavailableError
from knowledge_assistant.core.interfaces.llm import LLMRequest, LLMResponse, PromptSize

_THINK_BLOCK = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL)

Transport = Callable[[str, bytes | None, float], tuple[int, bytes]]  # a body of None is a GET


def _request(url: str, body: bytes | None) -> urllib.request.Request:
    return urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"},
                                  method="GET" if body is None else "POST")


def urllib_transport(url: str, body: bytes | None, timeout_s: float) -> tuple[int, bytes]:
    """POST `body` as JSON, or GET without one; (HTTP status, response body). Connection failures and timeouts raise
    OSError."""
    return _send(urllib.request.urlopen, _request(url, body), timeout_s)


def direct_transport(url: str, body: bytes | None, timeout_s: float) -> tuple[int, bytes]:
    """Like `urllib_transport`, but never through a configured HTTP proxy: for upload projects, whose text must not
    leave this machine (ADR-0011 D14)."""
    return _send(urllib.request.build_opener(urllib.request.ProxyHandler({})).open, _request(url, body), timeout_s)


def _send(open_url: Callable[..., Any], request: urllib.request.Request, timeout_s: float) -> tuple[int, bytes]:
    try:
        with open_url(request, timeout=timeout_s) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def strip_think(text: str) -> str:
    return _THINK_BLOCK.sub("", text, count=1)


class LlamaCppLLM:
    def __init__(
        self,
        settings: LlamaCppSettings | None = None,
        transport: Transport = urllib_transport,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._settings = settings or get_llamacpp_settings()
        self._transport = transport
        self._clock = clock
        self.requests = 0  # HTTP calls made (same accounting attributes as GeminiLLM)
        self.requests_by_model: dict[str, int] = {}
        self.last_timings: dict[str, Any] = {}
        self.last_finish_reason: str | None = None

    @property
    def model(self) -> str:
        return self._settings.model

    def payload(self, request: LLMRequest) -> dict:
        settings = self._settings
        messages = []
        if settings.system_prompt:
            messages.append({"role": "system", "content": settings.system_prompt})
        messages.append({"role": "user", "content": request.prompt})
        body: dict[str, Any] = {
            "model": settings.model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": min(request.max_output_tokens, settings.max_output_tokens),
            "seed": settings.seed,
            "stream": False,
            "cache_prompt": True,  # fixed instructions first in the prompt, so the server reuses that prefix
        }
        if settings.chat_template_kwargs:
            body["chat_template_kwargs"] = settings.chat_template_kwargs
        if request.response_schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {"schema": request.response_schema}}
        return body

    def _call(self, path: str, body: dict | None) -> str:
        """The reply of one endpoint, or the core error for a server that is down or refuses."""
        details = {"model": self._settings.model, "retry_count": 0, "fallback_attempted": False}
        raw_body = None if body is None else json.dumps(body).encode("utf-8")
        try:
            status, raw = self._transport(self._settings.base_url + path, raw_body, self._settings.timeout_s)
        except OSError as error:  # refused, reset, DNS, timeout (TimeoutError and URLError are OSError)
            raise LLMUnavailableError(f"llama-server at {self._settings.base_url} is not reachable (start it, or set "
                                      f"LLAMACPP_URL): {error}",
                                      **details) from error
        text = raw.decode("utf-8", "replace")
        if status >= 500:
            raise LLMUnavailableError(f"llama-server returned HTTP {status}", provider_body=text, **details)
        if status != 200:
            raise LLMRequestError(f"llama-server returned HTTP {status} for {path}", provider_body=text, **details)
        return text

    def _positive_int(self, path: str, body: dict | None, *keys: str) -> int:
        text = self._call(path, body)
        try:
            value = json.loads(text)
            for key in keys:
                value = value[key]
            if type(value) is not int or value < 1:
                raise TypeError(f"{'.'.join(keys)} is not a positive number")
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            raise LLMRequestError(f"cannot count the prompt: unexpected llama-server reply from {path}: {error!r}",
                                  model=self._settings.model, provider_body=text) from error
        return value

    def measure(self, request: LLMRequest) -> PromptSize:
        payload = self.payload(request)
        return PromptSize(
            context_tokens=self._positive_int("/props", None, "default_generation_settings", "n_ctx"),
            prompt_tokens=self._positive_int("/v1/chat/completions/input_tokens", payload, "input_tokens"),
            answer_reserve=payload["max_tokens"],
        )

    def generate(self, request: LLMRequest) -> LLMResponse:
        model = self._settings.model
        self.requests += 1
        self.requests_by_model[model] = self.requests_by_model.get(model, 0) + 1
        start = self._clock()
        body_text = self._call("/v1/chat/completions", self.payload(request))
        latency_ms = (self._clock() - start) * 1000.0
        try:
            data = json.loads(body_text)
            choice = data["choices"][0]
            content = choice["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("message.content is not a string")
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
            raise LLMRequestError(f"llama-server reply is not a chat completion: {error}", provider_body=body_text,
                                  model=model) from error
        usage = data.get("usage") or {}
        self.last_timings = data.get("timings") or {}
        self.last_finish_reason = choice.get("finish_reason")
        prompt_ms = self.last_timings.get("prompt_ms")
        return LLMResponse(
            text=strip_think(content),
            model_used=model,
            retry_count=0,
            fallback_used=False,
            prompt_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            latency_ms=latency_ms,
            time_to_first_token_ms=float(prompt_ms) if isinstance(prompt_ms, (int, float)) else None,
            cut=self.last_finish_reason == "length",
        )

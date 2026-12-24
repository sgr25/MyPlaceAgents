"""Thin Gemini client: validated JSON, retries, per-scenario limits and a response cache."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from src.cache import ResponseCache
from src.config import DEFAULT_THINKING, AppConfig
from src.errors import (
    ERR_CIRCUIT_BREAKER_TRIPPED,
    ERR_DAILY_QUOTA,
    ERR_LLM_API_FATAL,
    ERR_LLM_API_TRANSIENT,
    ERR_LLM_OUTPUT_TRUNCATED,
    ERR_LLM_SCHEMA_VIOLATION,
    ERR_RETRY_LIMIT,
    TripQuestError,
)

T = TypeVar("T", bound=BaseModel)
GenerateFn = Callable[..., str]
SleepFn = Callable[[float], None]
ClockFn = Callable[[], float]

TRANSIENT_STATUS = {429, 500, 502, 503, 504}
BACKOFF_SECONDS = (30.0, 60.0)
DAILY_QUOTA = re.compile(r"per\s?day|daily|quota_exceeded", re.I)
log = logging.getLogger("tripquest.llm")

# What the SDK documents as supported in response_json_schema.
SCHEMA_KEYWORDS = {
    "$id", "$defs", "$ref", "$anchor", "type", "format", "title", "description", "enum",
    "items", "prefixItems", "minItems", "maxItems", "minimum", "maximum", "anyOf", "oneOf",
    "properties", "additionalProperties", "required", "propertyOrdering",
}


def _supported(node: Any) -> Any:
    if isinstance(node, list):
        return [_supported(item) for item in node]
    if not isinstance(node, dict):
        return node
    kept = {}
    for key, value in node.items():
        if key not in SCHEMA_KEYWORDS or ("$ref" in node and not key.startswith("$")):
            continue
        if key in ("properties", "$defs"):  # their keys are names, not keywords
            kept[key] = {name: _supported(item) for name, item in value.items()}
        else:
            kept[key] = _supported(value)
    return kept


def api_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """The schema as the API accepts it. Pydantic still validates against the full one."""
    return _supported(schema.model_json_schema())


@dataclass(frozen=True)
class CallRecord:
    """One answer of the API: what was sent and what it cost. None: the API did not say."""

    model: str
    thinking_level: str
    finish_reason: str | None
    input_tokens: int | None
    thinking_tokens: int | None
    output_tokens: int | None


@dataclass(frozen=True)
class RequestRecord:
    """One HTTP request, answered or not. Never holds an error message (SPEC §7)."""

    seconds: float  # without the wait before a retry
    outcome: str  # "answered", the status code, or the exception name without one


def _status_code(exc: BaseException) -> int | None:
    for attr in ("status_code", "code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    return None


def _is_timeout(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    return "timeout" in name or isinstance(exc, TimeoutError)


def _is_transient(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TransportError, ConnectionError)):
        return True  # the request never got an answer
    return _is_timeout(exc) or _status_code(exc) in TRANSIENT_STATUS


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    return stripped


class LLMClient:
    def __init__(
        self,
        generate_fn: GenerateFn | None = None,
        sleep_fn: SleepFn | None = None,
        config: AppConfig | None = None,
        max_logical_calls: int | None = None,
        max_http_retries: int | None = None,
        temperature: float | None = None,
        timeout_sec: float | None = None,
        model: str | None = None,
        cache: ResponseCache | None = None,
        thinking_level: str | None = None,
        schema_retries: int = 1,
        clock_fn: ClockFn | None = None,
    ) -> None:
        self._config = config
        self._sleep = sleep_fn or time.sleep
        self._clock = clock_fn or time.monotonic
        self.schema_retries = schema_retries
        def limit(value: int | None, name: str, default: int) -> int:
            if value is not None:
                return value
            return getattr(config, name) if config else default

        self.max_logical_calls = limit(max_logical_calls, "max_logical_calls_per_scenario", 15)
        self.max_http_retries = limit(max_http_retries, "max_http_retries_per_scenario", 8)
        self.cache = cache
        self.new_scenario()
        if temperature is None:
            temperature = config.temperature if config else 0.2
        if timeout_sec is None:
            timeout_sec = config.llm_timeout_sec if config else 300.0
        self.temperature = temperature
        self.timeout_sec = timeout_sec
        self.thinking_level = (
            thinking_level or (config.thinking_level if config else None) or DEFAULT_THINKING
        )
        self._explicit_thinking = thinking_level
        self.model = model or (config.gemini_model if config else "gemini-3.8-flash")
        self._generate_fn = generate_fn or self._sdk_generate

    def new_scenario(self) -> None:
        """Counters are per scenario."""
        self.logical_calls = 0
        self.http_attempts = 0
        self.http_retries = 0
        self.cache_hits = 0
        self.call_records: list[CallRecord] = []
        self.request_records: list[RequestRecord] = []
        self.http_errors: list[str] = []  # status code, or the exception name without one

    def _log_counters(self) -> None:
        log.info(
            "llm counters: logical_calls=%d/%d http_retries=%d/%d http_attempts=%d cache_hits=%d",
            self.logical_calls, self.max_logical_calls,
            self.http_retries, self.max_http_retries,
            self.http_attempts, self.cache_hits,
        )

    def _sdk_generate(self, prompt: str, **kwargs: Any) -> str:
        from google import genai
        from google.genai import types

        if self._config is None or not self._config.gemini_api_key:
            raise TripQuestError(ERR_LLM_API_FATAL, "LLM client is not configured")
        client = genai.Client(
            api_key=self._config.gemini_api_key,
            http_options=types.HttpOptions(
                timeout=int(kwargs.get("timeout_sec", self.timeout_sec) * 1000),
                # Retries happen in _call_once, so every request is counted there.
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        model = kwargs.get("model", self.model)
        thinking_level = kwargs.get("thinking_level", self.thinking_level)
        config_kwargs: dict[str, Any] = {
            "temperature": kwargs.get("temperature", self.temperature),
            "response_mime_type": "application/json",
            "response_json_schema": api_schema(kwargs["response_schema"]),
            "thinking_config": types.ThinkingConfig(thinking_level=thinking_level),
        }
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        candidates = getattr(response, "candidates", None) or []
        finish_reason = candidates[0].finish_reason if candidates else None
        usage = getattr(response, "usage_metadata", None)
        record = CallRecord(
            model=model,
            thinking_level=thinking_level,
            finish_reason=finish_reason.value if finish_reason else None,
            input_tokens=getattr(usage, "prompt_token_count", None),
            thinking_tokens=getattr(usage, "thoughts_token_count", None),
            output_tokens=getattr(usage, "candidates_token_count", None),
        )
        self.call_records.append(record)
        log.info("llm answer: %s", record)
        if finish_reason == types.FinishReason.MAX_TOKENS:
            raise TripQuestError(
                ERR_LLM_OUTPUT_TRUNCATED,
                "the answer was cut off by the token limit",
                raw=response.text or "",
            )
        return response.text or ""

    def _call_once(self, prompt: str, **settings: Any) -> str:
        """One logical call. Transient HTTP errors are retried on a separate budget."""
        if self.logical_calls >= self.max_logical_calls:
            raise TripQuestError(
                ERR_CIRCUIT_BREAKER_TRIPPED,
                f"MAX_LOGICAL_CALLS={self.max_logical_calls} exceeded",
            )
        self.logical_calls += 1
        try:
            return self._send(prompt, **settings)
        finally:
            self._log_counters()

    def _redact(self, text: str) -> str:
        key = self._config.gemini_api_key if self._config else None
        return text.replace(key, "<api-key>") if key else text

    def _record_request(self, began: float, outcome: str) -> None:
        self.request_records.append(RequestRecord(self._clock() - began, outcome))

    def _send(self, prompt: str, **settings: Any) -> str:
        for attempt in range(3):
            self.http_attempts += 1
            began = self._clock()
            try:
                answer = self._generate_fn(
                    prompt,
                    temperature=self.temperature,
                    timeout_sec=self.timeout_sec,
                    **settings,
                )
            except TripQuestError as exc:
                if exc.raw is not None:  # without one, no request was sent
                    self._record_request(began, "answered")
                raise
            except Exception as exc:  # noqa: BLE001 - mapped to stable error codes
                outcome = str(_status_code(exc) or type(exc).__name__)
                self._record_request(began, outcome)
                self.http_errors.append(outcome)
                if _status_code(exc) == 429 and DAILY_QUOTA.search(str(exc)):
                    raise TripQuestError(ERR_DAILY_QUOTA, "daily quota exhausted") from exc
                if not _is_transient(exc) or attempt == 2:
                    code = ERR_LLM_API_TRANSIENT if _is_transient(exc) else ERR_LLM_API_FATAL
                    raise TripQuestError(code, f"LLM failure: {self._redact(str(exc))}") from exc
                if self.http_retries >= self.max_http_retries:
                    raise TripQuestError(
                        ERR_RETRY_LIMIT, f"MAX_HTTP_RETRIES={self.max_http_retries} exceeded"
                    ) from exc
                self.http_retries += 1
                self._sleep(BACKOFF_SECONDS[attempt])
            else:
                self._record_request(began, "answered")
                return answer
        raise AssertionError("unreachable")

    def _parse(self, raw: str, schema: type[T]) -> T:
        payload = json.loads(_strip_fences(raw))
        return schema.model_validate(payload)

    def settings_for(self, role: str | None) -> tuple[str, str]:
        """(model, thinking level) of an agent."""
        if role and self._config:
            thinking = self._explicit_thinking or self._config.thinking_for(role)
            return self._config.model_for(role), thinking
        return self.model, self.thinking_level

    def generate_structured(self, prompt: str, schema: type[T], role: str | None = None) -> T:
        """`role` picks the model and thinking level of that agent."""
        model, thinking = self.settings_for(role)
        settings = {"model": model, "thinking_level": thinking, "response_schema": schema}
        key = None
        if self.cache:
            key = self.cache.key(
                model,
                prompt,
                self.temperature,
                schema.model_json_schema(),
                thinking,
            )
            cached = self.cache.get(key)
            if cached is not None:
                try:
                    result = self._parse(cached, schema)
                except ValueError:
                    pass  # a damaged entry is a miss
                else:
                    self.cache_hits += 1
                    self._log_counters()
                    return result
        request = prompt
        for retries_left in range(self.schema_retries, -1, -1):
            raw = self._call_once(request, **settings)
            try:
                result = self._parse(raw, schema)
            except ValueError as invalid:
                if not retries_left:
                    raise TripQuestError(
                        ERR_LLM_SCHEMA_VIOLATION,
                        f"structured output failed schema validation: {invalid}",
                        raw=raw,
                    ) from invalid
                request = (
                    f"{prompt}\n\nThe previous response was invalid: {invalid}\n"
                    f"Return ONLY valid JSON for this schema:\n{schema.model_json_schema()}"
                )
            else:
                if self.cache and key:
                    self.cache.put(key, raw)
                return result
        raise AssertionError("unreachable")

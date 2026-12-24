"""Stable error codes for The Trip Quest."""

from __future__ import annotations

ERR_CONFIG_MISSING_KEY = "ERR_CONFIG_MISSING_KEY"
ERR_WORLD_SCHEMA_INVALID = "ERR_WORLD_SCHEMA_INVALID"
ERR_LLM_API_TRANSIENT = "ERR_LLM_API_TRANSIENT"
ERR_LLM_API_FATAL = "ERR_LLM_API_FATAL"
ERR_LLM_SCHEMA_VIOLATION = "ERR_LLM_SCHEMA_VIOLATION"
ERR_CIRCUIT_BREAKER_TRIPPED = "ERR_CIRCUIT_BREAKER_TRIPPED"
ERR_ALTERNATIVES_INSUFFICIENT = "ERR_ALTERNATIVES_INSUFFICIENT"
ERR_RETRY_LIMIT = "ERR_RETRY_LIMIT"
ERR_DAILY_QUOTA = "ERR_DAILY_QUOTA"
ERR_LLM_OUTPUT_TRUNCATED = "ERR_LLM_OUTPUT_TRUNCATED"
ERR_NOT_CONVERGED = "ERR_NOT_CONVERGED"
ERR_OUTPUT_REJECTED = "ERR_OUTPUT_REJECTED"


class TripQuestError(Exception):
    """`raw`: the model's text, when the error is about an answer that did arrive."""

    def __init__(self, code: str, message: str, raw: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.raw = raw

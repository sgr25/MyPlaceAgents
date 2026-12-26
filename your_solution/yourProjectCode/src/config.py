"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from src.errors import ERR_CONFIG_MISSING_KEY, TripQuestError

DEFAULT_MODEL = "gemini-3.8-flash"
ROLE_ENV = {
    "travel_agent": "MODEL_TRAVEL_AGENT",
    "budget": "MODEL_BUDGET",
    "itinerary": "MODEL_ITINERARY",
}
DEFAULT_THINKING = "low"  # part of the cache key (SPEC §7)


@dataclass(frozen=True)
class AppConfig:
    gemini_api_key: str | None
    gemini_model: str
    role_models: dict[str, str]
    temperature: float = 0.2
    llm_timeout_sec: float = 300.0
    max_logical_calls_per_scenario: int = 15
    max_http_retries_per_scenario: int = 8
    max_rounds: int = 3
    inter_scenario_sleep_sec: float = 1.0
    thinking_level: str | None = None  # overrides every role when set

    def model_for(self, role: str) -> str:
        return self.role_models.get(role) or self.gemini_model

    def thinking_for(self, role: str) -> str:
        """Every role has the same level today."""
        return self.thinking_level or DEFAULT_THINKING


def load_config(
    env_file: str | Path | None = ".env",
    require_api_key: bool = False,
) -> AppConfig:
    if env_file:
        load_dotenv(env_file, override=False)

    api_key = os.getenv("GEMINI_API_KEY") or None
    if require_api_key and not api_key:
        raise TripQuestError(ERR_CONFIG_MISSING_KEY, "GEMINI_API_KEY is missing")

    default_model = os.getenv("GEMINI_MODEL") or DEFAULT_MODEL
    role_models = {
        role: os.getenv(env_name) or default_model for role, env_name in ROLE_ENV.items()
    }
    timeout_raw = os.getenv("LLM_TIMEOUT_SEC")
    sleep_raw = os.getenv("INTER_SCENARIO_SLEEP_SEC")
    sleep_sec = float(sleep_raw) if sleep_raw else 1.0
    return AppConfig(
        gemini_api_key=api_key,
        gemini_model=default_model,
        role_models=role_models,
        llm_timeout_sec=float(timeout_raw) if timeout_raw else 300.0,
        inter_scenario_sleep_sec=sleep_sec,
        thinking_level=os.getenv("LLM_THINKING_LEVEL") or None,
    )

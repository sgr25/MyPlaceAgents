from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.models import PlanDraft, Scenario
from src.world import WorldRepository, load_scenario

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = REPO_ROOT / "instructions_and_data" / "data"
SCENARIO_DIR = REPO_ROOT / "instructions_and_data" / "scenarios"
OUTPUT_FORMAT_DIR = REPO_ROOT / "instructions_and_data" / "output-format"


@pytest.fixture(scope="session")
def world() -> WorldRepository:
    return WorldRepository.load(DATA_DIR)


@pytest.fixture(scope="session")
def scenarios() -> dict[str, Scenario]:
    return {
        sid: load_scenario(SCENARIO_DIR / f"{sid}.json")
        for sid in ("s1", "s2", "s3", "s4")
    }


@pytest.fixture(scope="session")
def example_scenario() -> Scenario:
    return load_scenario(OUTPUT_FORMAT_DIR / "example_scenario.json")


@pytest.fixture(scope="session")
def example_plan_payload() -> dict:
    return json.loads((OUTPUT_FORMAT_DIR / "example_trip_plan.json").read_text(encoding="utf-8"))


def draft_from_plan(payload: dict) -> PlanDraft:
    return PlanDraft(
        destination=payload["destination"],
        traveler_ids=payload["traveler_ids"],
        transport=payload["transport"],
        lodging=payload["lodging"],
        days=payload["days"],
        documents=payload.get("documents", []),
        tradeoffs=payload.get("tradeoffs", []),
    )


@pytest.fixture(autouse=True)
def no_live_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite must make zero API calls: any real client construction fails the test."""
    from google import genai

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to create a live Gemini client")

    monkeypatch.setattr(genai, "Client", refuse)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

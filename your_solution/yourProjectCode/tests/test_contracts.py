from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src import models
from src.config import AppConfig, load_config
from src.errors import (
    ERR_ALTERNATIVES_INSUFFICIENT,
    ERR_CIRCUIT_BREAKER_TRIPPED,
    ERR_CONFIG_MISSING_KEY,
    ERR_NOT_CONVERGED,
    ERR_OUTPUT_REJECTED,
    ERR_LLM_API_TRANSIENT,
    ERR_LLM_SCHEMA_VIOLATION,
    ERR_WORLD_SCHEMA_INVALID,
    TripQuestError,
)
from src.models import (
    BudgetReport,
    ComplianceReport,
    DestinationFeasibility,
    PlanDraft,
    Scenario,
    TimeWindow,
    TraceEvent,
    TravelAgentNarrative,
    TripPlanOutput,
    ViolationDetail,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SCENARIO_PATH = REPO_ROOT / "instructions_and_data" / "scenarios" / "s1.json"


def test_error_codes_are_stable() -> None:
    assert ERR_CONFIG_MISSING_KEY == "ERR_CONFIG_MISSING_KEY"
    assert ERR_WORLD_SCHEMA_INVALID == "ERR_WORLD_SCHEMA_INVALID"
    assert ERR_LLM_API_TRANSIENT == "ERR_LLM_API_TRANSIENT"
    assert ERR_LLM_SCHEMA_VIOLATION == "ERR_LLM_SCHEMA_VIOLATION"
    assert ERR_CIRCUIT_BREAKER_TRIPPED == "ERR_CIRCUIT_BREAKER_TRIPPED"
    assert ERR_ALTERNATIVES_INSUFFICIENT == "ERR_ALTERNATIVES_INSUFFICIENT"
    assert ERR_NOT_CONVERGED == "ERR_NOT_CONVERGED"
    assert ERR_OUTPUT_REJECTED == "ERR_OUTPUT_REJECTED"
    err = TripQuestError(ERR_CONFIG_MISSING_KEY, "missing")
    assert err.code == ERR_CONFIG_MISSING_KEY


def test_trace_event_rejects_round_4() -> None:
    with pytest.raises(ValidationError):
        TraceEvent(
            step=1,
            agent="travel_agent",
            action="propose",
            summary="פתיחה",
            round=4,
        )


def test_trace_event_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        TraceEvent(
            step=1,
            agent="budget",
            action="propose",
            summary="הצעה",
            round=1,
            extra_field="nope",
        )


def test_scenario_parses_real_s1() -> None:
    payload = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    scenario = Scenario.model_validate(payload)
    assert scenario.scenario_id == "s1"
    assert scenario.trip.start_date == "2027-03-07"
    assert len(scenario.travelers) == 5
    assert scenario.destinations_allowed == ["ETH", "ATH", "LON"]


def test_internal_tool_models_forbid_extra_fields() -> None:
    window = TimeWindow(start_date_earliest_min=810, end_date_latest_min=795)
    draft = PlanDraft(
        destination="ETH",
        traveler_ids=["t1"],
        transport=[],
        lodging=[],
        days=[],
        documents=[],
    )
    feasibility = DestinationFeasibility(destination="ETH", feasible=True, min_cost_ils=6240)
    budget = BudgetReport(
        total=0,
        by_category={
            "transport": 0,
            "lodging": 0,
            "activities": 0,
            "documents": 0,
            "local_transport": 0,
        },
        per_traveler={"t1": 0},
        remaining_group_ils=100,
        remaining_per_traveler_ils={"t1": None},
    )
    report = ComplianceReport(traveler_windows={"t1": window})
    assert draft.destination == "ETH"
    assert feasibility.min_cost_ils == 6240
    assert budget.total == 0
    assert report.traveler_windows["t1"].end_date_latest_min == 795
    with pytest.raises(ValidationError):
        TimeWindow(start_date_earliest_min=1, end_date_latest_min=2, extra=True)


def test_trip_plan_output_accepts_feasible_and_infeasible_shapes() -> None:
    feasible = TripPlanOutput(scenario_id="s1", status="feasible", destination="ETH")
    infeasible = TripPlanOutput(
        scenario_id="s4",
        status="infeasible",
        violated_constraints=["אין יעד חוקי"],
        question_for_human="האם אפשר לוותר על יעד בחוץ לארץ?",
    )
    assert feasible.status == "feasible"
    assert infeasible.status == "infeasible"


def test_config_defaults_and_role_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setenv("MODEL_BUDGET", "role-budget-model")
    cfg = load_config(env_file=None)
    assert isinstance(cfg, AppConfig)
    assert cfg.gemini_api_key == "test-key"
    assert cfg.gemini_model == "gemini-3.8-flash"
    assert cfg.model_for("budget") == "role-budget-model"
    assert cfg.model_for("itinerary") == "gemini-3.8-flash"
    assert cfg.max_logical_calls_per_scenario == 15
    assert cfg.max_http_retries_per_scenario == 8
    assert cfg.temperature == 0.2
    assert cfg.thinking_level is None  # per role unless the env overrides it


def test_compliance_has_no_model_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_COMPLIANCE", "unused-model")
    assert "compliance" not in load_config(env_file=None).role_models
    example = Path(__file__).resolve().parents[1] / ".env.example"
    assert "MODEL_COMPLIANCE" not in example.read_text(encoding="utf-8")


def test_contracts_of_the_removed_semantic_review_are_gone() -> None:
    finding = {"severity": "QUALITY_REVISE", "target_agent": "itinerary", "message_he": "x"}
    ViolationDetail(code="QUIET_NIGHTLIFE", **finding)
    with pytest.raises(ValidationError):
        ViolationDetail(code="SEMANTIC", **finding)
    assert not hasattr(models, "AuditDecision")
    assert set(TravelAgentNarrative.model_fields) == {"violated_constraints", "question_for_human"}


def test_config_missing_api_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(TripQuestError) as exc:
        load_config(env_file=None, require_api_key=True)
    assert exc.value.code == ERR_CONFIG_MISSING_KEY


def test_llm_timeout_comes_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_TIMEOUT_SEC", raising=False)
    assert load_config(env_file=None).llm_timeout_sec == 300.0
    monkeypatch.setenv("LLM_TIMEOUT_SEC", "45")
    assert load_config(env_file=None).llm_timeout_sec == 45.0

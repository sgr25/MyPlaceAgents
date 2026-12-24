"""Call counters, response cache and resume (SPEC §7)."""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest

from src.cache import ResponseCache
from src.errors import (
    ERR_CIRCUIT_BREAKER_TRIPPED,
    ERR_DAILY_QUOTA,
    ERR_RETRY_LIMIT,
    TripQuestError,
)
from src.llm_client import LLMClient
from src.orchestrator.guard import check_output
from src.orchestrator.runs import is_finished, write_outputs
from src.tools.budget_calc import compute_budget
from tests.conftest import OUTPUT_FORMAT_DIR
from tests.helpers import clean_days, clean_lon_draft, eth_draft
from tests.test_llm_client import FakeAPIError, SampleOut

OK = '{"answer": "ok"}'


def scripted(*items: Any):
    queue = list(items)
    calls: list[str] = []

    def generate(prompt: str, **kwargs: Any) -> str:
        calls.append(prompt)
        item = queue.pop(0) if queue else OK
        if isinstance(item, Exception):
            raise item
        return item

    generate.calls = calls
    return generate


def client_for(generate, **kwargs: Any) -> LLMClient:
    return LLMClient(generate_fn=generate, sleep_fn=lambda _: None, **kwargs)


def test_std_29_retries_do_not_consume_logical_calls(caplog) -> None:
    client = client_for(scripted(FakeAPIError(503), OK))
    with caplog.at_level(logging.INFO):
        for n in range(15):
            client.generate_structured(f"p{n}", SampleOut)
    assert (client.logical_calls, client.http_retries, client.http_attempts) == (15, 1, 16)
    assert "logical_calls=15/15" in caplog.text
    assert "http_retries=1/8" in caplog.text
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("p15", SampleOut)
    assert exc.value.code == ERR_CIRCUIT_BREAKER_TRIPPED


def test_retry_limit_is_separate_and_resets_per_scenario() -> None:
    client = client_for(scripted(FakeAPIError(503), FakeAPIError(503), OK), max_http_retries=1)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("p", SampleOut)
    assert exc.value.code == ERR_RETRY_LIMIT
    client.new_scenario()
    assert (client.logical_calls, client.http_retries, client.http_attempts) == (0, 0, 0)


def test_daily_quota_is_not_retried() -> None:
    quota = FakeAPIError(429, "quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    client = client_for(scripted(quota, OK))
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("p", SampleOut)
    assert exc.value.code == ERR_DAILY_QUOTA
    assert client.http_attempts == 1


def test_cache_hit_costs_nothing_and_survives_a_restart(tmp_path) -> None:
    first = scripted(OK)
    client_for(first, cache=ResponseCache(tmp_path)).generate_structured("p", SampleOut)
    second = scripted()
    client = client_for(second, cache=ResponseCache(tmp_path))
    assert client.generate_structured("p", SampleOut).answer == "ok"
    assert second.calls == []
    assert (client.logical_calls, client.http_attempts, client.cache_hits) == (0, 0, 1)


def test_cache_misses_on_prompt_or_model_change(tmp_path) -> None:
    generate = scripted()
    cache = ResponseCache(tmp_path)
    client_for(generate, cache=cache, model="m1").generate_structured("p", SampleOut)
    client_for(generate, cache=cache, model="m2").generate_structured("p", SampleOut)
    client_for(generate, cache=cache, model="m1").generate_structured("q", SampleOut)
    assert len(generate.calls) == 3


def test_invalid_responses_are_not_cached(tmp_path) -> None:
    cache = ResponseCache(tmp_path)
    with pytest.raises(TripQuestError):
        client_for(scripted("bad", "bad"), cache=cache).generate_structured("p", SampleOut)
    assert list(tmp_path.glob("*.json")) == []


def _example(name: str):
    return json.loads((OUTPUT_FORMAT_DIR / name).read_text(encoding="utf-8"))


def _infeasible(world, scenario) -> dict:
    alternatives = []
    for relax, draft in (
        ("abroad_only", eth_draft(scenario, days=clean_days(scenario, "ETH"))),
        ("budget", clean_lon_draft(scenario)),
    ):
        total = compute_budget(world, scenario, draft, {relax}).total
        alternatives.append(
            {**draft.model_dump(exclude_none=True), "relaxes": [relax], "budget": {"total": total}}
        )
    return {
        "scenario_id": scenario.scenario_id,
        "status": "infeasible",
        "violated_constraints": ["אין יעד שעומד בכל האילוצים"],
        "question_for_human": "על איזה אילוץ אפשר לוותר?",
        "alternatives": alternatives,
    }


TRACE = [
    {"step": 1, "agent": "compliance", "action": "veto", "summary": "חסימה", "round": 1},
    {"step": 2, "agent": "travel_agent", "action": "escalate", "summary": "פנייה", "round": 1},
]


def test_std_30_finished_scenario_is_recognised(tmp_path, world, example_scenario) -> None:
    plan = _example("example_trip_plan.json")
    # The official example trace uses an agent outside this team, so ours is used.
    trace = [
        {"step": 1, "agent": "budget", "action": "propose", "summary": "הצעה", "round": 1},
        {"step": 2, "agent": "travel_agent", "action": "approve", "summary": "אישור", "round": 1},
    ]
    assert is_finished(tmp_path, world, example_scenario) is False
    write_outputs(tmp_path, plan, trace)
    assert is_finished(tmp_path, world, example_scenario) is True
    assert list(tmp_path.glob("*.tmp")) == []
    write_outputs(tmp_path, {**plan, "budget": {"total": 1}}, trace)
    assert is_finished(tmp_path, world, example_scenario) is False


def test_proven_infeasible_is_finished_but_non_convergence_is_not(
    tmp_path, world, scenarios
) -> None:
    s4 = scenarios["s4"]
    write_outputs(tmp_path, _infeasible(world, s4), TRACE)
    assert is_finished(tmp_path, world, s4) is True
    # Same payload on a scenario where preflight finds a destination: not a final result.
    s1 = scenarios["s1"]
    write_outputs(tmp_path, _infeasible(world, s1), TRACE)
    assert is_finished(tmp_path, world, s1) is False


def test_std_57_an_empty_plan_is_neither_valid_nor_finished(tmp_path, world, scenarios) -> None:
    """A whole trip with no activity, and one middle day that is empty for everyone."""
    s1, s4 = scenarios["s1"], scenarios["s4"]
    days = clean_days(s1, "ETH")
    for number, (left, valid) in enumerate([(days, True), ([], False), (days[:-1], False)]):
        draft = eth_draft(s1, days=left)
        plan = {
            "scenario_id": s1.scenario_id,
            "status": "feasible",
            **draft.model_dump(exclude_none=True),
            "budget": {"total": compute_budget(world, s1, draft).total},
        }
        out = tmp_path / str(number)
        write_outputs(out, plan, TRACE)
        assert (check_output(world, s1, plan, TRACE) == []) is valid
        assert is_finished(out, world, s1) is valid

    plan = _infeasible(world, s4)
    assert check_output(world, s4, plan, TRACE) == []
    empty = eth_draft(s4, days=[])
    plan["alternatives"][0]["days"] = []
    plan["alternatives"][0]["budget"] = {
        "total": compute_budget(world, s4, empty, {"abroad_only"}).total
    }
    [error] = check_output(world, s4, plan, TRACE)
    assert error.startswith("alternative 1")


def test_std_57_a_day_empty_for_one_traveler_or_for_lack_of_money_passes(world, scenarios) -> None:
    s1 = scenarios["s1"]
    days = clean_days(s1, "ETH")
    days[3]["items"][0]["traveler_ids"] = days[3]["items"][0]["traveler_ids"][:1]

    def errors(scenario, draft):
        total = compute_budget(world, scenario, draft).total
        plan = {
            "scenario_id": scenario.scenario_id,
            "status": "feasible",
            **draft.model_dump(exclude_none=True),
            "budget": {"total": total},
        }
        return check_output(world, scenario, plan, TRACE)

    assert errors(s1, eth_draft(s1, days=days)) == []
    draft = eth_draft(s1, days=days[:-1])
    cost = compute_budget(world, s1, draft).total
    assert errors(s1, draft) != []
    assert errors(s1.model_copy(update={"group_budget_ils": cost}), draft) == []


def test_std_60_null_is_never_written_and_empty_lists_stay(tmp_path) -> None:
    plan = {
        "scenario_id": "x", "destination": None, "documents": [],
        "alternatives": [{"tradeoffs": [{"traveler_id": None, "issue": "a"}], "days": None}],
    }
    write_outputs(tmp_path, plan, [])
    assert _load(tmp_path / "trip_plan_x.json") == {
        "scenario_id": "x", "documents": [], "alternatives": [{"tradeoffs": [{"issue": "a"}]}],
    }


def test_std_60_cache_that_is_not_read_is_still_written(tmp_path) -> None:
    ResponseCache(tmp_path).put("k", "old")
    blind = ResponseCache(tmp_path, read=False)
    assert blind.get("k") is None
    blind.put("k", "new")
    assert ResponseCache(tmp_path).get("k") == "new"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))

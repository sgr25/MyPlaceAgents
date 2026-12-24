"""The three specialized agents on a mock LLM (STD-54). No live call."""

from __future__ import annotations

import ast
import inspect
import json
from typing import Any

import pytest

from src.agents import budget_agent, compliance_agent, itinerary_agent
from src.agents.base import render_prompt
from src.config import AppConfig
from src.errors import ERR_LLM_API_FATAL, TripQuestError
from src.llm_client import LLMClient
from src.models import (
    ComplianceInput,
    ItineraryProposal,
    LogisticsProposal,
    PlanDraft,
    Revision,
)
from src.tools.agent_inputs import build_budget_input, build_itinerary_input, group_findings
from src.tools.documents import build_documents
from tests.helpers import (
    codes,
    day,
    eth_draft,
    lon_draft,
    stage1_overlap_draft,
    traveler_with_max_steps,
)


class MockLLM:
    """Answers with the given models in order and records every request."""

    def __init__(self, *answers: Any) -> None:
        self.answers, self.calls = list(answers), []
        roles = {"budget": "model-b", "itinerary": "model-i"}
        config = AppConfig(gemini_api_key=None, gemini_model="default", role_models=roles)
        self.client = LLMClient(generate_fn=self._generate, config=config)

    def _generate(self, prompt: str, **settings: Any) -> str:
        self.calls.append({"prompt": prompt, **settings})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer.model_dump_json()


def _logistics(draft: PlanDraft) -> LogisticsProposal:
    keep = {k: getattr(draft, k) for k in ("destination", "traveler_ids", "transport", "lodging")}
    return LogisticsProposal(**keep, summary_he="נימוק")


def _schedule(*days: dict) -> ItineraryProposal:
    return ItineraryProposal(days=list(days), summary_he="לוח")


def _review(world, scenario, logistics, schedule=None, relaxes=()):
    draft = PlanDraft(
        **logistics.model_dump(exclude={"summary_he"}),
        days=schedule.days if schedule else [],
        documents=build_documents(world, logistics.destination, logistics.traveler_ids),
    )
    seen = ComplianceInput(scenario=scenario, draft=draft, relaxes=list(relaxes))
    return compliance_agent.review(world, seen)


def _revision(report, scenario, target: str) -> Revision:
    found = [*report.hard_violations, *report.quality_notes]
    mine = [f for f in found if f.target_agent == target]
    return Revision(round=2, findings=group_findings(mine, scenario))


def _sent(call: dict, prompt_name: str) -> dict:
    """The input JSON inside a prompt that was really sent."""
    before, after = render_prompt(prompt_name, _Marker()).split("MARK")
    return json.loads(call["prompt"].removeprefix(before).removesuffix(after))


class _Marker:
    def model_dump_json(self) -> str:
        return "MARK"


def test_std_54_budget_makes_one_call_with_its_own_settings(world, scenarios) -> None:
    scenario = scenarios["s1"]
    seen, answer = build_budget_input(world, scenario), _logistics(eth_draft(scenario))
    llm = MockLLM(answer)

    assert budget_agent.propose(llm.client, seen) == answer
    [call] = llm.calls
    assert call["prompt"] == render_prompt("budget_propose", seen)
    assert (call["model"], call["thinking_level"]) == ("model-b", "low")
    assert call["response_schema"] is LogisticsProposal


def test_std_54_itinerary_makes_one_call_with_its_own_settings(world, scenarios) -> None:
    scenario = scenarios["s1"]
    seen = build_itinerary_input(world, scenario, _logistics(eth_draft(scenario)))
    answer = _schedule(day(scenario.trip.start_date))
    llm = MockLLM(answer)

    assert itinerary_agent.propose(llm.client, seen) == answer
    [call] = llm.calls
    assert call["prompt"] == render_prompt("itinerary_propose", seen)
    assert (call["model"], call["thinking_level"]) == ("model-i", "medium")
    assert call["response_schema"] is ItineraryProposal


def test_std_54_budget_revision_after_a_compliance_veto(world, scenarios) -> None:
    scenario = scenarios["s1"]
    limited = traveler_with_max_steps(scenario)
    good = _logistics(eth_draft(scenario))
    lodging = [good.lodging[0].model_copy(update={"hotel_id": "H-ETH-3"})]  # 24 steps
    bad = good.model_copy(update={"lodging": lodging})
    llm = MockLLM(bad, good)

    first = budget_agent.propose(llm.client, build_budget_input(world, scenario))
    assert first == bad  # returned as is: finding violations is the job of compliance
    report = _review(world, scenario, first)
    assert codes(report.hard_violations) == {"STEPS"}

    revision = _revision(report, scenario, "budget")
    seen = build_budget_input(world, scenario, previous=first, revision=revision)
    second = budget_agent.propose(llm.client, seen)

    assert _review(world, scenario, second).hard_violations == []
    sent = _sent(llm.calls[1], "budget_propose")
    assert sent["previous"] == bad.model_dump(mode="json")
    steps = next(f for f in sent["revision"]["findings"] if f["code"] == "STEPS")
    assert steps["traveler_ids"] == [limited.id] and steps["ids"] == ["H-ETH-3"]
    assert len(llm.calls) == 2


def test_std_54_itinerary_revision_carries_every_finding(world, scenarios) -> None:
    scenario = scenarios["s1"]
    logistics = _logistics(eth_draft(scenario))
    ids, start = logistics.traveler_ids, scenario.trip.start_date
    clash = _schedule(
        day(start, ("A-ETH-04", "17:00", "19:00", ids), ("A-ETH-02", "17:30", "19:30", ids))
    )
    llm = MockLLM(clash, _schedule(day(start)))

    first = itinerary_agent.propose(
        llm.client, build_itinerary_input(world, scenario, logistics)
    )
    report = _review(world, scenario, logistics, first)
    assert "OVERLAP" in codes(report.hard_violations)
    revision = _revision(report, scenario, "itinerary")
    seen = build_itinerary_input(world, scenario, logistics, previous=first, revision=revision)
    itinerary_agent.propose(llm.client, seen)

    sent = _sent(llm.calls[1], "itinerary_propose")
    assert sent["previous"] == clash.model_dump(mode="json")
    assert sent["revision"] == revision.model_dump(mode="json")
    expected = {f.code for f in [*report.hard_violations, *report.quality_notes]}
    assert {f["code"] for f in sent["revision"]["findings"]} == expected
    assert "previous" in _sent(llm.calls[0], "itinerary_propose")
    assert _sent(llm.calls[0], "itinerary_propose")["previous"] is None


@pytest.mark.parametrize("agent", ["budget", "itinerary"])
def test_an_api_failure_is_not_hidden(world, scenarios, agent) -> None:
    scenario = scenarios["s1"]
    llm = MockLLM(RuntimeError("down"))
    with pytest.raises(TripQuestError) as exc:
        if agent == "budget":
            budget_agent.propose(llm.client, build_budget_input(world, scenario))
        else:
            seen = build_itinerary_input(world, scenario, _logistics(eth_draft(scenario)))
            itinerary_agent.propose(llm.client, seen)
    assert exc.value.code == ERR_LLM_API_FATAL


def test_std_54_compliance_result_is_fixed_and_leaves_the_draft_alone(world, scenarios) -> None:
    seen = ComplianceInput(scenario=scenarios["s3"], draft=stage1_overlap_draft())
    before = seen.model_dump_json()

    first, second = compliance_agent.review(world, seen), compliance_agent.review(world, seen)

    assert first == second
    assert [v.code for v in first.hard_violations] == ["OVERLAP"] * 5
    assert len(first.quality_notes) == 16
    assert seen.model_dump_json() == before


def test_compliance_drops_only_the_rule_that_was_relaxed(world, scenarios) -> None:
    scenario = scenarios["s4"]
    logistics = _logistics(lon_draft(scenario))
    assert codes(_review(world, scenario, logistics).hard_violations) == {
        "BUDGET_GROUP",
        "BUDGET_PERSONAL",
    }
    assert _review(world, scenario, logistics, relaxes=["budget"]).hard_violations == []
    assert _review(world, scenario, logistics, relaxes=["passport"]).hard_violations


def test_std_28_compliance_cannot_reach_an_llm() -> None:
    assert list(inspect.signature(compliance_agent.review).parameters) == ["world", "seen"]
    tree = ast.parse(inspect.getsource(compliance_agent))
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not imported & {"src.llm_client", "src.agents.base", "google", "google.genai"}

"""Prompt files and the shared agent runner (T3.1). No live call: the model is a stub."""

from __future__ import annotations

import json
import re
from typing import Any, get_args

import pytest
from pydantic import BaseModel

from src.agents.base import load_prompt, render_prompt, run_agent
from src.config import AppConfig
from src.errors import ERR_LLM_SCHEMA_VIOLATION, TripQuestError
from src.llm_client import LLMClient
from src.models import (
    BudgetInput,
    ItineraryInput,
    ItineraryProposal,
    LogisticsProposal,
    NarrativeInput,
    RelaxKey,
    TravelAgentNarrative,
    ViolationCode,
)
from src.tools.agent_inputs import (
    build_budget_input,
    build_itinerary_input,
    build_narrative_input,
)
from src.tools.preflight import preflight_check
from tests.helpers import eth_draft, lon_draft

PROMPTS = {
    "budget_propose": (BudgetInput, LogisticsProposal),
    "itinerary_propose": (ItineraryInput, ItineraryProposal),
    "infeasible_narrative": (NarrativeInput, TravelAgentNarrative),
}


def _logistics(scenario) -> LogisticsProposal:
    draft = eth_draft(scenario)
    keep = {k: getattr(draft, k) for k in ("destination", "traveler_ids", "transport", "lodging")}
    return LogisticsProposal(**keep, summary_he="x")


def _input(name, world, scenario) -> BaseModel:
    if name == "budget_propose":
        return build_budget_input(world, scenario)
    if name == "itinerary_propose":
        return build_itinerary_input(world, scenario, _logistics(scenario))
    chosen = [({"abroad_only"}, eth_draft(scenario)), ({"budget"}, lon_draft(scenario))]
    return build_narrative_input(world, scenario, preflight_check(world, scenario), chosen)


def _vocabulary(schema: type[BaseModel]) -> set[str]:
    """Every field name and fixed value the schema knows."""
    words: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            words.update(node.get("properties", {}))
            words.update(v for v in node.get("enum", []) if isinstance(v, str))
            for item in node.values():
                walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(schema.model_json_schema())
    return words


@pytest.mark.parametrize("name", PROMPTS)
def test_prompt_names_only_fields_that_exist(name) -> None:
    """A renamed field must not leave a stale instruction behind."""
    seen, answer = PROMPTS[name]
    known = _vocabulary(seen) | _vocabulary(answer) | set(get_args(ViolationCode))
    known |= set(get_args(RelaxKey)) | {"null", "HH:MM", "food", "nature", "nightlife"}
    named = set(re.findall(r"`([^`]+)`", load_prompt(name)))
    assert named
    assert named <= known, named - known


@pytest.mark.parametrize("name", PROMPTS)
def test_prompt_explains_every_input_and_output_field(name) -> None:
    seen, answer = PROMPTS[name]
    text = load_prompt(name)
    for field in [*seen.model_fields, *answer.model_fields]:
        assert f"`{field}`" in text, field


@pytest.mark.parametrize("name", PROMPTS)
def test_prompt_is_generic_and_reveals_nothing_hidden(name, world, scenarios) -> None:
    text = load_prompt(name)
    ids = [*world.transport_by_id, *world.hotels_by_id, *world.activities_by_id]
    assert not [i for i in ids if i in text]
    for traveler in scenarios["s1"].travelers:
        assert not re.search(rf"(?<!\w){traveler.id}(?!\w)|(?<![א-ת]){traveler.name}(?![א-ת])", text)
    for row in world.rules["destinations"].values():
        assert row["name"] not in text
    if name != "infeasible_narrative":  # the only prompt that may talk about passports
        assert "דרכון" not in text


def test_itinerary_prompt_carries_the_approved_instructions() -> None:
    text = load_prompt("itinerary_propose")
    assert "2 פעילויות שונות" in text
    assert "אל תמחק פעילות תקינה" in text


@pytest.mark.parametrize("name", PROMPTS)
def test_rendered_prompt_holds_the_exact_input_as_compact_json(name, world, scenarios) -> None:
    seen = _input(name, world, scenarios["s2"])
    before, after = load_prompt(name).split("{input_json}")

    text = render_prompt(name, seen)

    assert text.startswith(before) and text.endswith(after)
    sent = text[len(before) : len(text) - len(after)]
    assert "\n" not in sent and '": ' not in sent
    assert json.loads(sent) == seen.model_dump(mode="json")
    assert scenarios["s2"].travelers[0].name in sent  # Hebrew, not \u escapes
    assert len(sent) < 0.7 * len(seen.model_dump_json(indent=2))


def test_input_text_is_never_read_as_a_placeholder(world, scenarios) -> None:
    scenario = scenarios["s2"]
    odd = scenario.travelers[0].model_copy(update={"name": "{input_json}"})
    seen = build_budget_input(
        world, scenario.model_copy(update={"travelers": [odd, *scenario.travelers[1:]]})
    )
    assert render_prompt("budget_propose", seen).count("{input_json}") == 1


def test_run_agent_sends_the_role_settings_and_returns_the_schema(world, scenarios) -> None:
    seen = _input("budget_propose", world, scenarios["s2"])
    answer = _logistics(scenarios["s2"])
    calls: list[dict[str, Any]] = []

    def generate(prompt: str, **kwargs: Any) -> str:
        calls.append({"prompt": prompt, **kwargs})
        return answer.model_dump_json()

    config = AppConfig(gemini_api_key=None, gemini_model="m", role_models={"budget": "b"})
    client = LLMClient(generate_fn=generate, config=config)

    result = run_agent(client, "budget", "budget_propose", seen, LogisticsProposal)

    assert result == answer
    [call] = calls
    assert call["prompt"] == render_prompt("budget_propose", seen)
    assert (call["model"], call["thinking_level"]) == ("b", "low")
    assert call["response_schema"] is LogisticsProposal


def test_run_agent_reports_an_answer_that_never_fits_the_schema(world, scenarios) -> None:
    client = LLMClient(generate_fn=lambda prompt, **_: '{"destination": "PAR"}')
    seen = _input("itinerary_propose", world, scenarios["s2"])
    with pytest.raises(TripQuestError) as exc:
        run_agent(client, "itinerary", "itinerary_propose", seen, ItineraryProposal)
    assert (exc.value.code, client.logical_calls) == (ERR_LLM_SCHEMA_VIOLATION, 2)

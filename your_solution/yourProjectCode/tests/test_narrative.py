"""The infeasible narrative: input built by code, checked answer, FR-21 templates (STD-53)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from src.agents.base import render_prompt
from src.errors import ERR_LLM_API_TRANSIENT, TripQuestError
from src.llm_client import LLMClient
from src.models import NarrativeInput, TravelAgentNarrative
from src.orchestrator.alternatives import NOT_CONVERGED_HE
from src.orchestrator.narrative import check_narrative, write_narrative
from src.tools.agent_inputs import build_narrative_input
from src.tools.preflight import preflight_check
from tests.helpers import eth_draft, lon_draft

LINES = ["אילת: אינה בחוץ לארץ", "אתונה: הדרכון של יעל", "לונדון: חורגת מתקציב הקבוצה"]
COMPLETE = (
    "נועה, אילת עולה 12,300. לונדון עולה 25,625, שהם 8,625 מעל התקציב ו-425 מעל התקרה של רן, "
    "והמינימום שם הוא 21,305. מה לבחור?"
)


def _chosen(scenario) -> list:
    return [({"abroad_only"}, eth_draft(scenario)), ({"budget"}, lon_draft(scenario))]


def _input(world, scenario) -> NarrativeInput:
    return build_narrative_input(
        world, scenario, preflight_check(world, scenario), _chosen(scenario)
    )


def _write(world, scenario, answer: Any):
    """`answer`: what the stub model returns, or the exception it raises."""
    prompts: list[str] = []

    def generate(prompt: str, **_: Any) -> str:
        prompts.append(prompt)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer, ensure_ascii=False)

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    result, problems = write_narrative(
        client, world, scenario, preflight_check(world, scenario), _chosen(scenario)
    )
    return result, problems, prompts


def _answer(question: str = COMPLETE, lines: list[str] = LINES) -> dict:
    return {"violated_constraints": lines, "question_for_human": question}


# --- the input ---


def test_std_53_input_of_s4_comes_from_code_alone(world, scenarios) -> None:
    scenario = scenarios["s4"]
    seen = _input(world, scenario)

    assert seen.model_dump(exclude_defaults=True) == {
        "organizer_name": "נועה",
        "group_budget_ils": 17000,
        "blocked": [
            {
                "name": "אילת",
                "reasons_he": ["היעד אילת אינו בחוץ לארץ"],
                "min_cost_ils": 6240,
            },
            {
                "name": "אתונה",
                "reasons_he": ["הדרכון של יעל אינו בתוקף הנדרש ליעד אתונה"],
                "min_cost_ils": 11205,
            },
            {
                "name": "לונדון",
                "reasons_he": ["עלות המינימום ליעד לונדון חורגת מתקציב הקבוצה"],
                "min_cost_ils": 21305,
                "over_group_budget_ils": 4305,
            },
        ],
        "alternatives": [
            {
                "number": 1,
                "relaxes": ["abroad_only"],
                "destination_name": "אילת",
                "total_ils": 12300,
            },
            {
                "number": 2,
                "relaxes": ["budget"],
                "destination_name": "לונדון",
                "total_ils": 25625,
                "group_excess_ils": 8625,
                "personal_excess_ils": {"רן": 425},
                "min_cost_ils": 21305,
                "min_cost_quiet_ils": 22185,
            },
        ],
    }
    text = seen.model_dump_json()
    for traveler in scenario.travelers:
        assert traveler.passport_expires not in text
        assert traveler.notes not in text


def test_input_names_who_stays_home_and_counts_only_who_goes(world, scenarios) -> None:
    scenario = scenarios["s4"]
    going = [t for t in scenario.travelers if t.personal_budget_ils is None]
    smaller = scenario.model_copy(update={"travelers": going})
    chosen = [
        ({"abroad_only"}, eth_draft(scenario)),
        ({"budget", "everyone_travels"}, lon_draft(smaller)),
    ]
    seen = build_narrative_input(world, scenario, preflight_check(world, scenario), chosen)

    alternative = seen.alternatives[1]
    assert alternative.not_travelling == ["רן"]
    assert alternative.personal_excess_ils == {}
    [london] = [
        r
        for r in preflight_check(world, scenario, {"budget"}, [t.id for t in going])
        if r.destination == "LON"
    ]
    assert alternative.min_cost_ils == london.min_cost_ils < 21305


def test_organizer_is_none_when_nobody_is_marked(world, scenarios) -> None:
    scenario = scenarios["s4"]
    plain = [t.model_copy(update={"notes": None}) for t in scenario.travelers]
    assert _input(world, scenario.model_copy(update={"travelers": plain})).organizer_name is None


# --- the checks ---


def _problems(seen: NarrativeInput, **kwargs: Any) -> list[str]:
    return check_narrative(seen, TravelAgentNarrative(**_answer(**kwargs)))


@pytest.mark.parametrize(
    "question",
    [
        COMPLETE,
        COMPLETE.replace(",", ""),  # 21305 and 21,305 are the same number
        "1. אילת ב-12,300. 2. לונדון ב-25,625. חלופה 1 או חלופה 2?",
        "התקציב הוא 17,000, ולונדון עולה 25,625. מה לבחור?",
        "מה לבחור?",
    ],
)
def test_std_53_legitimate_numbers_do_not_cause_a_fallback(world, scenarios, question) -> None:
    assert _problems(_input(world, scenarios["s4"]), question=question) == []


@pytest.mark.parametrize("written", ["2027-05-20", "20.5.2027", "20/05/2027"])
def test_std_53_a_date_inside_a_reason_is_part_of_the_input(world, scenarios, written) -> None:
    seen = _input(world, scenarios["s4"])
    reason = "הדרכון של יעל פג ב-2027-05-20"
    blocked = [seen.blocked[0], seen.blocked[1].model_copy(update={"reasons_he": [reason]})]
    seen = seen.model_copy(update={"blocked": blocked})
    lines = ["אילת: אינה בחוץ לארץ", f"אתונה: הדרכון של יעל פג ב-{written}"]
    assert _problems(seen, lines=lines) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"question": "לונדון עולה 25,000. מה לבחור?"},
        {"question": "לונדון יקרה ב-13,325 מאילת. מה לבחור?"},  # a correct sum the model computed
        {"question": "חלופה 3?"},
        {"question": "אילת? או לונדון?"},
        {"question": "נא לבחור חלופה."},
        {"question": None},
        {"lines": []},
        {"lines": LINES[:2]},
        {"lines": [*LINES, "עוד סיבה"]},
        {"lines": [*LINES[:2], " "]},
        {"lines": [*LINES[:2], "לונדון: חורגת ב-4,300"]},
    ],
)
def test_std_53_bad_answer_gives_the_template_after_one_call(world, scenarios, bad) -> None:
    scenario = scenarios["s4"]
    result, problems, prompts = _write(world, scenario, _answer(**bad))

    assert problems and len(prompts) == 1
    assert result.violated_constraints != bad.get("lines", LINES)
    assert check_narrative(_input(world, scenario), result) == []


# --- the whole step ---


def test_good_answer_is_returned_as_is(world, scenarios) -> None:
    scenario = scenarios["s4"]
    result, problems, prompts = _write(world, scenario, _answer())

    assert problems == []
    assert result.model_dump() == _answer()
    assert prompts == [render_prompt("infeasible_narrative", _input(world, scenario))]


def test_std_41_missing_budget_numbers_are_appended(world, scenarios) -> None:
    question = "אילת ב-12,300 או לונדון ב-25,625?"
    result, problems, _ = _write(world, scenarios["s4"], _answer(question))

    assert problems == []
    added = result.question_for_human.removeprefix(question)
    assert added != result.question_for_human
    assert all(number in added for number in ("8,625", "425", "21,305"))
    assert "25,625" not in added  # already there
    assert "רן" in added
    assert result.question_for_human.count("?") == 1


@pytest.mark.parametrize("named", [True, False])
def test_std_31_failed_call_gives_a_complete_template(world, scenarios, named) -> None:
    scenario = scenarios["s4"]
    if not named:
        plain = [t.model_copy(update={"notes": None}) for t in scenario.travelers]
        scenario = scenario.model_copy(update={"travelers": plain})
    failure = TripQuestError(ERR_LLM_API_TRANSIENT, "down")
    result, problems, prompts = _write(world, scenario, failure)

    assert problems == [ERR_LLM_API_TRANSIENT] and len(prompts) == 1
    assert check_narrative(_input(world, scenario), result) == []
    question = result.question_for_human
    assert question.startswith("נועה") is named
    for expected in ("אילת", "לונדון", "12,300", "25,625", "8,625", "425", "21,305"):
        assert question.count(expected) >= 1, expected
    for line, name in zip(result.violated_constraints, ("אילת", "אתונה", "לונדון"), strict=True):
        assert line.startswith(name)


@pytest.mark.parametrize("allowed", [["ETH", "ATH", "LON"], ["LON"]])
def test_std_53_non_convergence_never_calls_the_model(world, scenarios, allowed) -> None:
    """Also when Pre-flight blocked nothing at all."""
    scenario = scenarios["s1"].model_copy(update={"destinations_allowed": allowed})
    result, problems, prompts = _write(world, scenario, AssertionError("no call is allowed"))

    assert (prompts, problems) == ([], [])
    assert result.violated_constraints == [NOT_CONVERGED_HE]
    assert result.question_for_human.count("?") == 1
    assert "12,300" in result.question_for_human

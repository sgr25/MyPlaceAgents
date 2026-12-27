"""The infeasible narrative: input built by code, checked answer, FR-21 templates (STD-53)."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from src.agents.base import render_prompt
from src.errors import ERR_LLM_API_TRANSIENT, TripQuestError
from src.llm_client import LLMClient
from src.models import NarrativeInput, TravelAgentNarrative
from src.orchestrator.narrative import (
    before_question,
    check_narrative,
    passport_facts,
    write_narrative,
)
from src.tools.agent_inputs import build_narrative_input
from src.tools.preflight import preflight_check
from tests.helpers import ath_draft, eth_draft, lon_draft

LINES = ["אילת: אינה בחוץ לארץ", "אתונה: הדרכון של יעל", "לונדון: חורגת מתקציב הקבוצה"]
COMPLETE = (
    "נועה, אילת עולה 12,300. לונדון עולה 25,625, שהם 8,625 מעל התקציב ו-425 מעל התקרה של רן, "
    "והמינימום שם הוא 21,305. מה לבחור?"
)
BEFORE = COMPLETE.removesuffix("מה לבחור?")


def _chosen(scenario) -> list:
    return [
        ({"abroad_only"}, eth_draft(scenario)),
        ({"budget"}, lon_draft(scenario)),
        ({"passport"}, ath_draft(scenario)),
    ]


def _input(world, scenario) -> NarrativeInput:
    return build_narrative_input(
        world, scenario, preflight_check(world, scenario), _chosen(scenario)
    )


def _write(world, scenario, answer: Any, preflight=None, chosen=None):
    """`answer`: what the stub model returns, or the exception it raises."""
    preflight = preflight or preflight_check(world, scenario)
    prompts: list[str] = []

    def generate(prompt: str, **_: Any) -> str:
        prompts.append(prompt)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer, ensure_ascii=False)

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    result, problems = write_narrative(
        client, world, scenario, preflight, chosen or _chosen(scenario)
    )
    return result, problems, prompts


def _answer(question: str = COMPLETE, lines: list[str] = LINES) -> dict:
    return {"violated_constraints": lines, "question_for_human": question}


def _assert_exact_numbers(result: TravelAgentNarrative) -> None:
    """Every number behind a block of s4, once, on the line of its own destination."""
    eilat, athens, london = result.violated_constraints
    for line, facts in (
        (athens, ("20.5.2027", "11.6.2027")),
        (london, ("21,305", "17,000", "4,305")),
    ):
        for fact in facts:
            assert line.count(fact) == 1, (fact, line)
    assert "יעל" in athens and not any(c.isdigit() for c in eilat)
    assert "2027" not in london and "21,305" not in athens


def _assert_template(result: TravelAgentNarrative) -> None:
    _assert_exact_numbers(result)
    question = result.question_for_human
    assert question.count("?") == 1 and question.endswith(". איזו חלופה לבחור?")
    for fact in ("20.5.2027", "11.6.2027", "8,625", "21,305"):
        assert question.count(fact) == 1, fact


ATHENS_ILS = 13535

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
            {
                "number": 3,
                "relaxes": ["passport"],
                "destination_name": "אתונה",
                "total_ils": ATHENS_ILS,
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
        {"question": "חלופה 4?"},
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
    assert result.question_for_human.startswith("נועה, לא נמצאה תוכנית")
    _assert_template(result)


# --- the whole step ---


def test_good_answer_is_kept_and_only_gets_the_missing_numbers(world, scenarios) -> None:
    scenario = scenarios["s4"]
    result, problems, prompts = _write(world, scenario, _answer())

    assert problems == []
    eilat, athens, london = result.violated_constraints
    assert eilat == LINES[0]  # no number stands behind this block
    assert athens.startswith(LINES[1]) and london.startswith(LINES[2])
    _assert_exact_numbers(result)
    fact = "חלופה 3 (אתונה): הדרכון של יעל בתוקף עד 20.5.2027, נדרש תוקף עד 11.6.2027."
    assert result.question_for_human == f"{BEFORE}{fact} מה לבחור?"
    assert prompts == [render_prompt("infeasible_narrative", _input(world, scenario))]


def test_std_41_missing_budget_numbers_come_before_the_question(world, scenarios) -> None:
    question = "אילת ב-12,300 או לונדון ב-25,625?"
    result, problems, _ = _write(world, scenarios["s4"], _answer(question))

    assert problems == []
    added = result.question_for_human.removesuffix(f" {question}")
    assert added != result.question_for_human
    assert added.index("חלופה 2") < added.index("חלופה 3")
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
    _assert_template(result)
    question = result.question_for_human
    assert question.startswith("נועה") is named
    for expected in ("אילת", "לונדון", "12,300", "25,625", "8,625", "425", "21,305"):
        assert question.count(expected) >= 1, expected
    for line, name in zip(result.violated_constraints, ("אילת", "אתונה", "לונדון"), strict=True):
        assert line.startswith(name)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("יש שתי חלופות. מה לבחור?", "יש שתי חלופות. עובדה. מה לבחור?"),
        ("שלום נועה! מה לבחור?", "שלום נועה! עובדה. מה לבחור?"),
        ("מה לבחור?", "עובדה. מה לבחור?"),
        # Neither a date nor a decimal ends a sentence.
        ("שלום. לנסוע עם דרכון עד 20.5.2027 או לוותר?",
         "שלום. עובדה. לנסוע עם דרכון עד 20.5.2027 או לוותר?"),
        ("לנסוע ב-20.5.2027 ב-1.5 שעות?", "עובדה. לנסוע ב-20.5.2027 ב-1.5 שעות?"),
    ],
)
def test_std_41_facts_come_right_before_the_question_sentence(text, expected) -> None:
    assert before_question(text, ["עובדה."]) == expected
    assert before_question(text, []) == text


# --- a line about the wrong destination, and the numbers that code adds ---


def test_std_53_only_the_line_without_its_destination_is_replaced(world, scenarios) -> None:
    lines = [LINES[0], "הדרכון של יעל אינו בתוקף", LINES[2]]
    result, problems, prompts = _write(world, scenarios["s4"], _answer(lines=lines))

    [problem] = problems  # the summary of the run shows it
    assert "אתונה" in problem and len(prompts) == 1
    assert result.violated_constraints[0] == LINES[0]
    assert result.violated_constraints[1].startswith("אתונה: הדרכון של יעל אינו בתוקף הנדרש")
    assert result.violated_constraints[2].startswith(LINES[2])
    assert result.question_for_human.startswith(BEFORE)
    assert result.question_for_human.endswith(" מה לבחור?")
    _assert_exact_numbers(result)


def test_std_53_swapped_lines_do_not_swap_the_numbers(world, scenarios) -> None:
    lines = [LINES[0], LINES[2], LINES[1]]
    result, problems, _ = _write(world, scenarios["s4"], _answer(lines=lines))
    assert len(problems) == 2
    assert result.violated_constraints[1].startswith("אתונה")
    assert result.violated_constraints[2].startswith("לונדון")
    _assert_exact_numbers(result)


def test_std_53_a_number_the_model_wrote_is_not_added_again(world, scenarios) -> None:
    lines = [*LINES[:2], 'לונדון: המינימום הוא 21,305 ש"ח, שהם 4305 מעל התקציב']
    result, problems, _ = _write(world, scenarios["s4"], _answer(lines=lines))
    london = result.violated_constraints[2]
    assert problems == []
    assert london.count("21,305") == 1 and "4,305" not in london.replace("21,305", "")
    assert london.count("17,000") == 1


@pytest.mark.parametrize("style", ["{0.day}.{0.month}.{0.year}", "{0:%d/%m/%Y}", "{0}"])
def test_std_41_dates_that_are_already_written_are_not_added(world, scenarios, style) -> None:
    """A model cannot get here with a date (STD-53), so this is a safeguard."""
    scenario = scenarios["s4"]
    expires, needed = (style.format(d) for d in (date(2027, 5, 20), date(2027, 6, 11)))

    def facts(text: str) -> list[str]:
        return passport_facts(world, scenario, "ATH", ["yael"], text)

    assert len(facts("")) == 2
    assert facts(f"הדרכון של יעל בתוקף עד {expires}, ונדרש עד {needed}") == []
    [missing] = facts(f"הדרכון של יעל בתוקף עד {expires}")
    assert "11.6.2027" in missing and "20.5.2027" not in missing
    [missing] = facts(f"נדרש עד {needed}")
    assert "יעל" in missing and "20.5.2027" in missing
    assert len(facts("מספרים שאינם תאריך: 20, 5, 6, 11, 2027, 99.99.2027")) == 2


def test_the_facts_come_from_the_data_and_not_from_s4(world, scenarios) -> None:
    """Two short passports, a destination with the other rule, and two blocks at once."""
    scenario = scenarios["s4"]
    first, second, *rest = scenario.travelers
    people = [
        first.model_copy(update={"passport_expires": "2027-03-10"}),
        second.model_copy(update={"passport_expires": "2027-04-01"}),
        *(t.model_copy(update={"passport_expires": "2030-01-01"}) for t in rest),
    ]
    scenario = scenario.model_copy(update={"travelers": people})
    failure = TripQuestError(ERR_LLM_API_TRANSIENT, "down")
    result, _, _ = _write(world, scenario, failure)

    _, athens, london = result.violated_constraints
    for fact in (first.name, "10.3.2027", second.name, "1.4.2027", "11.6.2027"):
        assert fact in athens, fact
    assert athens.count("11.6.2027") == 1
    for fact in (first.name, "10.3.2027", "11.3.2027", "21,305", "4,305"):
        assert fact in london, fact
    assert "1.4.2027" not in london
    assert "יעל" not in athens + london


def test_std_41_only_who_travels_is_named(world, scenarios) -> None:
    scenario = scenarios["s4"]
    late = [t.model_copy(update={"passport_expires": "2027-04-01"}) for t in scenario.travelers]
    scenario = scenario.model_copy(update={"travelers": late})
    home, *going = late
    fewer = scenario.model_copy(update={"travelers": going})
    lodging = ath_draft(scenario).lodging[0].model_dump()
    ids = [t.id for t in going]
    lodging["rooms"] = [{"room_type": "double", "traveler_ids": ids[n : n + 2]} for n in (0, 2)]
    chosen = [
        ({"abroad_only"}, eth_draft(scenario)),
        ({"passport", "everyone_travels"}, ath_draft(fewer, lodging=[lodging])),
    ]
    result, problems, _ = _write(world, scenario, _answer("מה לבחור?"), chosen=chosen)
    assert problems == []
    question = result.question_for_human
    assert home.name not in question and all(t.name in question for t in going)


def test_a_personal_block_gets_no_invented_minimum(world, scenarios) -> None:
    scenario = scenarios["s4"]
    capped = [
        t.model_copy(update={"personal_budget_ils": 100}) if t.personal_budget_ils else t
        for t in scenario.travelers
    ]
    scenario = scenario.model_copy(update={"travelers": capped, "destinations_allowed": ["ETH"]})
    found = preflight_check(world, scenario, {"abroad_only"})
    assert [b.code for b in found[0].blockers] == ["BUDGET_PERSONAL"]
    chosen = [({"abroad_only"}, eth_draft(scenario)), ({"passport"}, ath_draft(scenario))]
    result, problems, _ = _write(
        world, scenario, _answer("מה לבחור?", LINES[:1]), preflight=found, chosen=chosen
    )
    assert problems == [] and result.violated_constraints == LINES[:1]

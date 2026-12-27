"""The travel_agent state machine with a scripted model. No live call.

Every trace is also checked against `check_trace` of the official validator, and every written
plan against `check_trip_plan`.
"""

from __future__ import annotations

import json
import re
from typing import Any, get_args

import pytest

from src.cache import ResponseCache
from src.llm_client import LLMClient
from src.models import (
    ItineraryProposal,
    LogisticsProposal,
    NarrativeInput,
    PlanDraft,
    Scenario,
    TraceEvent,
    ViolationDetail,
)
from src.orchestrator import travel_agent
from src.orchestrator.trace import FINDING_HE
from src.orchestrator.travel_agent import run_scenario
from src.tools.budget_calc import compute_budget
from src.tools.preflight import preflight_check
from tests.helpers import (
    ath_draft,
    clean_days,
    clean_lon_draft,
    day,
    eth_draft,
    traveler_ids,
    traveler_with_max_steps,
)
from tests.test_llm_client import FakeAPIError
from tests.test_selection import _oracle

DOWN = FakeAPIError(503)
KIND = {
    "LogisticsProposal": "budget",
    "ItineraryProposal": "itinerary",
    "TravelAgentNarrative": "narrative",
}


def logistics(draft: PlanDraft, why: str = "כי זה מתאים") -> LogisticsProposal:
    keep = {k: getattr(draft, k) for k in ("destination", "traveler_ids", "transport", "lodging")}
    return LogisticsProposal(**keep, summary_he=why)


def schedule(days: list, **fields: Any) -> ItineraryProposal:
    return ItineraryProposal(days=days, **{"summary_he": "לוח מאוזן", **fields})


def eth(scenario: Scenario, hotel: str = "H-ETH-1", outbound: str = "T-ETH-B1") -> LogisticsProposal:
    draft = eth_draft(scenario)
    return logistics(
        draft.model_copy(
            update={
                "lodging": [b.model_copy(update={"hotel_id": hotel}) for b in draft.lodging],
                "transport": [
                    draft.transport[0].model_copy(update={"transport_id": outbound}),
                    draft.transport[1],
                ],
            }
        )
    )


def days_of(scenario: Scenario, kind: str) -> list[dict]:
    """clean / open_wish (1 note) / worse (3 notes) / broken (hard: too many steps) / empty."""
    if kind == "empty":
        return []
    days = clean_days(scenario, "ETH", nightlife=kind in ("clean", "broken"))
    if kind == "worse":
        gone = traveler_ids(scenario)[1:3]
        item = days[1]["items"][0]
        item["traveler_ids"] = [i for i in item["traveler_ids"] if i not in gone]
    if kind == "broken":
        days[2]["items"][0].update(activity_id="A-ETH-03")
    return days


class Model:
    """Scripted answers per agent. An exception in the script is raised; no answer left fails."""

    def __init__(self, budget=(), itinerary=(), narrative=(), **client: Any) -> None:
        self.script = {
            "budget": list(budget), "itinerary": list(itinerary), "narrative": list(narrative),
        }
        self.calls: list[tuple[str, dict]] = []
        self.client = LLMClient(generate_fn=self._generate, sleep_fn=lambda _: None, **client)

    def _generate(self, prompt: str, response_schema: type, **_: Any) -> str:
        agent = KIND[response_schema.__name__]
        text = prompt.split("## הקלט\n", 1)[-1]
        seen, _ = json.JSONDecoder().raw_decode(text[text.index("{"):])
        self.calls.append((agent, seen))
        answer = self.script[agent].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else answer.model_dump_json()

    def asked(self, agent: str) -> list[dict]:
        return [seen for name, seen in self.calls if name == agent]

    @property
    def order(self) -> list[str]:
        return [name for name, _ in self.calls]


@pytest.fixture
def run(world, tmp_path):
    def _run(model: Model, scenario: Scenario, **kwargs: Any):
        result = run_scenario(
            model.client, world, scenario, tmp_path / "out", tmp_path / "runs", **kwargs
        )
        if not result.skipped:
            check(result, scenario)
        return result

    def check(result, scenario: Scenario) -> None:
        validate, official = _oracle()
        for number, event in enumerate(result.trace, start=1):
            assert TraceEvent.model_validate(event).step == number
        assert result.trace[0]["agent"] == "travel_agent"
        assert result.trace[0]["action"] == "propose"
        plan_file = tmp_path / "out" / f"trip_plan_{scenario.scenario_id}.json"
        if result.plan is None:
            assert not plan_file.exists()
            assert result.error_code and result.saved.is_dir()
            saved = json.loads((result.saved / "trace.json").read_text(encoding="utf-8"))
            assert saved == result.trace
            if result.trace[-1]["action"] == "escalate":
                assert validate.check_trace(result.trace, {}, "infeasible")[0] == []
            return
        assert result.error_code is None and result.saved is None
        text = plan_file.read_text(encoding="utf-8")
        written = json.loads(text)
        trace_file = tmp_path / "out" / f"trace_{scenario.scenario_id}.json"
        trace = json.loads(trace_file.read_text(encoding="utf-8"))
        assert (written, trace) == (result.plan, result.trace)
        assert "null" not in text
        assert validate.check_trace(trace, {}, written["status"])[0] == []
        assert validate.check_trip_plan(official, scenario.model_dump(), written)[0] == []

    return _run


def events(result, start: int = 1) -> list[tuple[str, str, int]]:
    return [(e["agent"], e["action"], e["round"]) for e in result.trace[start:]]


def summaries(result, agent: str, action: str) -> list[str]:
    return [e["summary"] for e in result.trace if (e["agent"], e["action"]) == (agent, action)]


ROUND_1 = [("budget", "propose", 1), ("itinerary", "propose", 1), ("compliance", "veto", 1)]


def without_destination_entry(plan: dict) -> list[dict]:
    """The other tradeoffs of a feasible plan; the last one is about the destination (SPEC §6)."""
    *others, last = plan["tradeoffs"]
    assert "traveler_id" not in last and "יעד" in last["issue"]
    return others


def approved(round: int) -> list[tuple[str, str, int]]:
    return [("compliance", "approve", round), ("travel_agent", "approve", round)]


def fixed(agent: str, round: int) -> list[tuple[str, str, int]]:
    return [("travel_agent", "revise", round), (agent, "revise", round)]


# --- the main run ---


def test_clean_first_draft_is_approved_with_two_calls(run, world, scenarios) -> None:
    scenario = scenarios["s1"]
    model = Model([eth(scenario)], [schedule(days_of(scenario, "clean"))])
    result = run(model, scenario)

    assert events(result) == [*ROUND_1[:2], *approved(1)]
    assert model.order == ["budget", "itinerary"]
    assert result.plan["status"] == "feasible"
    assert result.plan["documents"] == []
    opening = result.trace[0]["summary"]
    assert "אתונה" in opening and "יעל" in opening  # blocked, and why


def test_std_15_hard_veto_is_fixed_in_round_2(run, world, scenarios) -> None:
    scenario = scenarios["s1"]
    model = Model(
        [eth(scenario)], [schedule(days_of(scenario, kind)) for kind in ("broken", "clean")]
    )
    result = run(model, scenario)

    assert events(result) == [*ROUND_1, *fixed("itinerary", 2), *approved(2)]
    draft = PlanDraft.model_validate(
        {k: v for k, v in result.plan.items() if k in PlanDraft.model_fields}
    )
    assert result.plan["budget"]["total"] == compute_budget(world, scenario, draft).total
    [veto] = summaries(result, "compliance", "veto")
    assert veto.startswith("חוק") and "A-ETH-03" in veto

    facts, reason = summaries(result, "budget", "propose")[0].split("נימוק המודל:")
    for fact in ("אילת", "T-ETH-B1", "T-ETH-R2", "H-ETH-1", "11,600"):
        assert fact in facts
    assert reason.strip() == "כי זה מתאים"
    facts, reason = summaries(result, "itinerary", "revise")[0].split("נימוק המודל:")
    assert "A-ETH-08" in facts and "2,415" in facts and reason.strip() == "לוח מאוזן"


def test_quality_rejection_while_a_round_is_left_is_a_veto(run, scenarios) -> None:
    scenario = scenarios["s1"]
    answers = [schedule(days_of(scenario, kind)) for kind in ("open_wish", "clean")]
    result = run(Model([eth(scenario)], answers), scenario)
    assert events(result)[2] == ("compliance", "veto", 1)
    assert summaries(result, "compliance", "veto")[0].startswith("איכות")


def test_sum_of_an_unknown_id_is_called_partial(run, scenarios) -> None:
    scenario = scenarios["s1"]
    unknown = eth(scenario, hotel="H-ETH-99")
    model = Model([unknown, eth(scenario)], [schedule(days_of(scenario, "clean"))])
    result = run(model, scenario)
    assert "חלקי" in summaries(result, "budget", "propose")[0]
    assert "חלקי" not in summaries(result, "budget", "revise")[0]


def test_std_16_later_prompts_hold_every_earlier_finding(run, scenarios) -> None:
    scenario = scenarios["s1"]
    answers = [schedule(days_of(scenario, kind)) for kind in ("broken", "open_wish", "clean")]
    model = Model([eth(scenario)], answers)
    run(model, scenario)

    first, second, third = model.asked("itinerary")
    assert first["revision"] is None and first["previous"] is None
    assert second["revision"]["round"] == 2 and second["revision"]["earlier_rounds"] == []
    [hard] = second["revision"]["findings"]
    assert (hard["severity"], hard["code"], hard["ids"]) == ("HARD_VETO", "STEPS", ["A-ETH-03"])
    assert second["previous"]["days"][2]["items"][0]["activity_id"] == "A-ETH-03"
    assert third["revision"]["round"] == 3
    assert [f["code"] for f in third["revision"]["findings"]] == ["SOFT_WISH"]
    assert third["revision"]["earlier_rounds"] == [hard]


def test_a_finding_that_is_still_open_is_not_sent_twice(run, scenarios) -> None:
    scenario = scenarios["s1"]
    answers = [schedule(days_of(scenario, kind)) for kind in ("open_wish", "open_wish", "clean")]
    model = Model([eth(scenario)], answers)
    run(model, scenario)
    revision = model.asked("itinerary")[2]["revision"]
    assert len(revision["findings"]) == 1 and revision["earlier_rounds"] == []


# --- closing (STD-26, 27, 43) ---


def test_std_26_note_open_in_the_last_round_becomes_a_warning(run, scenarios) -> None:
    scenario = scenarios["s1"]
    answers = [schedule(days_of(scenario, kind)) for kind in ("worse", "worse", "open_wish")]
    result = run(Model([eth(scenario)], answers), scenario)

    assert events(result)[-5:] == [("compliance", "veto", 2), *fixed("itinerary", 3), *approved(3)]
    assert result.plan["status"] == "feasible"
    [tradeoff] = without_destination_entry(result.plan)
    assert "חיי לילה" in tradeoff["issue"]
    [approve] = summaries(result, "compliance", "approve")
    assert "חיי לילה" in approve


@pytest.mark.parametrize(
    ("last", "rejected"),
    [("broken", True), ("worse", False), ("empty", False)],
)
def test_std_27_returns_to_the_better_earlier_draft(run, scenarios, last, rejected) -> None:
    scenario = scenarios["s1"]
    answers = [schedule(days_of(scenario, kind)) for kind in ("broken", "open_wish", last)]
    result = run(Model([eth(scenario)], answers), scenario)

    veto = [("compliance", "veto", 3)] if rejected else []
    closing = [*fixed("itinerary", 3), *veto, ("travel_agent", "revise", 3), *approved(3)]
    assert events(result)[-len(closing):] == closing
    back = summaries(result, "travel_agent", "revise")[-1]
    assert "סבב 2" in back
    # No veto recorded the notes of a legal last draft, so they are listed here.
    assert ("חוקית" in back) is not rejected
    assert ("יום אמצע" in back and "2027-03-08" in back) is not rejected
    assert "חיי לילה" in summaries(result, "compliance", "approve")[0]
    assert result.plan["days"] == days_of(scenario, "open_wish")


def test_std_27_last_round_that_ends_at_the_logistics_gate(run, scenarios) -> None:
    scenario = scenarios["s1"]
    noisy = eth(scenario, hotel="H-ETH-2")
    model = Model(
        [noisy, noisy, eth(scenario, hotel="H-ETH-99")], [schedule(days_of(scenario, "clean"))]
    )
    result = run(model, scenario)

    closing = [
        *fixed("budget", 3), ("compliance", "veto", 3), ("travel_agent", "revise", 3), *approved(3),
    ]
    assert events(result)[-len(closing):] == closing
    assert result.plan["lodging"][0]["hotel_id"] == "H-ETH-2"


def test_std_43_day_empty_for_lack_of_money_is_named_and_does_not_block(
    run, world, scenarios
) -> None:
    scenario = scenarios["s1"]
    poor = next(t for t in scenario.travelers if t.personal_budget_ils is not None)
    days = days_of(scenario, "clean")
    people = days[3]["items"][0]["traveler_ids"]
    days[3]["items"][0]["traveler_ids"] = [i for i in people if i != poor.id]
    cost = compute_budget(world, scenario, eth_draft(scenario, days=days)).per_traveler[poor.id]
    capped = [
        t.model_copy(update={"personal_budget_ils": cost}) if t.id == poor.id else t
        for t in scenario.travelers
    ]
    result = run(
        Model([eth(scenario)], [schedule(days)]), scenario.model_copy(update={"travelers": capped})
    )

    assert events(result) == [*ROUND_1[:2], *approved(1)]
    [approve] = summaries(result, "compliance", "approve")
    assert "2027-03-10" in approve and poor.name in approve
    [tradeoff] = without_destination_entry(result.plan)
    assert tradeoff["traveler_id"] == poor.id


def test_general_tradeoff_of_the_model_is_written_without_null(run, scenarios) -> None:
    scenario = scenarios["s1"]
    general = {"issue": "ערב מפוצל", "decision": "חלק יוצאים", "reason": "בחירה"}
    answer = schedule(days_of(scenario, "clean"), tradeoffs=[general])
    result = run(Model([eth(scenario)], [answer]), scenario)
    assert without_destination_entry(result.plan) == [general]


# --- non-convergence and the empty-plan gate (STD-17, 57) ---


def test_std_17_three_hard_vetoes_are_non_convergence(run, scenarios) -> None:
    scenario = scenarios["s1"]
    model = Model([eth(scenario)], [schedule(days_of(scenario, "broken"))] * 3)
    result = run(model, scenario)

    assert events(result)[-2:] == [("compliance", "veto", 3), ("travel_agent", "escalate", 3)]
    assert "approve" not in {action for _, action, _ in events(result)}
    assert result.error_code == "ERR_NOT_CONVERGED"
    assert model.order == ["budget", "itinerary", "itinerary", "itinerary"]
    drafts = json.loads((result.saved / "drafts.json").read_text(encoding="utf-8"))
    assert [(d["round"], d["best"]) for d in drafts] == [(1, False), (2, False), (3, False)]
    assert all(d["report"]["hard_violations"] for d in drafts)


def test_std_57_empty_plan_is_vetoed_before_the_escalation(run, scenarios) -> None:
    """The last round has only quality notes, and no earlier draft passes the gate."""
    scenario = scenarios["s1"]
    answers = [schedule(days_of(scenario, kind)) for kind in ("broken", "empty", "empty")]
    result = run(Model([eth(scenario)], answers), scenario)

    assert events(result)[-4:] == [
        *fixed("itinerary", 3), ("compliance", "veto", 3), ("travel_agent", "escalate", 3),
    ]
    last = summaries(result, "compliance", "veto")[-1]
    assert last.startswith("איכות") and "ריקה" in last and "סבב 3" in last


def _no_money_left(world, scenario: Scenario) -> tuple[Scenario, LogisticsProposal]:
    """The group budget is exactly the cheapest trip, so nothing can be revised."""
    ids, start, end = traveler_ids(scenario), scenario.trip.start_date, scenario.trip.end_date
    slow = next(t.id for t in scenario.travelers if t.max_steps is not None)
    fast = [i for i in ids if i != slow]
    stay = {"check_in": start, "check_out": end}
    doubles = [{"room_type": "double", "traveler_ids": fast[n : n + 2]} for n in (0, 2)]
    single = [{"room_type": "single", "traveler_ids": [slow]}]
    draft = eth_draft(
        scenario,
        transport=[
            {"transport_id": "T-ETH-B1", "date": start, "traveler_ids": ids},
            {"transport_id": "T-ETH-B2", "date": end, "traveler_ids": ids},
        ],
        lodging=[
            {"hotel_id": "H-ETH-3", **stay, "rooms": doubles},
            {"hotel_id": "H-ETH-2", **stay, "rooms": single},
        ],
    )
    [found] = [f for f in preflight_check(world, scenario) if f.destination == "ETH"]
    return (
        scenario.model_copy(update={"group_budget_ils": found.min_cost_ils}), logistics(draft),
    )


def test_early_non_convergence_keeps_the_round_that_just_ended(run, world, scenarios) -> None:
    scenario, cheapest = _no_money_left(world, scenarios["s1"])
    result = run(Model([cheapest], [schedule([])]), scenario)

    assert events(result) == [
        *ROUND_1[:2], ("compliance", "veto", 1), ("travel_agent", "escalate", 1),
    ]
    assert "ריקה" in summaries(result, "compliance", "veto")[0]
    assert result.error_code == "ERR_NOT_CONVERGED"


def test_return_for_revision_names_the_findings_in_hebrew(run, scenarios) -> None:
    scenario = scenarios["s1"]
    answers = [schedule(days_of(scenario, kind)) for kind in ("worse", "clean")]
    result = run(Model([eth(scenario, hotel="H-ETH-2"), eth(scenario)], answers), scenario)
    [sent] = summaries(result, "travel_agent", "revise")
    assert "יום אמצע ריק" in sent and "בקשה שלא מולאה" in sent
    assert not re.search(r"[A-Z]{3,}_", sent)


def test_every_finding_code_has_a_hebrew_name() -> None:
    codes = get_args(ViolationDetail.model_fields["code"].annotation)
    assert set(FINDING_HE) == set(codes)


def test_a_rejected_output_is_saved_with_its_reasons(run, scenarios, monkeypatch) -> None:
    """Should never happen: it means that our own gates disagree."""
    scenario = scenarios["s1"]
    monkeypatch.setattr(travel_agent, "check_output", lambda *_: ["first", "second"])
    result = run(Model([eth(scenario)], [schedule(days_of(scenario, "clean"))]), scenario)
    assert result.error_code == "ERR_OUTPUT_REJECTED"
    saved = json.loads((result.saved / "rejected_output.json").read_text(encoding="utf-8"))
    assert saved["reasons"] == ["first", "second"]
    assert saved["plan"]["days"] == days_of(scenario, "clean")


# --- s2: Friday, Saturday and a tight personal cap ---


def test_s2_saturday_mistake_is_fixed_and_passes_the_official_validator(run, scenarios) -> None:
    scenario = scenarios["s2"]
    ids = traveler_ids(scenario)
    party = [t.id for t in scenario.travelers if "חיי לילה" in t.wishes]

    def week(friday: tuple, saturday: tuple) -> ItineraryProposal:
        return schedule(
            [
                day("2027-03-11", ("A-ETH-06", "14:00", "15:30", ids)),
                day("2027-03-12", (*friday, ids), ("A-ETH-07", "20:30", "23:30", party)),
                day("2027-03-13", (*saturday, ids)),
                day("2027-03-14", ("A-ETH-04", "17:00", "19:00", ids)),
            ]
        )

    hike, spa = ("A-ETH-01", "09:00", "12:00"), ("A-ETH-08", "10:00", "12:00")
    result = run(Model([eth(scenario)], [week(hike, spa), week(spa, hike)]), scenario)

    assert events(result) == [*ROUND_1, *fixed("itinerary", 2), *approved(2)]
    [veto] = summaries(result, "compliance", "veto")
    assert "A-ETH-08" in veto and "2027-03-13" in veto
    assert result.plan["budget"]["total"] == 14015
    assert without_destination_entry(result.plan) == []
    assert "רק יעד אחד אפשרי" in result.plan["tradeoffs"][-1]["issue"]


# --- the logistics gate and the kept schedule (STD-56, 58) ---


def test_std_56_bad_logistics_never_reach_itinerary(run, scenarios) -> None:
    scenario = scenarios["s1"]
    model = Model(
        [eth(scenario, outbound="T-ETH-99"), eth(scenario)],
        [schedule(days_of(scenario, "clean"))],
    )
    result = run(model, scenario)

    assert model.order == ["budget", "budget", "itinerary"]
    assert events(result) == [
        ("budget", "propose", 1), ("compliance", "veto", 1),
        *fixed("budget", 2), ("itinerary", "propose", 2), *approved(2),
    ]
    revision = model.asked("budget")[1]
    assert revision["previous"]["transport"][0]["transport_id"] == "T-ETH-99"
    assert {f["severity"] for f in revision["revision"]["findings"]} == {"HARD_VETO"}
    assert model.asked("itinerary")[0]["revision"] is None


def test_std_58_clean_schedule_is_kept_after_a_budget_revision(run, scenarios) -> None:
    """STD-56 too: a noisy hotel alone does not stop at the gate."""
    scenario = scenarios["s1"]
    model = Model(
        [eth(scenario, hotel="H-ETH-2"), eth(scenario)], [schedule(days_of(scenario, "clean"))]
    )
    result = run(model, scenario)

    assert events(result) == [*ROUND_1, *fixed("budget", 2), *approved(2)]
    assert model.order == ["budget", "itinerary", "budget"]
    assert "נשמר" in summaries(result, "compliance", "approve")[0]
    assert result.plan["lodging"][0]["hotel_id"] == "H-ETH-1"


def test_std_58_open_budget_wish_is_still_a_veto(run, scenarios) -> None:
    scenario = scenarios["s1"]
    noisy = eth(scenario, hotel="H-ETH-2")
    model = Model([noisy, noisy, eth(scenario)], [schedule(days_of(scenario, "clean"))])
    result = run(model, scenario)

    assert events(result) == [
        *ROUND_1, *fixed("budget", 2), ("compliance", "veto", 2),
        *fixed("budget", 3), *approved(3),
    ]
    assert "נשמר" in summaries(result, "compliance", "veto")[1]


def test_std_58_broken_schedule_is_revised_from_the_fresh_findings(run, scenarios) -> None:
    scenario = scenarios["s1"]
    late = [d for n, d in enumerate(days_of(scenario, "clean")) if n > 0]
    model = Model(
        [eth(scenario, hotel="H-ETH-2"), eth(scenario, outbound="T-ETH-F2")],
        [schedule(days_of(scenario, "clean")), schedule(late)],
    )
    result = run(model, scenario)

    assert events(result) == [
        *ROUND_1, *fixed("budget", 2), ("itinerary", "revise", 2), *approved(2),
    ]
    seen = model.asked("itinerary")[1]
    assert {f["code"] for f in seen["revision"]["findings"]} == {"TIMING"}
    assert seen["previous"]["days"] == days_of(scenario, "clean")


def test_std_58_new_destination_starts_from_nothing(run, scenarios) -> None:
    scenario = scenarios["s1"]
    london = clean_lon_draft(scenario)
    model = Model(
        [eth(scenario, hotel="H-ETH-2"), logistics(london)],
        [
            schedule(days_of(scenario, "clean")),
            schedule([d.model_dump() for d in london.days]),
        ],
    )
    result = run(model, scenario)

    assert events(result) == [
        *ROUND_1, *fixed("budget", 2), ("itinerary", "propose", 2), *approved(2),
    ]
    seen = model.asked("itinerary")[1]
    assert (seen["previous"], seen["revision"], seen["destination"]) == (None, None, "LON")
    assert result.plan["documents"]


# --- alternatives (STD-18, 31, 41, 57) ---

LINES = ["אילת: אינה בחוץ לארץ", "אתונה: הדרכון של יעל", "לונדון: חורגת מהתקציב"]


def narrative(question: str = "מה לבחור?") -> str:
    return json.dumps({"violated_constraints": LINES, "question_for_human": question})


def _s4(scenario: Scenario) -> tuple[list, list]:
    """Valid answers of `budget` and `itinerary` for Eilat, London and then Athens."""
    london = clean_lon_draft(scenario)
    return (
        [eth(scenario), logistics(london), logistics(ath_draft(scenario))],
        [
            schedule(days_of(scenario, "clean")),
            schedule([d.model_dump() for d in london.days]),
            schedule(clean_days(scenario, "ATH")),
        ],
    )


def _someone_home(world, scenario: Scenario) -> tuple[LogisticsProposal, ItineraryProposal]:
    """Valid answers for Athens without the traveler whose passport blocks it."""
    [athens] = [f for f in preflight_check(world, scenario) if f.destination == "ATH"]
    rest = _without(scenario, athens.blockers[0].offending_ids[0])
    ids = traveler_ids(rest)
    rooms = [{"room_type": "double", "traveler_ids": ids[n : n + 2]} for n in (0, 2)]
    booking = ath_draft(scenario).lodging[0].model_dump() | {"rooms": rooms}
    return logistics(ath_draft(rest, lodging=[booking])), schedule(clean_days(rest, "ATH"))


def test_std_18_three_alternatives_and_one_escalation(run, scenarios) -> None:
    scenario = scenarios["s4"]
    model = Model(*_s4(scenario), [narrative()])
    result = run(model, scenario)

    one = [("budget", "propose", 1), ("itinerary", "propose", 1), ("compliance", "approve", 1)]
    assert events(result) == [*one, *one, *one, ("travel_agent", "escalate", 1)]
    assert result.plan["status"] == "infeasible"
    alternatives = result.plan["alternatives"]
    assert [a["relaxes"] for a in alternatives] == [["abroad_only"], ["budget"], ["passport"]]
    assert alternatives[0]["documents"] == []
    assert alternatives[2]["traveler_ids"] == traveler_ids(scenario)
    assert alternatives[2]["budget"]["total"] <= scenario.group_budget_ils
    for word in ("יעד אפשרי", "יעד אחד אפשרי"):
        assert all(word not in t["issue"] for a in alternatives for t in a["tradeoffs"])
    first, second, third = summaries(result, "compliance", "approve")
    assert "חלופה 1" in first and "חלופה 2" in second and "תקציב" in second
    assert "חלופה 3" in third and "דרכון" in third
    # STD-41 and STD-53: the numbers the model left out were added by code
    question = result.plan["question_for_human"]
    assert "21,305" in question and "20.5.2027" in question and "11.6.2027" in question
    assert question.count("?") == 1
    assert "4,305" in result.plan["violated_constraints"][2]
    assert model.client.logical_calls == 7


def test_std_18_two_are_enough_when_every_other_candidate_is_dropped(run, scenarios) -> None:
    scenario = scenarios["s4"]
    budget, itinerary = _s4(scenario)
    bad = eth(scenario)  # not a destination that the last two candidates open
    model = Model([*budget[:2], *[bad] * 4], itinerary[:2], [narrative()])
    result = run(model, scenario)
    assert [a["relaxes"] for a in result.plan["alternatives"]] == [["abroad_only"], ["budget"]]
    assert "20.5.2027" not in result.plan["question_for_human"]
    assert "20.5.2027" in result.plan["violated_constraints"][1]


def test_failed_call_in_the_third_alternative_stops_and_a_rerun_continues(
    run, scenarios, tmp_path
) -> None:
    scenario, cache = scenarios["s4"], ResponseCache(tmp_path / "cache")
    budget, itinerary = _s4(scenario)
    result = run(Model([*budget[:2], *[DOWN] * 3], itinerary[:2], cache=cache), scenario)
    assert result.plan is None and result.error_code == "ERR_LLM_API_TRANSIENT"

    again = Model(budget[2:], itinerary[2:], [narrative()], cache=cache)
    assert len(run(again, scenario).plan["alternatives"]) == 3
    assert again.order == ["budget", "itinerary", "narrative"] and again.client.cache_hits == 4


def test_std_18_dropped_candidate_has_no_number(run, world, scenarios) -> None:
    scenario = scenarios["s4"]
    budget, itinerary = _s4(scenario)
    fourth = _someone_home(world, scenario)
    bad = [eth(scenario, outbound="T-ETH-99")] * 2
    result = run(
        Model([*bad, *budget[1:], fourth[0]], [*itinerary[1:], fourth[1]], [narrative()]), scenario
    )

    relaxed = [a["relaxes"] for a in result.plan["alternatives"]]
    assert relaxed == [["budget"], ["passport"], ["everyone_travels"]]
    dropped = [e for e in result.trace if "יעד בחו" in e["summary"] and "מועמד" in e["summary"]]
    assert [(e["agent"], e["action"], e["round"]) for e in dropped] == [
        ("budget", "propose", 1), ("compliance", "veto", 1),
        *fixed("budget", 2), ("compliance", "veto", 2),
    ]
    numbered = [e for e in result.trace[:-1] if re.search(r"חלופה \d", e["summary"])]
    assert [(e["agent"], e["action"]) for e in numbered] == [("compliance", "approve")] * 3
    assert [f"חלופה {n}" in e["summary"] for n, e in enumerate(numbered, 1)] == [True] * 3


def test_alternative_returns_to_its_first_attempt_inside_round_2(run, scenarios) -> None:
    scenario = scenarios["s4"]
    budget, [_, *others] = _s4(scenario)
    tries = [schedule(days_of(scenario, kind)) for kind in ("open_wish", "broken")]
    result = run(Model(budget, [*tries, *others], [narrative()]), scenario)

    assert events(result)[:8] == [
        *ROUND_1, *fixed("itinerary", 2), ("compliance", "veto", 2),
        ("travel_agent", "revise", 2), ("compliance", "approve", 2),
    ]
    [tradeoff] = result.plan["alternatives"][0]["tradeoffs"]
    assert "חיי לילה" in tradeoff["issue"]


def test_std_57_empty_alternative_is_vetoed_and_dropped(run, world, scenarios) -> None:
    scenario = scenarios["s4"]
    budget, itinerary = _s4(scenario)
    fourth = _someone_home(world, scenario)
    empty = [schedule([])] * 2
    result = run(
        Model([*budget, fourth[0]], [*empty, *itinerary[1:], fourth[1]], [narrative()]), scenario
    )
    assert events(result)[5] == ("compliance", "veto", 2)
    assert "ריקה" in result.trace[6]["summary"]
    assert [a["destination"] for a in result.plan["alternatives"]] == ["LON", "ATH", "ATH"]


def _athens_only(scenario: Scenario) -> Scenario:
    return scenario.model_copy(update={"destinations_allowed": ["ATH"]})


def _without(scenario: Scenario, *names: str) -> Scenario:
    left = [t for t in scenario.travelers if t.id not in names]
    return scenario.model_copy(update={"travelers": left})


def test_std_18_only_who_caused_the_block_stays_home(run, world, scenarios) -> None:
    """abroad_only and budget open nothing in Athens, so they are skipped with no call."""
    scenario = _athens_only(scenarios["s4"])
    [found] = preflight_check(world, scenario)
    [blocked] = [b.offending_ids[0] for b in found.blockers]
    rest = _without(scenario, blocked)

    def room(kind: str, *ids: str) -> dict:
        return {"room_type": kind, "traveler_ids": list(ids)}

    def four(*rooms: dict, people: Scenario = rest) -> LogisticsProposal:
        booking = ath_draft(scenario).lodging[0].model_dump() | {"rooms": list(rooms)}
        return logistics(ath_draft(people, lodging=[booking]))

    ids = traveler_ids(rest)
    good = four(room("double", *ids[:2]), room("double", *ids[2:]))
    # The model also leaves home someone who has nothing to do with the passport.
    three = four(room("double", *ids[:2]), room("single", ids[2]), people=_without(rest, ids[3]))
    model = Model(
        [logistics(ath_draft(scenario)), three, good],
        [schedule(clean_days(scenario, "ATH")), schedule(clean_days(rest, "ATH"))],
        [json.dumps({"violated_constraints": ["אתונה: הדרכון"], "question_for_human": "מה?"})],
    )
    result = run(model, scenario)

    assert [a["relaxes"] for a in result.plan["alternatives"]] == [["passport"], ["everyone_travels"]]
    assert result.plan["alternatives"][1]["traveler_ids"] == ids
    assert model.asked("budget")[1]["relaxes"] == ["everyone_travels"]
    assert [t["id"] for t in model.asked("budget")[1]["travelers"]] == ids
    assert ("compliance", "veto", 1) in events(result)
    assert "בלי יעל" in summaries(result, "compliance", "approve")[1]


@pytest.mark.parametrize("where", ["logistics", "activities"])
def test_who_stays_home_cannot_be_put_back(run, world, scenarios, where) -> None:
    scenario = _athens_only(scenarios["s4"])
    [found] = preflight_check(world, scenario)
    home = found.blockers[0].offending_ids[0]
    rest = _without(scenario, home)
    ids = traveler_ids(rest)
    rooms = [{"room_type": "double", "traveler_ids": ids[n : n + 2]} for n in (0, 2)]
    booking = ath_draft(scenario).lodging[0].model_dump() | {"rooms": rooms}
    everyone, good = logistics(ath_draft(scenario)), logistics(ath_draft(rest, lodging=[booking]))
    all_days = schedule(clean_days(scenario, "ATH"))
    rest_days = schedule(clean_days(rest, "ATH"))
    if where == "logistics":
        model = Model([everyone, everyone, good], [all_days, rest_days])
    else:
        model = Model([everyone, good], [all_days, all_days, rest_days])
    model.script["narrative"] = [
        json.dumps({"violated_constraints": ["אתונה: הדרכון"], "question_for_human": "מה?"})
    ]
    result = run(model, scenario)

    [veto] = summaries(result, "compliance", "veto")
    assert home in veto and "חוק" in veto
    second = result.plan["alternatives"][1]
    assert second["relaxes"] == ["everyone_travels"] and second["traveler_ids"] == ids
    assert home not in json.dumps(second)


def test_too_few_alternatives_write_nothing(run, scenarios) -> None:
    scenario = _athens_only(scenarios["s4"])
    model = Model([eth(scenario)] * 4, [])  # a destination that is not allowed
    result = run(model, scenario)
    assert result.error_code == "ERR_ALTERNATIVES_INSUFFICIENT"
    assert events(result)[-1] == ("travel_agent", "escalate", 1)


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        ([DOWN] * 3, "ERR_LLM_API_TRANSIENT"),
        ([FakeAPIError(429, "limit per day")], "ERR_DAILY_QUOTA"),
        (["not json"] * 2, "ERR_LLM_SCHEMA_VIOLATION"),
    ],
)
def test_std_31_42_failed_narrative_still_gives_an_output(run, scenarios, failure, code) -> None:
    scenario = scenarios["s4"]
    result = run(Model(*_s4(scenario), failure), scenario)
    assert result.narrative_problems == [code]
    assert result.plan["question_for_human"].startswith("נועה")
    assert len(result.plan["violated_constraints"]) == 3
    question = result.plan["question_for_human"]
    assert "חלופה 3, אתונה" in question and "11.6.2027" in question and question.count("?") == 1


def test_narrative_sees_the_alternatives_in_their_numbers(run, scenarios) -> None:
    scenario = scenarios["s4"]
    model = Model(*_s4(scenario), [narrative()])
    run(model, scenario)
    seen = NarrativeInput.model_validate(model.asked("narrative")[0])
    assert [(a.number, a.destination_name) for a in seen.alternatives] == [
        (1, "אילת"), (2, "לונדון"), (3, "אתונה"),
    ]


# --- failures, resume and cache (STD-28, 30, 42, 60) ---


def test_std_30_42_failed_call_writes_nothing_and_a_rerun_continues(
    run, scenarios, tmp_path
) -> None:
    scenario, cache = scenarios["s1"], ResponseCache(tmp_path / "cache")
    first = Model([eth(scenario)], [DOWN] * 3, cache=cache)
    result = run(first, scenario)
    assert result.error_code == "ERR_LLM_API_TRANSIENT"
    assert events(result) == [("budget", "propose", 1)]

    second = Model([], [schedule(days_of(scenario, "clean"))], cache=cache)
    assert run(second, scenario).plan["status"] == "feasible"
    assert second.order == ["itinerary"] and second.client.cache_hits == 1

    third = Model()
    assert run(third, scenario).skipped is True
    assert third.calls == []
    forced = Model(cache=cache)
    assert run(forced, scenario, force=True).skipped is False
    assert forced.calls == [] and forced.client.cache_hits == 2


def test_std_42_call_limit_saves_the_best_draft_and_writes_nothing(run, scenarios) -> None:
    scenario = scenarios["s1"]
    answers = [schedule(days_of(scenario, kind)) for kind in ("open_wish", "worse")]
    model = Model([eth(scenario)], answers, max_logical_calls=3)
    result = run(model, scenario)

    assert result.error_code == "ERR_CIRCUIT_BREAKER_TRIPPED"
    drafts = json.loads((result.saved / "drafts.json").read_text(encoding="utf-8"))
    assert [(d["round"], d["best"]) for d in drafts] == [(1, True), (2, False)]
    PlanDraft.model_validate(drafts[0]["draft"])


def test_rejected_answer_is_saved_raw_and_folders_never_collide(run, scenarios) -> None:
    scenario = scenarios["s1"]
    folders = [run(Model(["bad", "still bad"]), scenario).saved for _ in range(3)]
    assert len(set(folders)) == 3
    for folder in folders:
        assert (folder / "raw.txt").read_text(encoding="utf-8") == "still bad"
        assert re.fullmatch(r"s1_[0-9_]+", folder.name)  # legal on Windows
        assert folder.parent.name == "run"


def test_an_old_output_is_not_touched_by_a_failed_run(world, scenarios, tmp_path) -> None:
    scenario = scenarios["s1"]
    out, runs = tmp_path / "out", tmp_path / "runs"
    good = Model([eth(scenario)], [schedule(days_of(scenario, "clean"))])
    run_scenario(good.client, world, scenario, out, runs)
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    failed = run_scenario(Model([DOWN] * 3).client, world, scenario, out, runs, force=True)
    assert failed.plan is None
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before


def test_std_60_no_cache_does_not_read_but_still_writes(run, scenarios, tmp_path) -> None:
    scenario, root = scenarios["s1"], tmp_path / "cache"
    run(
        Model([eth(scenario)], [schedule(days_of(scenario, "broken"))] * 3, cache=ResponseCache(root)),
        scenario,
    )
    fresh = Model(
        [eth(scenario)], [schedule(days_of(scenario, "clean"))],
        cache=ResponseCache(root, read=False),
    )
    assert run(fresh, scenario).plan["status"] == "feasible"
    assert fresh.order == ["budget", "itinerary"] and fresh.client.cache_hits == 0

    replay = Model(cache=ResponseCache(root))
    assert run(replay, scenario, force=True).plan["status"] == "feasible"
    assert replay.calls == [] and replay.client.cache_hits == 2


def test_std_28_two_runs_on_one_client_count_separately(run, scenarios) -> None:
    """Only the three model roles are ever called; `compliance` is not one of them."""
    scenario = scenarios["s1"]
    model = Model([eth(scenario)] * 2, [schedule(days_of(scenario, "clean"))] * 2)
    for _ in range(2):
        run(model, scenario, force=True)
        assert model.client.logical_calls == 2
    assert set(model.order) == {"budget", "itinerary"}


# --- tradeoffs of hard limits (STD-62) ---

WRONG = "מגבלת כשירות רפואית/צעדים"


def _excluded(scenario: Scenario, days: list[dict], activity: str) -> ItineraryProposal:
    """One more activity, which the traveler with the step limit cannot join."""
    limited = traveler_with_max_steps(scenario).id
    others = [i for i in traveler_ids(scenario) if i != limited]
    days = json.loads(json.dumps(days))
    days[3]["items"].append(day("", (activity, "13:00", "16:00", others))["items"][0])
    wrong = {"traveler_id": limited, "issue": "לא מתאים", "decision": "בלי", "reason": WRONG}
    return schedule(days, tradeoffs=[wrong])


@pytest.fixture
def guarded(monkeypatch) -> list[dict]:
    """The plans exactly as HardOutputGuard gets them."""
    seen: list[dict] = []
    real = travel_agent.check_output

    def spy(world, scenario, plan, trace):
        seen.append(json.loads(json.dumps(plan)))
        return real(world, scenario, plan, trace)

    monkeypatch.setattr(travel_agent, "check_output", spy)
    return seen


def test_std_62_code_replaces_the_wrong_reason_before_the_guard(
    run, scenarios, guarded
) -> None:
    scenario = scenarios["s1"]
    limited = traveler_with_max_steps(scenario).id
    answers = [
        _excluded(scenario, days_of(scenario, kind), "A-ETH-03") for kind in ("open_wish", "clean")
    ]
    model = Model([eth(scenario)], answers)
    result = run(model, scenario)

    [item] = without_destination_entry(result.plan)
    assert item["traveler_id"] == limited
    assert "A-ETH-03" in item["decision"] and "40 מדרגות" in item["decision"]
    assert guarded[0]["tradeoffs"] == result.plan["tradeoffs"]
    # The model gets its own words back, so no prompt and no cache key changes.
    assert model.asked("itinerary")[1]["previous"]["tradeoffs"][0]["reason"] == WRONG


def test_std_62_every_alternative_is_normalized(run, scenarios, guarded) -> None:
    scenario = scenarios["s4"]
    limited = traveler_with_max_steps(scenario).id
    london = clean_lon_draft(scenario)
    answers = [
        _excluded(scenario, days_of(scenario, "clean"), "A-ETH-03"),
        _excluded(scenario, [*days_of(scenario, "clean")[:1], *clean_days(scenario, "LON")],
                  "A-LON-03"),
    ]
    answers[1].days[0].items.clear()
    climb = _excluded(scenario, [day("2027-03-07"), *clean_days(scenario, "ATH")], "A-ATH-01")
    model = Model(
        [eth(scenario), logistics(london), logistics(ath_draft(scenario))],
        [*answers, climb], [narrative()],
    )
    result = run(model, scenario)

    first, second, third = result.plan["alternatives"]
    [steps] = [t for t in third["tradeoffs"] if t.get("traveler_id") == limited]
    assert "A-ATH-01" in steps["decision"] and "מדרגות" in steps["decision"]
    [steps] = first["tradeoffs"]
    assert steps["traveler_id"] == limited and "40 מדרגות" in steps["decision"]
    steps, split = second["tradeoffs"]
    assert steps["traveler_id"] == limited and "60 מדרגות" in steps["decision"]
    assert "traveler_id" not in split and "H-LON-2" in split["decision"]
    assert WRONG not in json.dumps(result.plan, ensure_ascii=False)
    assert [a["tradeoffs"] for a in guarded[0]["alternatives"]] == [
        first["tradeoffs"], [steps, split], third["tradeoffs"],
    ]


def test_std_62_open_finding_and_code_entry_both_stay(run, scenarios) -> None:
    """The finding is about the activity that the excluded traveler has at the same time."""
    scenario = scenarios["s1"]
    limited = traveler_with_max_steps(scenario).id
    others = [i for i in traveler_ids(scenario) if i != limited]
    days = days_of(scenario, "clean")
    days[3]["items"].append(day("", ("A-ETH-03", "13:30", "15:30", others))["items"][0])
    # The spa of the day before again, although other activities are free.
    days[3]["items"].append(day("", ("A-ETH-08", "13:30", "15:30", [limited]))["items"][0])
    result = run(Model([eth(scenario)], [schedule(days)] * 3), scenario)

    mine = [
        t for t in without_destination_entry(result.plan) if t["traveler_id"] == limited
    ]
    assert len(mine) == 2
    assert "A-ETH-08" in mine[0]["issue"]
    assert "A-ETH-03" in mine[1]["decision"] and "A-ETH-08" in mine[1]["decision"]


# --- the choice of destination (SPEC §6, "Destination tradeoff") ---


def test_destination_entry_is_in_the_plan_and_not_in_the_trace(run, scenarios, guarded) -> None:
    scenario = scenarios["s1"]
    result = run(Model([eth(scenario)], [schedule(days_of(scenario, "clean"))]), scenario)
    [entry] = result.plan["tradeoffs"]
    text = " ".join(entry.values())
    for fact in ("אילת", "לונדון", "6,240", "21,305", f"{result.plan['budget']['total']:,}"):
        assert fact in text, fact
    assert guarded[0]["tradeoffs"] == [entry]
    assert "21,305" not in json.dumps(result.trace, ensure_ascii=False)

"""Edge cases the STD matrix did not reach: bad model output, routing and tight budgets."""

from __future__ import annotations

import copy

from src.config import AppConfig
from src.llm_client import LLMClient
from src.models import ComplianceReport, RoomAssignment, TradeoffItem, ViolationDetail
from src.orchestrator.best_draft import BestDraft, demote_to_warnings
from src.tools.budget_calc import compute_budget
from src.tools.preflight import preflight_check
from src.tools.quality_check import check_quality, review_draft
from tests.helpers import (
    codes,
    day,
    eth_draft,
    lon_draft,
    traveler_ids,
    traveler_with_wish,
    vegetarian_traveler,
)

RELAX_TRAVEL = {"everyone_travels"}


def _hard(world, scenario, draft, relax=None):
    return codes(review_draft(world, scenario, draft, relax).hard_violations)


def test_empty_traveler_list_is_vetoed_even_when_relaxed(world, scenarios) -> None:
    """validate.py reads an empty list as "everyone", so it can never be a valid plan."""
    empty = eth_draft(scenarios["s1"], traveler_ids=[], transport=[], lodging=[], days=[])

    assert "EVERYONE_TRAVELS" in _hard(world, scenarios["s1"], empty, RELAX_TRAVEL)


def test_duplicate_traveler_id_is_vetoed(world, scenarios) -> None:
    ids = traveler_ids(scenarios["s1"])

    draft = eth_draft(scenarios["s1"], traveler_ids=[*ids, ids[0]])

    assert "GROUNDING" in _hard(world, scenarios["s1"], draft)


def test_excluded_traveler_left_in_bookings_is_vetoed(world, scenarios) -> None:
    scenario = scenarios["s1"]
    ids = traveler_ids(scenario)
    staying, gone = ids[:4], ids[4]
    clean = eth_draft(scenario)
    trimmed = eth_draft(
        scenario,
        traveler_ids=staying,
        transport=[t.model_copy(update={"traveler_ids": staying}) for t in clean.transport],
        lodging=[
            clean.lodging[0].model_copy(update={"rooms": clean.lodging[0].rooms[:2]})
        ],
        days=[],
    )
    assert _hard(world, scenario, trimmed, RELAX_TRAVEL) == set()

    for field, value in (
        ("transport", clean.transport),
        ("lodging", clean.lodging),
        ("documents", [{"doc_id": "DOC-UK-ETA", "traveler_ids": [gone]}]),
    ):
        dirty = type(trimmed).model_validate({**trimmed.model_dump(), field: [
            v if isinstance(v, dict) else v.model_dump() for v in value
        ]})
        assert "GROUNDING" in _hard(world, scenario, dirty, RELAX_TRAVEL), field


def test_empty_room_and_empty_activity_are_vetoed(world, scenarios) -> None:
    scenario = scenarios["s1"]
    stay = eth_draft(scenario).lodging[0]
    extra = RoomAssignment(room_type="single", traveler_ids=[])
    room = eth_draft(scenario, lodging=[stay.model_copy(update={"rooms": [*stay.rooms, extra]})])
    activity = eth_draft(scenario, days=[day("2027-03-08", ("A-ETH-01", "09:00", "12:00", []))])

    assert "LODGING" in _hard(world, scenario, room)
    assert "GROUNDING" in _hard(world, scenario, activity)


def test_missing_room_type_is_a_veto_not_a_crash(world, scenarios) -> None:
    scenario = scenarios["s1"]
    draft = eth_draft(scenario)
    suite = RoomAssignment.model_construct(room_type="suite", traveler_ids=traveler_ids(scenario))
    broken = draft.model_copy(
        update={"lodging": [draft.lodging[0].model_copy(update={"rooms": [suite]})]}
    )

    assert "LODGING" in _hard(world, scenario, broken)


def test_demote_accepts_notes_without_two_ids(world, scenarios) -> None:
    scenario = scenarios["s1"]
    traveler = traveler_ids(scenario)[0]

    def note(ids):
        return ViolationDetail(
            code="QUIET_NIGHTLIFE", severity="QUALITY_REVISE", target_agent="itinerary",
            message_he="שיבוץ לבילוי לילה", offending_ids=ids,
        )

    notes = [note([]), note([traveler]), note(["A-ETH-07"])]
    final, warnings = demote_to_warnings(eth_draft(scenario), notes)

    assert [w.severity for w in warnings] == ["WARNING"] * 3
    assert [t.traveler_id for t in final.tradeoffs] == [None, traveler, None]
    assert "A-ETH-07" in final.tradeoffs[2].issue
    again, _ = demote_to_warnings(final, notes)
    assert len(again.tradeoffs) == 3


def test_budget_overrun_is_routed_to_whoever_caused_it(world, scenarios) -> None:
    scenario = scenarios["s1"]
    ids = traveler_ids(scenario)
    busy = eth_draft(scenario, days=[day("2027-03-08", ("A-ETH-02", "08:00", "13:00", ids))])
    report = compute_budget(world, scenario, busy)
    logistics = report.total - report.by_category["activities"]
    capped = ids[0]
    own = report.per_traveler[capped]

    def targets(group, cap=None):
        travelers = [
            t.model_copy(update={"personal_budget_ils": cap if t.id == capped else None})
            for t in scenario.travelers
        ]
        tight = scenario.model_copy(update={"group_budget_ils": group, "travelers": travelers})
        found = compute_budget(world, tight, busy).violations
        return [(v.code, v.target_agent) for v in found]

    assert targets(logistics) == [("BUDGET_GROUP", "itinerary")]
    assert targets(logistics - 1) == [("BUDGET_GROUP", "budget")]
    assert targets(10**6, own - 220) == [("BUDGET_PERSONAL", "itinerary")]
    assert targets(10**6, own - 221) == [("BUDGET_PERSONAL", "budget")]


def test_activities_on_a_repeated_date_are_all_checked(world, scenarios) -> None:
    scenario = scenarios["s1"]
    quiet = traveler_with_wish(scenario, "שקט").id
    draft = eth_draft(
        scenario,
        days=[
            day("2027-03-08", ("A-ETH-07", "20:30", "23:30", [quiet])),
            day("2027-03-08", ("A-ETH-01", "09:00", "12:00", [quiet])),
        ],
    )

    notes, _ = check_quality(world, scenario, draft)

    assert "QUIET_NIGHTLIFE" in codes(notes)


def test_preflight_names_the_traveler_whose_cap_blocks(world, scenarios) -> None:
    scenario = scenarios["s1"]
    poor = traveler_ids(scenario)[3]
    travelers = [
        t.model_copy(update={"personal_budget_ils": 100}) if t.id == poor else t
        for t in scenario.travelers
    ]
    results = preflight_check(world, scenario.model_copy(update={"travelers": travelers}))
    eilat = next(r for r in results if r.destination == "ETH")

    assert [(b.code, b.offending_ids) for b in eilat.blockers] == [
        ("BUDGET_PERSONAL", [poor, "ETH"])
    ]
    assert eilat.min_cost_ils == 6240


def test_quiet_hotel_needs_the_budget_for_the_quiet_hotel(world, scenarios) -> None:
    """LON: cheapest trip 21305, cheapest trip with the quiet traveler in a quiet hotel 22185."""
    base = scenarios["s1"]
    quiet = traveler_with_wish(base, "שקט").id

    def levels(group):
        scenario = base.model_copy(update={"group_budget_ils": group})
        notes, warnings = check_quality(world, scenario, lon_draft(scenario))

        def mine(items):
            return any(
                n.code == "SOFT_WISH" and n.offending_ids[0] == quiet and n.target_agent == "budget"
                for n in items
            )

        return mine(notes), mine(warnings)

    assert levels(22184) == (False, True)
    assert levels(22185) == (True, False)


def test_shared_meal_swap_is_priced_for_the_whole_table(world, scenarios) -> None:
    scenario = scenarios["s1"]
    veg = vegetarian_traveler(scenario).id
    table = [i for i in traveler_ids(scenario) if i != veg]
    draft = eth_draft(
        scenario,
        days=[day(d, ("A-ETH-06", "18:00", "19:30", table)) for d in ("2027-03-08", "2027-03-09")],
    )
    total = compute_budget(world, scenario, draft).total

    def repeats(spare):
        tight = scenario.model_copy(update={"group_budget_ils": total + spare})
        notes, _ = check_quality(world, tight, draft)
        return [n for n in notes if n.code == "REPEAT_ACTIVITY"]

    assert repeats(159) == []  # the cheapest swap costs 40 for each of 4 diners
    assert len(repeats(160)) == 4


def test_explicit_llm_settings_beat_the_config() -> None:
    config = AppConfig(gemini_api_key=None, gemini_model="m", role_models={})

    client = LLMClient(config=config, temperature=0.9, timeout_sec=5)

    assert (client.temperature, client.timeout_sec) == (0.9, 5)


def test_api_key_never_appears_in_an_error_message() -> None:
    class Rejected(Exception):
        code = 400

    def generate(prompt, **kwargs):
        raise Rejected("bad request for key=SECRET-KEY")

    config = AppConfig(gemini_api_key="SECRET-KEY", gemini_model="m", role_models={})
    client = LLMClient(config=config, generate_fn=generate)

    try:
        client.generate_structured("p", TradeoffItem)
    except Exception as exc:
        assert "SECRET-KEY" not in str(exc)
    else:
        raise AssertionError("the call should have failed")


def _finding(code, ids):
    return ViolationDetail(
        code=code, severity="QUALITY_REVISE", target_agent="itinerary",
        message_he="x", offending_ids=ids,
    )


def test_best_draft_counts_a_group_repeat_once_and_below_unmet_wishes(scenarios) -> None:
    ids = traveler_ids(scenarios["s1"])
    repeat = [_finding("REPEAT_ACTIVITY", [i, "A-ETH-01"]) for i in ids]
    wishes = [_finding("SOFT_WISH", [ids[0], "nature"]), _finding("EMPTY_DAY", [ids[0], "d"])]
    two_repeats = [_finding("REPEAT_ACTIVITY", [ids[0], a]) for a in ("A-ETH-01", "A-ETH-04")]
    drafts = [eth_draft(scenarios["s1"], days=[]), eth_draft(scenarios["s1"])]

    def winner(first, second):
        best = BestDraft()
        best.consider(drafts[0], ComplianceReport(quality_notes=first), cost=1, round=1)
        best.consider(drafts[1], ComplianceReport(quality_notes=second), cost=999, round=2)
        return best.round

    assert winner(wishes, repeat) == 2
    assert winner(two_repeats, repeat) == 2


def test_quiet_hotel_minimum_follows_the_catalog_prices(world, scenarios) -> None:
    """No price is built into the code: a dearer quiet hotel moves the threshold."""
    dearer = copy.deepcopy(world)
    for hotel in dearer.hotels_by_city["LON"]:
        if hotel["quiet"]:
            for room in hotel["room_price_per_night"]:
                hotel["room_price_per_night"][room] += 100
    base = scenarios["s1"]
    quiet = traveler_with_wish(base, "שקט").id

    def is_warning(group):
        scenario = base.model_copy(update={"group_budget_ils": group})
        _, warnings = check_quality(dearer, scenario, lon_draft(scenario))
        return any(w.code == "SOFT_WISH" and w.offending_ids[0] == quiet for w in warnings)

    assert is_warning(22584)
    assert not is_warning(22585)

"""Check levels (SPEC §6): quality notes, deterministic warnings, documents."""

from __future__ import annotations

from collections import Counter

import pytest

from src.models import LogisticsProposal
from src.tools.budget_calc import compute_budget
from src.tools.documents import build_documents
from src.tools.quality_check import check_quality, review_draft
from tests.conftest import draft_from_plan
from tests.helpers import (
    ath_draft,
    codes,
    day,
    eth_draft,
    stage1_overlap_draft,
    traveler_ids,
    traveler_with_wish,
    vegetarian_traveler,
)


def _about(notes, code):
    return {(n.offending_ids[0], n.offending_ids[1]) for n in notes if n.code == code}


def _with_traveler(scenario, traveler_id, **changes):
    travelers = [
        t.model_copy(update=changes) if t.id == traveler_id else t for t in scenario.travelers
    ]
    return scenario.model_copy(update={"travelers": travelers})


def test_std_21_s0_has_no_hard_veto_and_only_expected_notes(
    world, example_scenario, example_plan_payload
) -> None:
    report = review_draft(world, example_scenario, draft_from_plan(example_plan_payload))
    assert report.hard_violations == []
    assert {n.code for n in report.quality_notes} == {"REPEAT_ACTIVITY"}
    assert _about(report.quality_notes, "REPEAT_ACTIVITY") == {
        ("dana", "A-ETH-01"),
        ("noa", "A-ETH-01"),
        ("yael", "A-ETH-08"),
    }
    assert all(n.severity == "QUALITY_REVISE" for n in report.quality_notes)


def test_std_24_repeated_meal_with_no_table_wide_alternative_is_silent(world, scenarios) -> None:
    """A-ETH-06 is the only vegetarian restaurant: a mixed table has no alternative."""
    scenario = scenarios["s1"]
    ids = traveler_ids(scenario)
    others = [i for i in ids if i != vegetarian_traveler(scenario).id]

    def meals(table):
        return eth_draft(
            scenario,
            days=[
                day(d, ("A-ETH-06", "18:00", "19:30", table))
                for d in ("2027-03-08", "2027-03-09")
            ],
        )

    mixed, _ = check_quality(world, scenario, meals(ids))
    assert _about(mixed, "REPEAT_ACTIVITY") == set()
    meat, _ = check_quality(world, scenario, meals(others))
    assert _about(meat, "REPEAT_ACTIVITY") == {(i, "A-ETH-06") for i in others}


def test_std_22_same_day_duplicate(world, scenarios) -> None:
    scenario = scenarios["s1"]
    ids = traveler_ids(scenario)
    draft = eth_draft(
        scenario,
        days=[
            day(
                "2027-03-08",
                ("A-ETH-01", "09:00", "12:00", ids),
                ("A-ETH-01", "13:00", "16:00", ids),
            )
        ],
    )
    notes, _ = check_quality(world, scenario, draft)
    assert _about(notes, "DUPLICATE_SAME_DAY") == {(i, "A-ETH-01") for i in ids}


def test_std_23_empty_middle_days_but_not_travel_days(world, scenarios) -> None:
    scenario = scenarios["s1"]
    notes, _ = check_quality(world, scenario, eth_draft(scenario, days=[]))
    assert {n.offending_ids[1] for n in notes if n.code == "EMPTY_DAY"} == {
        "2027-03-08",
        "2027-03-09",
        "2027-03-10",
    }


def _empty_days(world, scenario, relax=None):
    """((traveler, day) as QUALITY_REVISE, (traveler, day) as WARNING) for an empty schedule."""
    found = check_quality(world, scenario, eth_draft(scenario, days=[]), relax=relax)
    for level, items in zip(("QUALITY_REVISE", "WARNING"), found, strict=True):
        assert all(n.severity == level for n in items)
    return tuple(_about(items, "EMPTY_DAY") for items in found)


def test_std_23_only_group_money_missing_is_a_warning(world, scenarios) -> None:
    """The cheapest activity in Eilat costs 45."""
    scenario = scenarios["s1"]
    cost = compute_budget(world, scenario, eth_draft(scenario, days=[])).total
    middle = {
        (i, d)
        for i in traveler_ids(scenario)
        for d in ("2027-03-08", "2027-03-09", "2027-03-10")
    }

    def spare(amount, relax=None):
        tight = scenario.model_copy(update={"group_budget_ils": cost + amount})
        return _empty_days(world, tight, relax)

    assert spare(45) == (middle, set())
    assert spare(44) == (set(), middle)
    assert spare(44, relax={"budget"}) == (middle, set())


def test_std_23_personal_cap_only_affects_its_owner(world, scenarios) -> None:
    scenario = scenarios["s1"]
    poor = traveler_ids(scenario)[3]
    own = compute_budget(world, scenario, eth_draft(scenario, days=[])).per_traveler[poor]
    notes, warnings = _empty_days(
        world, _with_traveler(scenario, poor, personal_budget_ils=own + 44)
    )
    assert {i for i, _ in warnings} == {poor}
    assert {i for i, _ in notes} == set(traveler_ids(scenario)) - {poor}


def test_std_23_no_suitable_activity_is_silent_even_without_money(world, scenarios) -> None:
    """On Saturday a quiet traveler limited to 1 step has nothing to do in Eilat."""
    quiet = traveler_with_wish(scenarios["s2"], "שקט").id
    scenario = _with_traveler(scenarios["s2"], quiet, max_steps=1)
    cost = compute_budget(world, scenario, eth_draft(scenario, days=[])).total
    for group in (scenario.group_budget_ils, cost):
        notes, warnings = _empty_days(
            world, scenario.model_copy(update={"group_budget_ils": group})
        )
        assert (quiet, "2027-03-13") not in notes | warnings
        assert (quiet, "2027-03-12") in notes | warnings


def test_std_25_quiet_traveler_at_nightlife(world, scenarios) -> None:
    scenario = scenarios["s1"]
    quiet = traveler_with_wish(scenario, "שקט").id
    days = [day("2027-03-08", ("A-ETH-07", "20:30", "23:30", [quiet]))]

    def quiet_notes(tradeoffs):
        notes, _ = check_quality(
            world, scenario, eth_draft(scenario, days=days, tradeoffs=tradeoffs)
        )
        assert all(n.severity == "QUALITY_REVISE" for n in notes)
        return _about(notes, "QUIET_NIGHTLIFE")

    text = {"issue": "ערב ב-A-ETH-07", "decision": "משתתפים", "reason": "ביקשו להצטרף"}
    assert quiet_notes([]) == {(quiet, "A-ETH-07")}
    assert quiet_notes([{**text, "traveler_id": quiet}]) == {(quiet, "A-ETH-07")}
    assert quiet_notes([text]) == {(quiet, "A-ETH-07")}
    other_id = {**text, "issue": "ערב ב-A-ETH-10", "traveler_id": quiet}
    assert quiet_notes([other_id]) == {(quiet, "A-ETH-07")}


def test_forgotten_but_possible_wish_is_a_revision(world, scenarios) -> None:
    scenario = scenarios["s1"]
    night = traveler_with_wish(scenario, "חיי לילה").id
    notes, warnings = check_quality(world, scenario, eth_draft(scenario))
    assert any(n.code == "SOFT_WISH" and n.offending_ids[0] == night for n in notes)
    assert all(n.offending_ids[0] != night for n in warnings)


def test_wish_is_a_warning_only_when_proven_impossible(world, scenarios) -> None:
    scenario = scenarios["s1"]
    quiet = traveler_with_wish(scenario, "שקט").id
    night = traveler_with_wish(scenario, "חיי לילה").id

    def level(sc, draft, traveler_id, relax=None):
        notes, warnings = check_quality(world, sc, draft, relax=relax)
        mine = lambda items: [
            n for n in items if n.code == "SOFT_WISH" and n.offending_ids[0] == traveler_id
        ]
        return len(mine(notes)), len(mine(warnings))

    # No quiet hotel exists in Athens: only the hotel wish is impossible there.
    _, athens_warnings = check_quality(world, scenario, ath_draft(scenario), relax={"passport"})
    assert any(w.offending_ids[0] == quiet for w in athens_warnings)
    # No nature activity has 1 step or fewer.
    stiff = _with_traveler(scenario, quiet, max_steps=1)
    assert level(stiff, eth_draft(stiff), quiet) == (0, 1)
    # Personal cap below the cheapest trip plus the cheapest night out.
    broke = _with_traveler(scenario, night, personal_budget_ils=100)
    assert level(broke, eth_draft(broke), night) == (0, 1)


def test_std_44_quality_runs_next_to_a_hard_violation(world, scenarios) -> None:
    report = review_draft(world, scenarios["s3"], stage1_overlap_draft())
    assert [v.code for v in report.hard_violations] == ["OVERLAP"] * 5
    assert Counter(n.code for n in report.quality_notes) == {
        "REPEAT_ACTIVITY": 8,
        "QUIET_NIGHTLIFE": 4,
    }
    assert report == review_draft(world, scenarios["s3"], stage1_overlap_draft())


@pytest.mark.parametrize(
    "change", [{"activity_id": "A-ETH-77"}, {"activity_id": "A-LON-01"}, {"start": "soon"}]
)
def test_std_44_no_quality_notes_on_a_broken_draft(world, scenarios, change) -> None:
    report = review_draft(world, scenarios["s3"], stage1_overlap_draft(**change))
    assert report.hard_violations
    assert (report.quality_notes, report.soft_warnings) == ([], [])


def test_std_44_no_quality_notes_over_budget(world, scenarios) -> None:
    tight = scenarios["s3"].model_copy(update={"group_budget_ils": 20000})
    report = review_draft(world, tight, stage1_overlap_draft())
    assert "BUDGET_GROUP" in codes(report.hard_violations)
    assert (report.quality_notes, report.soft_warnings) == ([], [])


def test_std_44_forbidden_destination_with_an_unknown_id_does_not_crash(world, scenarios) -> None:
    """Compliance stops at the destination, so the unknown id is never reported."""
    scenario = scenarios["s3"].model_copy(update={"destinations_allowed": ["LON"]})
    report = review_draft(world, scenario, stage1_overlap_draft(activity_id="A-ETH-77"))
    assert codes(report.hard_violations) == {"DESTINATION"}


def test_std_45_findings_carry_their_dates(world, scenarios) -> None:
    report = review_draft(world, scenarios["s3"], stage1_overlap_draft())
    assert all(v.dates == ["2027-03-22"] for v in report.hard_violations)
    repeats = {
        n.offending_ids[1]: n.dates for n in report.quality_notes if n.code == "REPEAT_ACTIVITY"
    }
    assert repeats == {
        "A-ETH-01": ["2027-03-21", "2027-03-23", "2027-03-25"],
        "A-ETH-08": ["2027-03-22", "2027-03-23", "2027-03-24"],
    }
    quiet = [n.dates for n in report.quality_notes if n.code == "QUIET_NIGHTLIFE"]
    assert quiet == [["2027-03-21"], ["2027-03-22"], ["2027-03-23"], ["2027-03-24"]]


def _identical(findings):
    return [f for n, f in enumerate(findings) if f in findings[:n]]


def test_std_44_no_two_findings_are_identical(world, scenarios) -> None:
    report = review_draft(world, scenarios["s3"], stage1_overlap_draft())
    assert _identical([*report.hard_violations, *report.quality_notes]) == []


def test_std_44_one_note_per_repeated_activity_and_per_duplicate_date(world, scenarios) -> None:
    """Three times on one day and twice on another: one duplicate per date, one repeat."""
    scenario = scenarios["s1"]
    one = traveler_ids(scenario)[0]
    first, second, spa = "2027-03-08", "2027-03-09", "A-ETH-08"
    slots = [("10:00", "12:00"), ("12:00", "14:00"), ("14:00", "16:00")]
    days = [
        day(first, *[(spa, start, end, [one]) for start, end in slots]),
        day(second, *[(spa, start, end, [one]) for start, end in slots[:2]]),
    ]
    report = review_draft(world, scenario, eth_draft(scenario, days=days))
    assert report.hard_violations == []
    found = [
        (n.code, n.offending_ids, n.dates)
        for n in report.quality_notes
        if n.code in ("DUPLICATE_SAME_DAY", "REPEAT_ACTIVITY")
    ]
    assert sorted(found) == [
        ("DUPLICATE_SAME_DAY", [one, spa], [first]),
        ("DUPLICATE_SAME_DAY", [one, spa], [second]),
        ("REPEAT_ACTIVITY", [one, spa], [first, second]),
    ]


def test_std_45_single_day_findings(world, scenarios) -> None:
    scenario = scenarios["s1"]
    ids = traveler_ids(scenario)
    twice = day(
        "2027-03-08", ("A-ETH-01", "09:00", "12:00", ids), ("A-ETH-01", "13:00", "16:00", ids)
    )
    notes, _ = check_quality(world, scenario, eth_draft(scenario, days=[twice]))
    dates = {(n.code, tuple(n.dates)) for n in notes}
    assert ("DUPLICATE_SAME_DAY", ("2027-03-08",)) in dates
    assert ("EMPTY_DAY", ("2027-03-09",)) in dates
    steps = eth_draft(scenario, days=[day("2027-03-09", ("A-ETH-03", "05:00", "05:10", ids))])
    hard = review_draft(world, scenario, steps).hard_violations
    assert {v.code for v in hard} == {"STEPS", "ACTIVITY_HOURS", "ACTIVITY_DURATION"}
    assert all(v.dates == ["2027-03-09"] for v in hard)
    beds = review_draft(world, scenario, eth_draft(scenario, lodging=[])).hard_violations
    assert {d for v in beds for d in v.dates} == {f"2027-03-{n:02d}" for n in range(7, 11)}


def test_review_includes_budget_vetoes(world, scenarios) -> None:
    scenario = scenarios["s1"].model_copy(update={"group_budget_ils": 1000})
    report = review_draft(world, scenario, eth_draft(scenario))
    assert "BUDGET_GROUP" in codes(report.hard_violations)


def test_unknown_traveler_id_does_not_crash_costing(world, scenarios) -> None:
    scenario = scenarios["s1"]
    clean = eth_draft(scenario)
    dirty = eth_draft(scenario, traveler_ids=[*traveler_ids(scenario), "ghost"])
    assert compute_budget(world, scenario, dirty).total == compute_budget(
        world, scenario, clean
    ).total
    assert "GROUNDING" in codes(review_draft(world, scenario, dirty).hard_violations)


def test_std_32_documents_are_built_by_code(world) -> None:
    ids = ["a", "b"]
    [eta] = build_documents(world, "LON", ids)
    assert (eta.doc_id, eta.traveler_ids) == ("DOC-UK-ETA", ids)
    assert build_documents(world, "ETH", ids) == []
    assert not {"documents", "lodging_tradeoffs"} & set(LogisticsProposal.model_fields)


def test_bad_lodging_dates_are_vetoed_not_crashing(world, scenarios) -> None:
    scenario = scenarios["s1"]
    stay = {"hotel_id": "H-ETH-1", "check_in": "soon", "check_out": "later", "rooms": []}
    report = review_draft(world, scenario, eth_draft(scenario, lodging=[stay]))
    assert "LODGING" in codes(report.hard_violations)

"""What each agent sees (design §4.1) and how findings reach it (STD-46..49)."""

from __future__ import annotations

import json

import pytest

from src.models import LogisticsProposal, ViolationDetail
from src.tools.agent_inputs import build_budget_input, build_itinerary_input, group_findings
from src.tools.compliance_check import validate_compliance
from src.tools.eligibility import breaks_diet, opening_hours, too_many_steps
from src.tools.quality_check import review_draft
from tests.helpers import (
    ath_draft,
    codes,
    day,
    eth_draft,
    lon_draft,
    stage1_overlap_draft,
    traveler_ids,
    traveler_with_max_steps,
    traveler_with_wish,
    vegetarian_traveler,
)

DRAFTS = {"ETH": eth_draft, "ATH": ath_draft, "LON": lon_draft}
SCENARIOS = ("s1", "s2", "s3", "s4")


def _logistics(draft) -> LogisticsProposal:
    keep = {k: getattr(draft, k) for k in ("destination", "traveler_ids", "transport", "lodging")}
    return LogisticsProposal(**keep, summary_he="x")


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def test_std_46_findings_are_grouped_without_losing_any(world, scenarios) -> None:
    scenario = scenarios["s3"]
    report = review_draft(world, scenario, stage1_overlap_draft())
    findings = [*report.quality_notes, *report.hard_violations]
    assert len(findings) == 17

    lines = group_findings(findings, scenario)

    assert [line.severity for line in lines] == ["HARD_VETO"] + ["QUALITY_REVISE"] * 6
    assert lines[0].code == "OVERLAP"
    assert lines[0].traveler_ids == traveler_ids(scenario)
    assert lines[0].ids == ["A-ETH-02", "A-ETH-06"]
    assert lines[0].dates == ["2027-03-22"]
    assert all(t.name in lines[0].message_he for t in scenario.travelers)
    for finding in findings:
        traveler, *ids = finding.offending_ids
        assert any(
            (line.code, line.dates, line.ids) == (finding.code, finding.dates, sorted(ids))
            and traveler in line.traveler_ids
            for line in lines
        )


def test_std_46_different_messages_in_one_group_are_all_kept(scenarios) -> None:
    scenario = scenarios["s1"]
    first, second = traveler_ids(scenario)[:2]

    def finding(traveler, message):
        return ViolationDetail(
            code="GROUNDING", severity="HARD_VETO", target_agent="budget",
            message_he=message, offending_ids=[traveler],
        )

    [line] = group_findings(
        [finding(first, f"{first} במסמך"), finding(second, f"{second} בלינה")], scenario
    )

    assert line.traveler_ids == [first, second]
    assert line.message_he == f"{first}, {second} במסמך; {first}, {second} בלינה"


def test_missing_tickets_stay_two_lines(world, scenarios) -> None:
    scenario = scenarios["s1"]
    report = review_draft(world, scenario, eth_draft(scenario, transport=[]))
    lines = [x for x in group_findings(report.hard_violations, scenario) if x.code == "TRANSPORT"]
    assert [x.dates for x in lines] == [[scenario.trip.start_date], [scenario.trip.end_date]]


def test_std_46_warnings_are_not_sent_for_revision(world, scenarios) -> None:
    scenario = scenarios["s4"]
    report = review_draft(world, scenario, ath_draft(scenario), {"passport"})
    assert report.soft_warnings
    assert all(
        line.severity != "WARNING" for line in group_findings(report.soft_warnings, scenario)
    )


@pytest.mark.parametrize("sid", SCENARIOS)
@pytest.mark.parametrize("city", DRAFTS)
def test_std_47_table_agrees_with_compliance(world, scenarios, sid, city) -> None:
    """Every cell, in both directions: listed means accepted, not listed means rejected."""
    scenario = scenarios[sid]
    build = DRAFTS[city]
    relax = {"abroad_only", "budget", "passport"}  # not about activities
    table = build_itinerary_input(world, scenario, _logistics(build(scenario, days=[])), relax)
    eligible = {a.activity_id: a.eligible_traveler_ids for a in table.activities}
    assert set(eligible) == {a["id"] for a in world.activities_by_city[city]}
    about_activity = {"ACTIVITY_CLOSED", "ACTIVITY_HOURS", "STEPS", "DIETARY"}

    def rejected(date, activity_id, start, end, traveler):
        draft = build(scenario, days=[day(date, (activity_id, start, end, [traveler]))])
        return codes(validate_compliance(world, scenario, draft).hard_violations) & about_activity

    for table_day in table.days:
        slots = {slot.activity_id: slot for slot in table_day.open_activities}
        for activity_id, allowed in eligible.items():
            duration = world.activities_by_id[activity_id]["duration_min"]
            slot = slots.get(activity_id)
            start, end = (slot.open, slot.close) if slot else ("12:00", "15:00")
            for traveler in traveler_ids(scenario):
                verdict = rejected(table_day.date, activity_id, start, end, traveler)
                assert (not verdict) == (slot is not None and traveler in allowed)
            if slot:
                assert _minutes(end) - _minutes(start) >= duration
                early, late = _clock(_minutes(start) - 1), _clock(_minutes(end) + 1)
                who = allowed[0]
                assert "ACTIVITY_HOURS" in rejected(table_day.date, activity_id, early, end, who)
                assert "ACTIVITY_HOURS" in rejected(table_day.date, activity_id, start, late, who)


def test_std_47_saturday_is_a_bottleneck_for_the_quiet_traveler(world, scenarios) -> None:
    scenario = scenarios["s2"]
    table = build_itinerary_input(world, scenario, _logistics(eth_draft(scenario)))
    quiet = traveler_with_wish(scenario, "שקט").id
    assert [(b.date, b.traveler_id, b.activity_ids) for b in table.bottlenecks] == [
        ("2027-03-13", quiet, ["A-ETH-01"])
    ]


def test_itinerary_input_carries_windows_and_remaining_money(world, scenarios) -> None:
    scenario = scenarios["s2"]
    table = build_itinerary_input(world, scenario, _logistics(eth_draft(scenario)))
    capped = next(t for t in scenario.travelers if t.personal_budget_ils is not None)
    mine = next(t for t in table.travelers if t.id == capped.id)
    # Bus 120 + flight 280 + half a double room for 4 nights 1800.
    assert mine.remaining_ils == capped.personal_budget_ils - 2200
    assert (mine.first_start, mine.last_end) == ("13:30", "16:00")
    assert table.remaining_group_ils == scenario.group_budget_ils - 5 * 400 - 4 * 2400


def test_std_48_lowest_cost_of_different_middle_day_activities(world, scenarios) -> None:
    scenario = scenarios["s2"]
    [eilat] = build_budget_input(world, scenario).destinations
    capped = [t.id for t in scenario.travelers if t.personal_budget_ils is not None]
    assert eilat.destination == "ETH"
    assert eilat.middle_days_min_ils == {capped[0]: 230}


def test_middle_day_minimum_is_none_when_a_day_has_nothing(world, scenarios) -> None:
    base = scenarios["s2"]
    quiet = traveler_with_wish(base, "שקט").id
    stuck = base.model_copy(
        update={
            "travelers": [
                t.model_copy(update={"max_steps": 1, "personal_budget_ils": 9000})
                if t.id == quiet
                else t
                for t in base.travelers
            ]
        }
    )
    [eilat] = build_budget_input(world, stuck).destinations
    assert eilat.middle_days_min_ils[quiet] is None


def test_budget_input_offers_only_feasible_destinations_and_running_lines(
    world, scenarios
) -> None:
    scenario = scenarios["s3"]
    seen = build_budget_input(world, scenario)
    assert [d.destination for d in seen.destinations] == ["ETH", "LON"]
    eilat, london = seen.destinations
    assert (eilat.min_cost_ils, eilat.min_cost_quiet_ils) == (6240, 7320)
    assert (eilat.fixed_cost_pp_ils, london.fixed_cost_pp_ils) == (0, 75 + 70 * 5)
    bus = next(t for t in eilat.transport if t.transport_id == "T-ETH-B1")
    assert (bus.date, bus.price_pp_ils, bus.first_start, bus.last_end) == (
        scenario.trip.start_date, 120, "13:30", None,
    )
    back = next(t for t in london.transport if t.transport_id == "T-LON-R2")
    assert (back.first_start, back.last_end) == (None, "13:15")
    hostel = next(h for h in eilat.hotels if h.hotel_id == "H-ETH-3")
    assert hostel.stay_price_ils == {"single": 1000, "double": 1520}
    assert traveler_with_max_steps(scenario).id not in hostel.eligible_traveler_ids
    assert build_budget_input(world, scenarios["s4"]).destinations == []


def test_budget_input_skips_lines_that_do_not_run_that_day(world, scenarios) -> None:
    trip = scenarios["s1"].trip.model_copy(
        update={"start_date": "2027-03-05", "end_date": "2027-03-09"}
    )
    friday = scenarios["s1"].model_copy(update={"trip": trip})
    eilat = build_budget_input(world, friday).destinations[0]
    assert "T-ETH-F2" not in {t.transport_id for t in eilat.transport}


def test_inputs_follow_the_relaxation_and_the_travelers_who_go(world, scenarios) -> None:
    scenario = scenarios["s4"]
    going = traveler_ids(scenario)[:4]
    seen = build_budget_input(world, scenario, {"budget", "everyone_travels"}, going)
    assert (seen.relaxes, [t.id for t in seen.travelers]) == (["budget", "everyone_travels"], going)
    for hotel in seen.destinations[0].hotels:
        assert set(hotel.eligible_traveler_ids) <= set(going)


def _strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


@pytest.mark.parametrize("sid", SCENARIOS)
def test_std_49_agents_do_not_see_what_is_hidden_from_them(world, scenarios, sid) -> None:
    scenario = scenarios[sid]
    relax = {"abroad_only", "budget", "passport"}
    budget = build_budget_input(world, scenario, relax).model_dump(mode="json")
    itinerary = build_itinerary_input(
        world, scenario, _logistics(eth_draft(scenario)), relax
    ).model_dump(mode="json")

    for seen in (budget, itinerary):
        text = json.dumps(seen, ensure_ascii=False)
        assert "passport_expires" not in text and "story" not in text
        assert scenario.story not in text
        for traveler in scenario.travelers:
            assert traveler.passport_expires not in text
            assert traveler.notes not in set(_strings(seen))
    strings = set(_strings(budget))
    assert not strings & set(world.activities_by_id)
    assert not strings & {"vegetarian", "dietary", "wishes"}
    strings = set(_strings(itinerary))
    others = {a for a, row in world.activities_by_id.items() if row["city"] != "ETH"}
    assert not strings & (set(world.hotels_by_id) | set(world.transport_by_id) | others)
    assert not strings & {"quiet", "ATH", "LON"}


def test_shared_rules_at_their_limits(world, scenarios) -> None:
    """The table and the validator share these, so STD-47 alone cannot catch a mistake here."""
    limited = traveler_with_max_steps(scenarios["s1"])
    free = limited.model_copy(update={"max_steps": None})
    assert not too_many_steps({"steps": limited.max_steps}, limited)
    assert too_many_steps({"steps": limited.max_steps + 1}, limited)
    assert not too_many_steps({"steps": 999}, free)

    vegetarian = vegetarian_traveler(scenarios["s1"])
    meat, veg, museum = (world.activities_by_id[a] for a in ("A-ETH-05", "A-ETH-06", "A-ETH-03"))
    assert [breaks_diet(a, vegetarian) for a in (meat, veg, museum)] == [True, False, False]
    assert not breaks_diet(meat, limited)

    assert opening_hours(veg, "fri") == ("12:00", "15:00")
    assert opening_hours(veg, "thu") == ("12:00", "22:00")


@pytest.mark.parametrize(
    ("sid", "change", "code"),
    [
        ("s1", {"transport": []}, "TRANSPORT"),
        ("s2", {"destination": "LON"}, "GROUNDING"),
        ("s4", {}, "ABROAD_ONLY"),
        ("s1", {"group_budget_ils": 11599}, "BUDGET_GROUP"),
    ],
)
def test_std_56_itinerary_input_refuses_bad_logistics(world, scenarios, sid, change, code) -> None:
    scenario, change = scenarios[sid], dict(change)
    if "group_budget_ils" in change:
        scenario = scenario.model_copy(update=change)
        change = {}
    logistics = _logistics(eth_draft(scenario)).model_copy(update=change)
    with pytest.raises(ValueError, match=code):
        build_itinerary_input(world, scenario, logistics)


def test_std_56_a_destination_that_is_not_allowed_is_named(world, scenarios) -> None:
    """It used to be a KeyError."""
    scenario = scenarios["s1"].model_copy(update={"destinations_allowed": ["LON"]})
    with pytest.raises(ValueError, match="DESTINATION"):
        build_itinerary_input(world, scenario, _logistics(eth_draft(scenario)))

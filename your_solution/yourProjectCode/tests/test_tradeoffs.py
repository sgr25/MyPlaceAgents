"""STD-61: code owns the tradeoffs about steps, diet and split lodging (SPEC §6)."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from src.models import TradeoffItem
from src.orchestrator import tradeoffs
from src.orchestrator.tradeoffs import destination_tradeoff, limit_tradeoffs, model_tradeoffs
from src.tools.preflight import preflight_check
from tests.helpers import (
    clean_lon_draft,
    day,
    eth_draft,
    lon_draft,
    traveler_ids,
    traveler_with_max_steps,
    traveler_with_wish,
    vegetarian_traveler,
)

DATE = "2027-03-08"
WRONG = "מגבלת כשירות רפואית/צעדים"


def entry(traveler_id, issue="משהו", decision="משהו", reason="כי כך") -> TradeoffItem:
    return TradeoffItem(traveler_id=traveler_id, issue=issue, decision=decision, reason=reason)


def without(scenario, *gone) -> list[str]:
    return [i for i in traveler_ids(scenario) if i not in gone]


def with_traveler(scenario, traveler, **changes):
    """The scenario with other limits for one traveler."""
    return scenario.model_copy(
        update={
            "travelers": [
                t.model_copy(update=changes) if t.id == traveler.id else t
                for t in scenario.travelers
            ]
        }
    )


def tower(scenario, *extra, **fields):
    """40 steps; the limited traveler stays out."""
    limited = traveler_with_max_steps(scenario).id
    item = ("A-ETH-03", "10:00", "12:00", without(scenario, limited))
    return eth_draft(scenario, days=[day(DATE, item, *extra)], **fields)


# --- which entries of the model stay ---


def test_entries_of_a_traveler_who_is_not_excluded_are_untouched(world, scenarios) -> None:
    scenario = scenarios["s1"]
    limited = traveler_with_max_steps(scenario).id
    others = [entry(i, issue="A-ETH-03", reason=WRONG) for i in without(scenario, limited)]
    general = entry(None, issue="A-ETH-03", reason=WRONG)
    draft = tower(scenario, tradeoffs=[*others, general])
    assert model_tradeoffs(world, scenario, draft) == [*others, general]


def test_a_limit_with_no_scheduled_exclusion_changes_nothing(world, scenarios) -> None:
    scenario = scenarios["s1"]
    mine = entry(traveler_with_max_steps(scenario).id, reason=WRONG)
    draft = eth_draft(scenario, tradeoffs=[mine])
    assert model_tradeoffs(world, scenario, draft) == [mine]
    assert limit_tradeoffs(world, scenario, draft) == []


def test_missing_an_activity_they_could_join_is_not_an_exclusion(world, scenarios) -> None:
    scenario = scenarios["s1"]
    limited = traveler_with_max_steps(scenario).id
    mine = entry(limited, reason=WRONG)
    spa = ("A-ETH-08", "10:00", "12:00", without(scenario, limited))
    draft = eth_draft(scenario, days=[day(DATE, spa)], tradeoffs=[mine])
    assert model_tradeoffs(world, scenario, draft) == [mine]
    assert limit_tradeoffs(world, scenario, draft) == []


@pytest.mark.parametrize("text", ["A-ETH-03", "המצפה התת-ימי", "משהו"])
def test_wrong_reason_of_an_excluded_traveler_is_dropped(world, scenarios, text) -> None:
    scenario = scenarios["s1"]
    mine = entry(traveler_with_max_steps(scenario).id, issue=text, reason=WRONG)
    assert model_tradeoffs(world, scenario, tower(scenario, tradeoffs=[mine])) == []


def test_traveler_with_a_limit_and_a_wish_keeps_the_soft_entry(world, scenarios) -> None:
    scenario = scenarios["s1"]
    veg = vegetarian_traveler(scenario)
    assert veg.wishes == ["חיי לילה"]
    fish = world.activities_by_id["A-ETH-05"]["name"]
    draft_days = [
        day(
            DATE,
            ("A-ETH-05", "12:00", "13:30", without(scenario, veg.id)),
            ("A-ETH-08", "15:00", "17:00", without(scenario, veg.id)),
        )
    ]
    by_wish = entry(veg.id, issue="רצה חיי לילה, ולכן נח בבוקר")
    by_name = entry(veg.id, decision=f"ויתר על {world.activities_by_id['A-ETH-08']['name']}")
    by_id = entry(veg.id, decision="ויתר על A-ETH-08")
    leaked = entry(veg.id, issue="לא ברשימת המורשים")
    barred = entry(veg.id, issue=f"חיי לילה במקום {fish}")
    unscheduled = entry(veg.id, issue="ויתר על A-ETH-04")
    draft = eth_draft(
        scenario,
        days=draft_days,
        tradeoffs=[by_wish, by_name, by_id, leaked, barred, unscheduled],
    )
    assert model_tradeoffs(world, scenario, draft) == [by_wish, by_name, by_id]


def test_the_filter_has_no_keyword_list() -> None:
    """Hebrew belongs only in the text that is written, never in what is compared."""
    tree = ast.parse(Path(tradeoffs.__file__).read_text(encoding="utf-8"))
    imported = {
        name.name for n in ast.walk(tree) if isinstance(n, ast.Import) for name in n.names
    }
    assert "re" not in imported
    compared = [
        leaf.value
        for node in ast.walk(tree)
        if isinstance(node, (ast.Compare, ast.List, ast.Tuple, ast.Set))
        for leaf in ast.iter_child_nodes(node)
        if isinstance(leaf, ast.Constant) and isinstance(leaf.value, str)
    ]
    assert not [text for text in compared if any("א" <= c <= "ת" for c in text)]


# --- the entries that code writes ---


def test_steps_entry_lists_every_activity_with_its_count(world, scenarios) -> None:
    scenario = scenarios["s4"]
    limited = traveler_with_max_steps(scenario)
    group = without(scenario, limited.id)
    draft = lon_draft(
        scenario,
        days=[
            day("2027-03-07", ("A-LON-08", "21:00", "23:30", group)),
            day("2027-03-09", ("A-LON-03", "14:00", "17:00", group)),
        ],
    )
    [item] = limit_tradeoffs(world, scenario, draft)
    assert item.traveler_id == limited.id
    for fact in ("A-LON-08", "14 מדרגות", "7.3", "A-LON-03", "60 מדרגות", "9.3", "מגדל לונדון"):
        assert fact in item.decision
    assert limited.name in item.issue and "10" in item.issue and "10" in item.reason
    assert "באותו זמן" not in item.decision


def test_diet_entry_names_the_overlapping_meal(world, scenarios) -> None:
    scenario = scenarios["s3"]
    veg = vegetarian_traveler(scenario).id
    fish = ("A-ETH-05", "12:30", "14:00", without(scenario, veg))
    lunch = ("A-ETH-06", "12:30", "14:00", [veg])
    later = ("A-ETH-06", "14:00", "15:30", [veg])  # touching is not overlapping
    [both] = limit_tradeoffs(world, scenario, eth_draft(scenario, days=[day(DATE, fish, lunch)]))
    [alone] = limit_tradeoffs(world, scenario, eth_draft(scenario, days=[day(DATE, fish, later)]))
    assert both.traveler_id == alone.traveler_id == veg
    assert "A-ETH-05" in both.decision and "ובאותו זמן" in both.decision
    assert "A-ETH-06" in both.decision and "A-ETH-06" not in alone.decision


def test_one_entry_per_limit(world, scenarios) -> None:
    veg = vegetarian_traveler(scenarios["s1"])
    scenario = with_traveler(scenarios["s1"], veg, max_steps=10)
    group = without(scenario, veg.id, traveler_with_max_steps(scenarios["s1"]).id)
    items = [("A-ETH-03", "09:30", "11:30", group), ("A-ETH-05", "12:00", "13:30", group)]
    draft = eth_draft(scenario, days=[day(DATE, *items)])
    mine = [t for t in limit_tradeoffs(world, scenario, draft) if t.traveler_id == veg.id]
    assert len(mine) == 2
    assert ["A-ETH-03" in t.decision for t in mine] == [True, False]


def test_an_activity_with_no_participants_excludes_nobody(world, scenarios) -> None:
    draft = eth_draft(scenarios["s1"], days=[day(DATE, ("A-ETH-03", "10:00", "12:00", []))])
    assert limit_tradeoffs(world, scenarios["s1"], draft) == []


# --- split lodging ---


def split_entry(world, scenario, draft) -> TradeoffItem:
    [item] = [t for t in limit_tradeoffs(world, scenario, draft) if t.traveler_id is None]
    return item


def with_hotel(world, hotel_id, **changes):
    hotels = {**world.hotels_by_id, hotel_id: {**world.hotels_by_id[hotel_id], **changes}}
    return dataclasses.replace(world, hotels_by_id=hotels)


def test_one_hotel_gives_no_split_entry(world, scenarios) -> None:
    assert limit_tradeoffs(world, scenarios["s4"], lon_draft(scenarios["s4"])) == []


def test_the_whole_group_changing_hotels_is_not_a_split(world, scenarios) -> None:
    scenario = scenarios["s1"]
    [stay] = eth_draft(scenario).lodging
    first = stay.model_copy(update={"check_out": "2027-03-09"})
    second = stay.model_copy(update={"check_in": "2027-03-09", "hotel_id": "H-ETH-2"})
    draft = eth_draft(scenario).model_copy(update={"lodging": [first, second]})
    assert limit_tradeoffs(world, scenario, draft) == []


def test_split_for_quiet_and_steps(world, scenarios) -> None:
    scenario = scenarios["s4"]
    quiet, limited = traveler_with_wish(scenario, "שקט"), traveler_with_max_steps(scenario)
    item = split_entry(world, scenario, clean_lon_draft(scenario))
    where = dict(part.split(": ") for part in item.decision.split("; "))
    [small] = [names for hotel, names in where.items() if "H-LON-2" in hotel]
    [large] = [names for hotel, names in where.items() if "H-LON-1" in hotel]
    assert small == quiet.name and limited.name in large and quiet.name not in large
    assert "שקט" in item.reason and "18 מדרגות" in item.reason and limited.name in item.reason
    assert "traveler_id" not in item.model_dump(exclude_none=True)


def test_steps_of_a_hotel_with_an_elevator_are_not_a_reason(world, scenarios) -> None:
    lift = with_hotel(world, "H-LON-2", elevator=True)
    item = split_entry(lift, scenarios["s4"], clean_lon_draft(scenarios["s4"]))
    assert "שקט" in item.reason and "מדרגות" not in item.reason


def test_two_quiet_hotels_are_not_split_for_quiet(world, scenarios) -> None:
    both = with_hotel(world, "H-LON-1", quiet=True)
    item = split_entry(both, scenarios["s4"], clean_lon_draft(scenarios["s4"]))
    assert "שקט" not in item.reason and "מדרגות" in item.reason


def test_split_for_price_only_states_the_prices(world, scenarios) -> None:
    scenario = scenarios["s1"]
    [stay] = eth_draft(scenario).lodging
    first = stay.model_copy(update={"hotel_id": "H-ETH-2", "rooms": stay.rooms[:2]})
    second = stay.model_copy(update={"hotel_id": "H-ATH-2", "rooms": stay.rooms[2:]})
    draft = eth_draft(scenario).model_copy(update={"lodging": [first, second]})
    reason = split_entry(world, scenario, draft).reason
    assert "1,400" in reason and "420" in reason  # two doubles, one single
    assert "H-ETH-2" in reason and "H-ATH-2" in reason
    assert "שקט" not in reason and "מדרגות" not in reason


def test_split_on_some_nights_names_them(world, scenarios) -> None:
    scenario = scenarios["s1"]
    [stay] = eth_draft(scenario).lodging
    together = stay.model_copy(update={"check_out": "2027-03-09"})
    first = stay.model_copy(update={"check_in": "2027-03-09", "rooms": stay.rooms[:2]})
    second = stay.model_copy(
        update={"check_in": "2027-03-09", "rooms": stay.rooms[2:], "hotel_id": "H-ETH-2"}
    )
    draft = eth_draft(scenario).model_copy(update={"lodging": [together, first, second]})
    decision = split_entry(world, scenario, draft).decision
    assert "9.3" in decision and "10.3" in decision and "8.3" not in decision


# --- the choice of destination ---


def test_destination_entry_states_the_options_and_the_costs(world, scenarios) -> None:
    scenario = scenarios["s1"]
    found = preflight_check(world, scenario)
    [entry] = destination_tradeoff(world, scenario, found, eth_draft(scenario), 18605)
    assert entry.traveler_id is None
    assert "אילת" in entry.issue and "לונדון" in entry.issue
    assert "אתונה" not in entry.issue + entry.decision  # blocked, so it was not a choice
    assert "נבחר" in entry.decision and entry.decision.index("אילת") < entry.decision.index("לונדון")
    for cost in ("6,240", "21,305", "18,605"):
        assert entry.reason.count(cost) == 1, cost
    assert "פחות מהמינימום של לונדון" in entry.reason


@pytest.mark.parametrize("total", [21305, 25000])
def test_no_claim_of_cheaper_when_it_is_not_true(world, scenarios, total) -> None:
    scenario = scenarios["s1"]
    found = preflight_check(world, scenario)
    [entry] = destination_tradeoff(world, scenario, found, eth_draft(scenario), total)
    assert "פחות" not in entry.reason and f"{total:,}" in entry.reason


def test_the_dearer_destination_is_not_called_cheaper(world, scenarios) -> None:
    scenario = scenarios["s1"]
    found = preflight_check(world, scenario)
    [entry] = destination_tradeoff(
        world, scenario, found, clean_lon_draft(scenario), 26120
    )
    assert entry.decision.index("לונדון") < entry.decision.index("אילת")
    assert "פחות" not in entry.reason


def test_only_the_dearer_of_two_others_is_named(world, scenarios) -> None:
    scenario = scenarios["s1"]
    found = preflight_check(world, scenario, {"passport"})
    assert [f.feasible for f in found] == [True] * 3
    [entry] = destination_tradeoff(world, scenario, found, eth_draft(scenario), 15000)
    assert "11,205" in entry.reason and "נפסלו" not in entry.reason  # nothing was blocked
    claim = entry.reason.split("פחות מהמינימום של")[1]
    assert "לונדון" in claim and "אתונה" not in claim


def test_blocked_destination_is_named_with_its_reason(world, scenarios) -> None:
    scenario = scenarios["s3"]
    found = preflight_check(world, scenario)
    [entry] = destination_tradeoff(world, scenario, found, eth_draft(scenario), 18405)
    blocked = entry.reason.split("יעדים שנפסלו: ")[1]
    for fact in ("אתונה", "הדרכון של יעל", "20.5.2027", "25.6.2027"):
        assert fact in blocked, fact
    assert "לונדון" not in blocked


def test_one_possible_destination_claims_no_choice(world, scenarios) -> None:
    scenario = scenarios["s2"]
    found = preflight_check(world, scenario)
    assert [f.destination for f in found if f.feasible] == ["ETH"]
    [entry] = destination_tradeoff(world, scenario, found, eth_draft(scenario), 17035)
    assert entry.traveler_id is None
    assert "יותר מיעד" not in entry.issue and "אילת" in entry.issue
    assert "ולא" not in entry.decision
    athens, london = entry.reason.split("; ")
    assert "אתונה" in athens and "הדרכון של יעל" in athens and "15.6.2027" in athens
    # The numbers are of the group, so they belong to its reason and not to the personal cap.
    group, personal = london.split("), ")
    assert "לונדון" in group and "מתקציב הקבוצה (" in group
    for number in ("21,305", "17,500", "3,805"):
        assert number in group, number
    assert "רן" in personal and not any(c.isdigit() for c in personal)


def test_no_entry_when_nothing_was_chosen_or_blocked(world, scenarios) -> None:
    scenario = scenarios["s2"].model_copy(update={"destinations_allowed": ["ETH"]})
    found = preflight_check(world, scenario)
    assert [f.feasible for f in found] == [True]
    assert destination_tradeoff(world, scenario, found, eth_draft(scenario), 17035) == []

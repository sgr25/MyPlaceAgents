from __future__ import annotations

from tests.helpers import lon_draft
from src.models import PlanDraft
from src.tools.budget_calc import compute_budget
from src.world import WorldRepository
from tests.conftest import draft_from_plan


def test_std_01_example_plan_matches_oracle_totals(
    world: WorldRepository,
    example_scenario,
    example_plan_payload,
) -> None:
    report = compute_budget(world, example_scenario, draft_from_plan(example_plan_payload))
    assert report.total == 17475
    assert report.by_category["transport"] == 2000
    assert report.by_category["lodging"] == 8400
    assert report.by_category["activities"] == 7075
    assert report.by_category["documents"] == 0
    assert report.by_category["local_transport"] == 0
    assert report.total == sum(report.by_category.values())
    assert all(isinstance(value, int) for value in report.by_category.values())
    assert all(isinstance(value, int) for value in report.per_traveler.values())


def test_std_02_single_occupant_pays_full_double_room(
    world: WorldRepository,
    example_scenario,
) -> None:
    traveler_id = example_scenario.travelers[0].id
    draft = PlanDraft(
        destination="ETH",
        traveler_ids=[traveler_id],
        transport=[
            {
                "transport_id": "T-ETH-B1",
                "date": example_scenario.trip.start_date,
                "traveler_ids": [traveler_id],
            },
            {
                "transport_id": "T-ETH-B2",
                "date": example_scenario.trip.end_date,
                "traveler_ids": [traveler_id],
            },
        ],
        lodging=[
            {
                "hotel_id": "H-ETH-2",
                "check_in": example_scenario.trip.start_date,
                "check_out": example_scenario.trip.end_date,
                "rooms": [{"room_type": "double", "traveler_ids": [traveler_id]}],
            }
        ],
        days=[],
        documents=[],
    )
    report = compute_budget(world, example_scenario, draft)
    assert report.by_category["lodging"] == 2800
    assert report.per_traveler[traveler_id] >= 2800
    lodging_share = 2800
    transport_share = 240
    assert report.per_traveler[traveler_id] == lodging_share + transport_share


def test_std_03_london_local_transport_uses_nights_plus_one(
    world: WorldRepository,
    scenarios,
) -> None:
    scenario = scenarios["s1"]
    traveler_ids = [traveler.id for traveler in scenario.travelers]
    draft = PlanDraft(
        destination="LON",
        traveler_ids=traveler_ids,
        transport=[
            {
                "transport_id": "T-LON-F2",
                "date": scenario.trip.start_date,
                "traveler_ids": traveler_ids,
            },
            {
                "transport_id": "T-LON-R2",
                "date": scenario.trip.end_date,
                "traveler_ids": traveler_ids,
            },
        ],
        lodging=[
            {
                "hotel_id": "H-LON-3",
                "check_in": scenario.trip.start_date,
                "check_out": scenario.trip.end_date,
                "rooms": [
                    {"room_type": "single", "traveler_ids": [traveler_ids[0]]},
                    {"room_type": "double", "traveler_ids": traveler_ids[1:3]},
                    {"room_type": "double", "traveler_ids": traveler_ids[3:5]},
                ],
            }
        ],
        days=[],
        documents=[{"doc_id": "DOC-UK-ETA", "traveler_ids": traveler_ids}],
    )
    report = compute_budget(world, scenario, draft)
    assert report.by_category["local_transport"] == 70 * 5 * 5 == 1750


def test_duplicate_document_entry_is_charged_once(world: WorldRepository, scenarios) -> None:
    """validate.py keeps a set of travelers per document, so a repeat costs nothing."""
    scenario = scenarios["s1"]
    once = lon_draft(scenario)
    twice = lon_draft(scenario, documents=[*once.documents, *once.documents])
    assert (
        compute_budget(world, scenario, twice).total
        == compute_budget(world, scenario, once).total
    )


def test_unknown_and_cross_city_ids_are_not_priced(world: WorldRepository, scenarios) -> None:
    """Grounding errors are compliance's job; costing must not crash on them."""
    scenario = scenarios["s1"]
    clean = lon_draft(scenario)
    ids = clean.traveler_ids
    date = scenario.trip.start_date
    stay = {"check_in": date, "check_out": scenario.trip.end_date,
            "rooms": [{"room_type": "double", "traveler_ids": ids[:2]}]}
    dirty = lon_draft(
        scenario,
        transport=[*clean.transport,
                   {"transport_id": "T-FAKE", "date": date, "traveler_ids": ids},
                   {"transport_id": "T-ETH-B1", "date": date, "traveler_ids": ids}],
        lodging=[*clean.lodging, {"hotel_id": "H-FAKE", **stay}, {"hotel_id": "H-ETH-1", **stay}],
        days=[{"date": date, "items": [
            {"activity_id": aid, "start": "10:00", "end": "12:00", "traveler_ids": ids}
            for aid in ("A-FAKE", "A-ETH-01")]}],
        documents=[*clean.documents, {"doc_id": "DOC-FAKE", "traveler_ids": ids}],
    )
    assert (
        compute_budget(world, scenario, dirty).total
        == compute_budget(world, scenario, clean).total
    )

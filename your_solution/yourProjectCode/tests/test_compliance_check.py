from __future__ import annotations

from datetime import date, timedelta

from tests.conftest import draft_from_plan
from src.tools.budget_calc import compute_budget
from src.tools.quality_check import check_quality
from src.models import LodgingBooking, PlanDraft, RoomAssignment
from src.tools.compliance_check import validate_compliance
from src.world import WorldRepository
from tests.helpers import (
    codes,
    eth_draft,
    lon_draft,
    traveler_ids,
    traveler_with_max_steps,
    traveler_with_wish,
    vegetarian_traveler,
)


def _friday(scenario) -> str:
    start = date.fromisoformat(scenario.trip.start_date)
    end = date.fromisoformat(scenario.trip.end_date)
    cursor = start
    while cursor <= end:
        if cursor.weekday() == 4:
            return cursor.isoformat()
        cursor += timedelta(days=1)
    raise AssertionError("scenario has no Friday")


def _saturday(scenario) -> str:
    start = date.fromisoformat(scenario.trip.start_date)
    end = date.fromisoformat(scenario.trip.end_date)
    cursor = start
    while cursor <= end:
        if cursor.weekday() == 5:
            return cursor.isoformat()
        cursor += timedelta(days=1)
    raise AssertionError("scenario has no Saturday")


def test_std_06_steps_activity_and_hotel(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    constrained = traveler_with_max_steps(scenario)
    activity_draft = eth_draft(
        scenario,
        days=[
            {
                "date": scenario.trip.start_date,
                "items": [
                    {
                        "activity_id": "A-ETH-03",
                        "start": "14:00",
                        "end": "16:00",
                        "traveler_ids": [constrained.id],
                    }
                ],
            }
        ],
    )
    activity_report = validate_compliance(world, scenario, activity_draft)
    steps = [item for item in activity_report.hard_violations if item.code == "STEPS"]
    assert steps
    assert steps[0].target_agent == "itinerary"

    hotel_draft = eth_draft(
        scenario,
        lodging=[
            {
                "hotel_id": "H-ETH-3",
                "check_in": scenario.trip.start_date,
                "check_out": scenario.trip.end_date,
                "rooms": [
                    {"room_type": "double", "traveler_ids": traveler_ids(scenario)[0:2]},
                    {"room_type": "double", "traveler_ids": traveler_ids(scenario)[2:4]},
                    {"room_type": "single", "traveler_ids": traveler_ids(scenario)[4:5]},
                ],
            }
        ],
    )
    hotel_report = validate_compliance(world, scenario, hotel_draft)
    hotel_steps = [item for item in hotel_report.hard_violations if item.code == "STEPS"]
    assert hotel_steps
    assert hotel_steps[0].target_agent == "budget"


def test_std_07_vegetarian_food(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    veg = vegetarian_traveler(scenario)
    draft = eth_draft(
        scenario,
        days=[
            {
                "date": scenario.trip.start_date,
                "items": [
                    {
                        "activity_id": "A-ETH-05",
                        "start": "16:00",
                        "end": "17:30",
                        "traveler_ids": [veg.id],
                    }
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    dietary = [item for item in report.hard_violations if item.code == "DIETARY"]
    assert dietary
    assert dietary[0].target_agent == "itinerary"


def test_std_08_friday_hours_override(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s2"]
    draft = eth_draft(
        scenario,
        days=[
            {
                "date": _friday(scenario),
                "items": [
                    {
                        "activity_id": "A-ETH-06",
                        "start": "14:00",
                        "end": "15:30",
                        "traveler_ids": traveler_ids(scenario),
                    }
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    assert "ACTIVITY_HOURS" in codes(report.hard_violations)


def test_std_09_saturday_closure_and_transport(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s2"]
    closed = eth_draft(
        scenario,
        days=[
            {
                "date": _saturday(scenario),
                "items": [
                    {
                        "activity_id": "A-ETH-06",
                        "start": "12:00",
                        "end": "13:30",
                        "traveler_ids": traveler_ids(scenario),
                    }
                ],
            }
        ],
    )
    closed_report = validate_compliance(world, scenario, closed)
    assert "ACTIVITY_CLOSED" in codes(closed_report.hard_violations)

    saturday_transport = eth_draft(
        scenario,
        transport=[
            {
                "transport_id": "T-ETH-B1",
                "date": _saturday(scenario),
                "traveler_ids": traveler_ids(scenario),
            },
            {
                "transport_id": "T-ETH-R2",
                "date": scenario.trip.end_date,
                "traveler_ids": traveler_ids(scenario),
            },
        ],
    )
    transport_report = validate_compliance(world, scenario, saturday_transport)
    assert "TRANSPORT" in codes(transport_report.hard_violations)


def test_std_10_missing_eta(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    ids = traveler_ids(scenario)
    draft = lon_draft(
        scenario,
        documents=[{"doc_id": "DOC-UK-ETA", "traveler_ids": ids[:-1]}],
    )
    report = validate_compliance(world, scenario, draft)
    docs = [item for item in report.hard_violations if item.code == "DOCUMENTS"]
    assert docs
    assert docs[0].target_agent == "budget"


def test_std_11_return_timing(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    draft = lon_draft(
        scenario,
        days=[
            {
                "date": scenario.trip.end_date,
                "items": [
                    {
                        "activity_id": "A-LON-01",
                        "start": "10:30",
                        "end": "13:30",
                        "traveler_ids": traveler_ids(scenario),
                    }
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    assert "TIMING" in codes(report.hard_violations)
    window = next(iter(report.traveler_windows.values()))
    assert window.end_date_latest_min == 13 * 60 + 15


def test_std_12_overlap(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    ids = traveler_ids(scenario)
    draft = eth_draft(
        scenario,
        days=[
            {
                "date": scenario.trip.start_date,
                "items": [
                    {
                        "activity_id": "A-ETH-06",
                        "start": "14:00",
                        "end": "15:30",
                        "traveler_ids": ids,
                    },
                    {
                        "activity_id": "A-ETH-04",
                        "start": "15:00",
                        "end": "17:00",
                        "traveler_ids": ids,
                    },
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    assert "OVERLAP" in codes(report.hard_violations)


def test_std_13_unknown_and_cross_city_ids(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    unknown = lon_draft(
        scenario,
        days=[
            {
                "date": scenario.trip.start_date,
                "items": [
                    {
                        "activity_id": "A-ATH-77",
                        "start": "18:30",
                        "end": "21:30",
                        "traveler_ids": traveler_ids(scenario),
                    }
                ],
            }
        ],
    )
    unknown_report = validate_compliance(world, scenario, unknown)
    assert "GROUNDING" in codes(unknown_report.hard_violations)

    cross = lon_draft(
        scenario,
        days=[
            {
                "date": scenario.trip.start_date,
                "items": [
                    {
                        "activity_id": "A-ETH-01",
                        "start": "18:30",
                        "end": "21:30",
                        "traveler_ids": traveler_ids(scenario),
                    }
                ],
            }
        ],
    )
    cross_report = validate_compliance(world, scenario, cross)
    assert "GROUNDING" in codes(cross_report.hard_violations)


def test_std_14_quiet_wish_is_soft(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    quiet_traveler = traveler_with_wish(scenario, "שקט")
    ids = traveler_ids(scenario)
    draft = eth_draft(
        scenario,
        lodging=[
            {
                "hotel_id": "H-ETH-2",
                "check_in": scenario.trip.start_date,
                "check_out": scenario.trip.end_date,
                "rooms": [
                    {"room_type": "double", "traveler_ids": [quiet_traveler.id, ids[1]]},
                    {"room_type": "double", "traveler_ids": ids[2:4]},
                    {"room_type": "single", "traveler_ids": ids[4:5]},
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    assert report.hard_violations == []
    notes, _ = check_quality(world, scenario, draft)
    assert any(n.code == "SOFT_WISH" and n.offending_ids[0] == quiet_traveler.id for n in notes)


def test_fr08_destination_must_be_allowed(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"].model_copy(update={"destinations_allowed": ["ETH"]})
    draft = lon_draft(scenario)
    report = validate_compliance(world, scenario, draft)
    assert "DESTINATION" in codes(report.hard_violations)


def test_fr08_checkout_must_follow_checkin(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    draft = eth_draft(
        scenario,
        lodging=[
            {
                "hotel_id": "H-ETH-1",
                "check_in": scenario.trip.end_date,
                "check_out": scenario.trip.start_date,
                "rooms": [
                    {"room_type": "double", "traveler_ids": traveler_ids(scenario)[0:2]},
                    {"room_type": "double", "traveler_ids": traveler_ids(scenario)[2:4]},
                    {"room_type": "single", "traveler_ids": traveler_ids(scenario)[4:5]},
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    assert "LODGING" in codes(report.hard_violations)


def test_fr08_missing_room_type_on_hotel(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    base = eth_draft(scenario)
    broken_room = RoomAssignment.model_construct(
        room_type="suite",
        traveler_ids=traveler_ids(scenario),
    )
    broken_lodging = LodgingBooking.model_construct(
        hotel_id="H-ETH-1",
        check_in=scenario.trip.start_date,
        check_out=scenario.trip.end_date,
        rooms=[broken_room],
    )
    draft = PlanDraft.model_construct(
        destination=base.destination,
        traveler_ids=base.traveler_ids,
        transport=base.transport,
        lodging=[broken_lodging],
        days=base.days,
        documents=base.documents,
        tradeoffs=base.tradeoffs,
    )
    report = validate_compliance(world, scenario, draft)
    assert "LODGING" in codes(report.hard_violations)


def test_fr08_city_mismatch_is_grounding(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    draft = lon_draft(
        scenario,
        lodging=[
            {
                "hotel_id": "H-ETH-1",
                "check_in": scenario.trip.start_date,
                "check_out": scenario.trip.end_date,
                "rooms": [
                    {"room_type": "double", "traveler_ids": traveler_ids(scenario)[0:2]},
                    {"room_type": "double", "traveler_ids": traveler_ids(scenario)[2:4]},
                    {"room_type": "single", "traveler_ids": traveler_ids(scenario)[4:5]},
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    assert "GROUNDING" in codes(report.hard_violations)


def test_fr08_unknown_traveler_ids(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    draft = eth_draft(
        scenario,
        days=[
            {
                "date": scenario.trip.start_date,
                "items": [
                    {
                        "activity_id": "A-ETH-06",
                        "start": "14:00",
                        "end": "15:30",
                        "traveler_ids": ["unknown-traveler"],
                    }
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    assert "GROUNDING" in codes(report.hard_violations)


def test_fr08_dates_outside_trip(world: WorldRepository, scenarios) -> None:
    scenario = scenarios["s1"]
    outside = (
        date.fromisoformat(scenario.trip.end_date) + timedelta(days=2)
    ).isoformat()
    draft = eth_draft(
        scenario,
        days=[
            {
                "date": outside,
                "items": [
                    {
                        "activity_id": "A-ETH-01",
                        "start": "09:00",
                        "end": "12:00",
                        "traveler_ids": traveler_ids(scenario),
                    }
                ],
            }
        ],
    )
    report = validate_compliance(world, scenario, draft)
    assert codes(report.hard_violations) & {"TIMING", "LODGING", "ACTIVITY_CLOSED"}


def test_std_21_official_example_has_no_hard_violation(
    world, example_scenario, example_plan_payload
) -> None:
    draft = draft_from_plan(example_plan_payload)
    assert validate_compliance(world, example_scenario, draft).hard_violations == []
    assert compute_budget(world, example_scenario, draft).violations == []

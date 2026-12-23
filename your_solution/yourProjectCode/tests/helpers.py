from __future__ import annotations

from src.models import PlanDraft, Scenario


def traveler_ids(scenario: Scenario) -> list[str]:
    return [traveler.id for traveler in scenario.travelers]


def traveler_with_max_steps(scenario: Scenario):
    return next(traveler for traveler in scenario.travelers if traveler.max_steps is not None)


def vegetarian_traveler(scenario: Scenario):
    return next(traveler for traveler in scenario.travelers if traveler.dietary == "vegetarian")


def traveler_with_wish(scenario: Scenario, token: str):
    return next(traveler for traveler in scenario.travelers if token in traveler.wishes)


def eth_draft(scenario: Scenario, **overrides) -> PlanDraft:
    ids = traveler_ids(scenario)
    payload = {
        "destination": "ETH",
        "traveler_ids": ids,
        "transport": [
            {
                "transport_id": "T-ETH-B1",
                "date": scenario.trip.start_date,
                "traveler_ids": ids,
            },
            {
                "transport_id": "T-ETH-R2",
                "date": scenario.trip.end_date,
                "traveler_ids": ids,
            },
        ],
        "lodging": [
            {
                "hotel_id": "H-ETH-1",
                "check_in": scenario.trip.start_date,
                "check_out": scenario.trip.end_date,
                "rooms": [
                    {"room_type": "double", "traveler_ids": ids[0:2]},
                    {"room_type": "double", "traveler_ids": ids[2:4]},
                    {"room_type": "single", "traveler_ids": ids[4:5]},
                ],
            }
        ],
        "days": [
            {
                "date": scenario.trip.start_date,
                "items": [
                    {
                        "activity_id": "A-ETH-06",
                        "start": "14:00",
                        "end": "15:30",
                        "traveler_ids": ids,
                    }
                ],
            }
        ],
        "documents": [],
        "tradeoffs": [],
    }
    payload.update(overrides)
    return PlanDraft.model_validate(payload)


def lon_draft(scenario: Scenario, **overrides) -> PlanDraft:
    ids = traveler_ids(scenario)
    payload = {
        "destination": "LON",
        "traveler_ids": ids,
        "transport": [
            {
                "transport_id": "T-LON-F2",
                "date": scenario.trip.start_date,
                "traveler_ids": ids,
            },
            {
                "transport_id": "T-LON-R2",
                "date": scenario.trip.end_date,
                "traveler_ids": ids,
            },
        ],
        "lodging": [
            {
                "hotel_id": "H-LON-1",
                "check_in": scenario.trip.start_date,
                "check_out": scenario.trip.end_date,
                "rooms": [
                    {"room_type": "double", "traveler_ids": ids[0:2]},
                    {"room_type": "double", "traveler_ids": ids[2:4]},
                    {"room_type": "single", "traveler_ids": ids[4:5]},
                ],
            }
        ],
        "days": [],
        "documents": [{"doc_id": "DOC-UK-ETA", "traveler_ids": ids}],
        "tradeoffs": [],
    }
    payload.update(overrides)
    return PlanDraft.model_validate(payload)


def codes(violations) -> set[str]:
    return {item.code for item in violations}


def ath_draft(scenario: Scenario, **overrides) -> PlanDraft:
    ids = traveler_ids(scenario)
    payload = {
        "destination": "ATH",
        "traveler_ids": ids,
        "transport": [
            {"transport_id": "T-ATH-F1", "date": scenario.trip.start_date, "traveler_ids": ids},
            {"transport_id": "T-ATH-R2", "date": scenario.trip.end_date, "traveler_ids": ids},
        ],
        "lodging": [
            {
                "hotel_id": "H-ATH-2",
                "check_in": scenario.trip.start_date,
                "check_out": scenario.trip.end_date,
                "rooms": [
                    {"room_type": "double", "traveler_ids": ids[0:2]},
                    {"room_type": "double", "traveler_ids": ids[2:4]},
                    {"room_type": "single", "traveler_ids": ids[4:5]},
                ],
            }
        ],
        "days": [],
        "documents": [],
        "tradeoffs": [],
    }
    payload.update(overrides)
    return PlanDraft.model_validate(payload)


def day(date: str, *items: tuple[str, str, str, list[str]]) -> dict:
    return {
        "date": date,
        "items": [
            {"activity_id": a, "start": s, "end": e, "traveler_ids": ids} for a, s, e, ids in items
        ],
    }

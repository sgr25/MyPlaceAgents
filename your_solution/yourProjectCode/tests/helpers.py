from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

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


S3_RUN1 = (
    Path(__file__).resolve().parents[2]
    / "stage1-single-agent" / "runs" / "s3_run1" / "trip_plan_s3.json"
)


def stage1_overlap_draft(**first_item) -> PlanDraft:
    """The real Stage 1 plan s3_run1 with one change: lunch on 22.3 starts an hour earlier.

    `first_item` changes the first activity of the trip instead.
    """
    plan = json.loads(S3_RUN1.read_text(encoding="utf-8"))
    lunch = plan["days"][1]["items"][1]
    assert (lunch["activity_id"], lunch["start"]) == ("A-ETH-06", "13:30")
    if first_item:
        plan["days"][0]["items"][0].update(first_item)
    else:
        lunch.update(start="12:30", end="14:00")
    plan.setdefault("documents", [])
    return PlanDraft.model_validate({k: v for k, v in plan.items() if k in PlanDraft.model_fields})


# --- drafts with no finding at all, for the orchestrator tests ---


def _dates(scenario: Scenario) -> list[str]:
    start = date.fromisoformat(scenario.trip.start_date)
    return [(start + timedelta(days=n)).isoformat() for n in range(5)]


def clean_days(scenario: Scenario, city: str, nightlife: bool = True) -> list[dict]:
    """A schedule with no quality note. Without `nightlife` one wish stays open."""
    ids, dates = traveler_ids(scenario), _dates(scenario)
    party = [t.id for t in scenario.travelers if "חיי לילה" in t.wishes]
    plans = {
        "ETH": (
            ("A-ETH-07", "20:30", "23:30"),
            [
                (0, "A-ETH-06", "14:00", "15:30"),
                (1, "A-ETH-01", "09:00", "12:00"),
                (2, "A-ETH-08", "10:00", "12:00"),
                (3, "A-ETH-04", "17:00", "19:00"),
            ],
        ),
        "LON": (
            ("A-LON-07", "19:30", "22:30"),
            [
                (1, "A-LON-02", "10:00", "13:00"),
                (2, "A-LON-01", "10:00", "13:00"),
                (3, "A-LON-04", "10:00", "13:00"),
            ],
        ),
        "ATH": (
            ("A-ATH-08", "20:30", "23:30"),
            [
                (1, "A-ATH-04", "10:00", "12:00"),
                (2, "A-ATH-06", "12:00", "13:30"),
                (3, "A-ATH-09", "10:00", "12:00"),
            ],
        ),
    }
    evening, items = plans[city]
    days = [day(dates[n], (activity, start, end, ids)) for n, activity, start, end in items]
    if nightlife:
        days[2]["items"] += day(dates[0], (*evening, party))["items"]
    return days


def clean_lon_draft(scenario: Scenario, **overrides) -> PlanDraft:
    """London with a quiet hotel for whoever asked for one."""
    quiet = traveler_with_wish(scenario, "שקט").id
    others = [i for i in traveler_ids(scenario) if i != quiet]
    stay = {"check_in": scenario.trip.start_date, "check_out": scenario.trip.end_date}
    pairs = [others[n : n + 2] for n in range(0, len(others), 2)]
    lodging = [
        {"hotel_id": "H-LON-2", **stay, "rooms": [{"room_type": "single", "traveler_ids": [quiet]}]},
        {
            "hotel_id": "H-LON-1",
            **stay,
            "rooms": [{"room_type": "double", "traveler_ids": pair} for pair in pairs],
        },
    ]
    return lon_draft(
        scenario, **{"lodging": lodging, "days": clean_days(scenario, "LON"), **overrides}
    )

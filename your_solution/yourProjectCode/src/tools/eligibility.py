"""Rules shared by the validator, the quality checks and the agent inputs (SPEC §3.4)."""

from __future__ import annotations

from src.models import Traveler


def opening_hours(activity: dict, weekday: str) -> tuple[str, str]:
    """Effective hours on that weekday. Whether it is open at all is in activity["days"]."""
    start, end = activity.get("hours_override", {}).get(weekday) or (
        activity["open"],
        activity["close"],
    )
    return start, end


def too_many_steps(place: dict, traveler: Traveler) -> bool:
    """`place` is a hotel or an activity."""
    return traveler.max_steps is not None and int(place["steps"]) > traveler.max_steps


def breaks_diet(activity: dict, traveler: Traveler) -> bool:
    return (
        traveler.dietary == "vegetarian"
        and activity["category"] == "food"
        and not activity["vegetarian_ok"]
    )

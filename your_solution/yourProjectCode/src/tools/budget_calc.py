"""Exact integer cost calculator matching the closed-world catalog."""

from __future__ import annotations

from datetime import date

from src.models import BudgetReport, PlanDraft, Scenario, ViolationDetail
from src.world import WorldRepository

CATEGORY_KEYS = ("transport", "lodging", "activities", "documents", "local_transport")


def _d(value: str) -> date:
    return date.fromisoformat(value)


def _nights(start: str, end: str) -> int:
    return (_d(end) - _d(start)).days


def compute_budget(
    world: WorldRepository,
    scenario: Scenario,
    draft: PlanDraft,
    relax: set[str] | None = None,
) -> BudgetReport:
    relax = relax or set()
    travelers = {traveler.id: traveler for traveler in scenario.travelers}
    traveler_ids = [tid for tid in draft.traveler_ids if tid in travelers]
    per_traveler = {traveler_id: 0 for traveler_id in traveler_ids}
    by_category = {key: 0 for key in CATEGORY_KEYS}

    dest = world.rules["destinations"][draft.destination]
    trip_nights = _nights(scenario.trip.start_date, scenario.trip.end_date)

    # Unknown and cross-city IDs are not priced (same as validate.py); compliance reports them.
    in_dest = lambda item: item is not None and item["city"] == draft.destination

    holders: dict[str, set[str]] = {}
    for booking in draft.documents:
        if booking.doc_id in world.rules["documents"]:
            holders.setdefault(booking.doc_id, set()).update(booking.traveler_ids)
    for doc_id, traveler_set in holders.items():
        fee = int(world.rules["documents"][doc_id]["fee_pp_ils"])
        for traveler_id in traveler_set:
            if traveler_id not in per_traveler:
                continue
            per_traveler[traveler_id] += fee
            by_category["documents"] += fee

    for booking in draft.transport:
        item = world.transport_by_id.get(booking.transport_id)
        if not in_dest(item):
            continue
        price = int(item["price_pp"])
        for traveler_id in booking.traveler_ids:
            if traveler_id not in per_traveler:
                continue
            per_traveler[traveler_id] += price
            by_category["transport"] += price

    for booking in draft.lodging:
        hotel = world.hotels_by_id.get(booking.hotel_id)
        if not in_dest(hotel):
            continue
        try:
            nights = _nights(booking.check_in, booking.check_out)
        except ValueError:
            continue
        if nights <= 0:
            continue
        for room in booking.rooms:
            if room.room_type not in hotel["room_price_per_night"]:
                continue  # compliance reports it
            price = int(hotel["room_price_per_night"][room.room_type]) * nights
            by_category["lodging"] += price
            occupants = [tid for tid in room.traveler_ids if tid in per_traveler]
            share_base = max(len(room.traveler_ids), 1)
            share = price // share_base
            for traveler_id in occupants:
                per_traveler[traveler_id] += share

    activity_cost = {traveler_id: 0 for traveler_id in per_traveler}
    for day in draft.days:
        for item in day.items:
            activity = world.activities_by_id.get(item.activity_id)
            if not in_dest(activity):
                continue
            price = int(activity["price_pp"])
            for traveler_id in item.traveler_ids:
                if traveler_id not in per_traveler:
                    continue
                per_traveler[traveler_id] += price
                activity_cost[traveler_id] += price
                by_category["activities"] += price

    local_days = trip_nights + 1
    local_pp = int(dest["local_transport_pp_per_day"]) * local_days
    for traveler_id in traveler_ids:
        per_traveler[traveler_id] += local_pp
        by_category["local_transport"] += local_pp

    total = sum(by_category.values())
    remaining_group = int(scenario.group_budget_ils) - total
    remaining_personal: dict[str, int | None] = {}
    violations: list[ViolationDetail] = []

    if total > scenario.group_budget_ils and "budget" not in relax:
        violations.append(
            ViolationDetail(
                code="BUDGET_GROUP",
                severity="HARD_VETO",
                target_agent=(
                    "budget"
                    if total - by_category["activities"] > scenario.group_budget_ils
                    else "itinerary"
                ),
                message_he=f"העלות {total} חורגת מתקציב הקבוצה {scenario.group_budget_ils}",
                offending_ids=[draft.destination],
            )
        )

    for traveler_id in traveler_ids:
        traveler = travelers[traveler_id]
        cap = traveler.personal_budget_ils
        if cap is None:
            remaining_personal[traveler_id] = None
            continue
        remaining_personal[traveler_id] = cap - per_traveler[traveler_id]
        if per_traveler[traveler_id] > cap and "budget" not in relax:
            violations.append(
                ViolationDetail(
                    code="BUDGET_PERSONAL",
                    severity="HARD_VETO",
                    target_agent=(
                        "budget"
                        if per_traveler[traveler_id] - activity_cost[traveler_id] > cap
                        else "itinerary"
                    ),
                    message_he=f"העלות האישית של {traveler.name} חורגת מהתקרה {cap}",
                    offending_ids=[traveler_id],
                )
            )

    return BudgetReport(
        total=total,
        by_category=by_category,
        per_traveler=per_traveler,
        remaining_group_ils=remaining_group,
        remaining_per_traveler_ils=remaining_personal,
        violations=violations,
    )

"""Destination feasibility gate with split-hotel minimum costing."""

from __future__ import annotations

import calendar
from collections.abc import Callable, Iterator
from datetime import date
from itertools import product

from src.models import DestinationFeasibility, Scenario, Traveler, ViolationDetail
from src.tools.compliance_check import WISH_QUIET
from src.tools.eligibility import too_many_steps
from src.world import WorldRepository

DOW = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _d(value: str) -> date:
    return date.fromisoformat(value)


def _dow(value: date) -> str:
    return DOW[value.weekday()]


def add_months(value: date, months: int) -> date:
    year, month = divmod(value.month - 1 + months, 12)
    year += value.year
    month += 1
    return date(year, month, min(value.day, calendar.monthrange(year, month)[1]))


def _blocker(code: str, message: str, offending: list[str], target: str = "budget") -> ViolationDetail:
    return ViolationDetail(
        code=code,  # type: ignore[arg-type]
        severity="HARD_VETO",
        target_agent=target,  # type: ignore[arg-type]
        message_he=message,
        offending_ids=offending,
    )


def _hotel_ok(hotel: dict, traveler: Traveler) -> bool:
    return not too_many_steps(hotel, traveler)


def _room_options(hotel: dict, people: list[Traveler], nights: int) -> list[tuple[int, dict[str, int]]]:
    priced: list[tuple[int, dict[str, int]]] = []

    def rec(remaining: list[Traveler], acc_cost: int, shares: dict[str, int]) -> None:
        if not remaining:
            priced.append((acc_cost, dict(shares)))
            return
        first = remaining[0]
        rest = remaining[1:]
        single_price = int(hotel["room_price_per_night"]["single"]) * nights
        shares[first.id] = shares.get(first.id, 0) + single_price
        rec(rest, acc_cost + single_price, shares)
        shares[first.id] -= single_price

        double_price = int(hotel["room_price_per_night"]["double"]) * nights
        half = double_price // 2
        for index, other in enumerate(rest):
            shares[first.id] = shares.get(first.id, 0) + half
            shares[other.id] = shares.get(other.id, 0) + half
            rec(rest[:index] + rest[index + 1 :], acc_cost + double_price, shares)
            shares[first.id] -= half
            shares[other.id] -= half

    rec(people, 0, {person.id: 0 for person in people})
    return priced


def _priced_stays(
    world: WorldRepository,
    destination: str,
    travelers: list[Traveler],
    start: date,
    end: date,
    allowed: Callable[[dict, Traveler], bool] = _hotel_ok,
) -> Iterator[tuple[int, dict[str, int]]]:
    """(group total, cost per traveler) of every room plan, with the cheapest fares."""
    nights = (end - start).days
    legs = world.transport_by_city.get(destination, [])
    outbound = [t for t in legs if t["direction"] == "outbound" and _dow(start) in t["days"]]
    inbound = [t for t in legs if t["direction"] == "return" and _dow(end) in t["days"]]
    if not outbound or not inbound:
        return
    dest = world.rules["destinations"][destination]
    base_pp = (
        min(int(t["price_pp"]) for t in outbound)
        + min(int(t["price_pp"]) for t in inbound)
        + sum(int(world.rules["documents"][d]["fee_pp_ils"]) for d in dest["documents"])
        + int(dest["local_transport_pp_per_day"]) * (nights + 1)
    )
    hotels = {hotel["id"]: hotel for hotel in world.hotels_by_city.get(destination, [])}
    options = [[h for h in hotels.values() if allowed(h, person)] for person in travelers]
    for choice in product(*options):
        grouped: dict[str, list[Traveler]] = {}
        for traveler, hotel in zip(travelers, choice, strict=True):
            grouped.setdefault(hotel["id"], []).append(traveler)
        rooms = [_room_options(hotels[hid], people, nights) for hid, people in grouped.items()]
        for combo in product(*rooms):
            costs = {traveler.id: base_pp for traveler in travelers}
            for _, shares in combo:
                for traveler_id, amount in shares.items():
                    costs[traveler_id] += amount
            yield base_pp * len(travelers) + sum(price for price, _ in combo), costs


def _within_budget(scenario: Scenario, travelers: list[Traveler], total: int, costs: dict) -> bool:
    return total <= scenario.group_budget_ils and all(
        t.personal_budget_ils is None or costs[t.id] <= t.personal_budget_ils for t in travelers
    )


def can_afford(
    world: WorldRepository,
    scenario: Scenario,
    destination: str,
    traveler_ids: list[str],
    allowed: Callable[[dict, Traveler], bool],
) -> bool:
    """Is there a room plan among the allowed hotels that respects every budget?"""
    travelers = [t for t in scenario.travelers if t.id in traveler_ids]
    start, end = _d(scenario.trip.start_date), _d(scenario.trip.end_date)
    return any(
        _within_budget(scenario, travelers, total, costs)
        for total, costs in _priced_stays(world, destination, travelers, start, end, allowed)
    )


def _true_min_cost(
    world: WorldRepository,
    destination: str,
    travelers: list[Traveler],
    start: date,
    end: date,
    scenario: Scenario,
    relax_budget: bool,
) -> tuple[int | None, list[ViolationDetail]]:
    legs = world.transport_by_city.get(destination, [])
    for direction, day in (("outbound", start), ("return", end)):
        if not any(t["direction"] == direction and _dow(day) in t["days"] for t in legs):
            message = f"אין תחבורה זמינה ליעד {destination} בתאריכי הטיול"
            return None, [_blocker("TRANSPORT", message, [destination])]
    hotels = world.hotels_by_city.get(destination, [])
    if any(not any(_hotel_ok(h, t) for h in hotels) for t in travelers):
        message = f"אין מלון נגיש לכל המטיילים ביעד {destination}"
        return None, [_blocker("STEPS", message, [destination])]

    best: int | None = None
    cheapest: int | None = None
    lowest = {t.id: None for t in travelers}
    for total, costs in _priced_stays(world, destination, travelers, start, end):
        cheapest = total if cheapest is None else min(cheapest, total)
        for traveler_id, cost in costs.items():
            if lowest[traveler_id] is None or cost < lowest[traveler_id]:
                lowest[traveler_id] = cost
        if relax_budget or _within_budget(scenario, travelers, total, costs):
            best = total if best is None else min(best, total)
    if best is not None:
        return best, []

    capped = [t for t in travelers if t.personal_budget_ils is not None]
    over = [t for t in capped if lowest[t.id] > t.personal_budget_ils]
    group_over = cheapest > scenario.group_budget_ils
    if not over and not group_over:
        over = capped  # each fits alone, but not all at once
    blockers = []
    if group_over:
        message = f"עלות המינימום ליעד {destination} חורגת מתקציב הקבוצה"
        blockers.append(_blocker("BUDGET_GROUP", message, [destination]))
    for t in over:
        message = f"עלות המינימום ליעד {destination} חורגת מהתקרה של {t.name}"
        blockers.append(_blocker("BUDGET_PERSONAL", message, [t.id, destination]))
    return cheapest, blockers


def _min_quiet_cost(
    world: WorldRepository,
    destination: str,
    travelers: list[Traveler],
    start: date,
    end: date,
    scenario: Scenario,
    relax_budget: bool,
) -> int | None:
    """min_cost_ils with a quiet hotel for whoever asked. None only if no such stay exists."""

    def allowed(hotel: dict, traveler: Traveler) -> bool:
        return _hotel_ok(hotel, traveler) and (WISH_QUIET not in traveler.wishes or hotel["quiet"])

    best: int | None = None
    cheapest: int | None = None
    for total, costs in _priced_stays(world, destination, travelers, start, end, allowed):
        cheapest = total if cheapest is None else min(cheapest, total)
        if relax_budget or _within_budget(scenario, travelers, total, costs):
            best = total if best is None else min(best, total)
    return cheapest if best is None else best


def preflight_check(
    world: WorldRepository,
    scenario: Scenario,
    relax: set[str] | None = None,
    active_traveler_ids: list[str] | None = None,
) -> list[DestinationFeasibility]:
    relax = relax or set()
    start = _d(scenario.trip.start_date)
    end = _d(scenario.trip.end_date)
    travelers = [
        traveler
        for traveler in scenario.travelers
        if active_traveler_ids is None or traveler.id in active_traveler_ids
    ]
    results: list[DestinationFeasibility] = []

    for destination in scenario.destinations_allowed:
        blockers: list[ViolationDetail] = []
        dest = world.rules["destinations"].get(destination)
        if dest is None:
            results.append(
                DestinationFeasibility(
                    destination=destination,
                    feasible=False,
                    blockers=[_blocker("DESTINATION", f"יעד לא קיים: {destination}", [destination])],
                )
            )
            continue

        if scenario.abroad_only and not dest["abroad"] and "abroad_only" not in relax:
            blockers.append(
                _blocker("ABROAD_ONLY", f"היעד {destination} אינו בחוץ לארץ", [destination])
            )

        passport_rule = dest.get("passport")
        if passport_rule and "passport" not in relax:
            for traveler in travelers:
                expires = _d(traveler.passport_expires)
                if passport_rule["type"] == "schengen":
                    need = add_months(end, int(passport_rule["min_validity_months_after_departure"]))
                    if expires < need:
                        blockers.append(
                            _blocker(
                                "PASSPORT",
                                f"הדרכון של {traveler.name} אינו בתוקף הנדרש ליעד {destination}",
                                [traveler.id, destination],
                            )
                        )
                elif passport_rule["type"] == "valid_through_stay" and expires < end:
                    blockers.append(
                        _blocker(
                            "PASSPORT",
                            f"הדרכון של {traveler.name} פג לפני סוף הטיול",
                            [traveler.id, destination],
                        )
                    )

        min_cost, cost_blockers = _true_min_cost(
            world,
            destination,
            travelers,
            start,
            end,
            scenario,
            relax_budget="budget" in relax,
        )
        blockers.extend(cost_blockers)
        results.append(
            DestinationFeasibility(
                destination=destination,
                feasible=not blockers,
                blockers=blockers,
                min_cost_ils=min_cost,
                min_cost_quiet_ils=_min_quiet_cost(
                    world, destination, travelers, start, end, scenario, "budget" in relax
                ),
            )
        )
    return results

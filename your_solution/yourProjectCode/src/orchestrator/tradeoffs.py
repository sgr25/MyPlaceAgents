"""Tradeoffs about steps, diet, split lodging and the destination: facts, not guesses of a model.

The rules are in SPEC §6, "Tradeoffs of hard limits" and "Destination tradeoff".
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import date

from src.models import (
    ActivityItem,
    DestinationFeasibility,
    LodgingBooking,
    PlanDraft,
    Scenario,
    TradeoffItem,
    Traveler,
)
from src.orchestrator.narrative import with_blocked_facts
from src.tools.agent_inputs import city_name, describe_blocked
from src.tools.compliance_check import WISH_QUIET
from src.tools.eligibility import breaks_diet, too_many_steps
from src.world import WorldRepository

Bars = Callable[[dict, Traveler], bool]


def _day_month(iso: str) -> str:
    day = date.fromisoformat(iso)
    return f"{day.day}.{day.month}"


def _going(scenario: Scenario, draft: PlanDraft) -> list[Traveler]:
    return [t for t in scenario.travelers if t.id in draft.traveler_ids]


def _barred(activity: dict, traveler: Traveler) -> bool:
    return too_many_steps(activity, traveler) or breaks_diet(activity, traveler)


def _missed(
    world: WorldRepository, draft: PlanDraft, traveler: Traveler
) -> Iterator[tuple[str, ActivityItem, dict]]:
    """(date, item, activity) that others do without this traveler."""
    for day in draft.days:
        for item in day.items:
            if item.traveler_ids and traveler.id not in item.traveler_ids:
                yield day.date, item, world.activities_by_id[item.activity_id]


def _mentions(text: str, places: list[dict]) -> bool:
    return any(place["id"] in text or place["name"] in text for place in places)


# --- the entries of the model ---


def model_tradeoffs(
    world: WorldRepository, scenario: Scenario, draft: PlanDraft
) -> list[TradeoffItem]:
    """The entries of the model without its own reasons for an exclusion."""
    excluded = {}
    for traveler in _going(scenario, draft):
        missed = [activity for _, _, activity in _missed(world, draft, traveler)]
        if any(_barred(activity, traveler) for activity in missed):
            excluded[traveler.id] = traveler, [a for a in missed if not _barred(a, traveler)]

    def stays(entry: TradeoffItem) -> bool:
        if entry.traveler_id not in excluded:
            return True
        traveler, skipped = excluded[entry.traveler_id]
        text = f"{entry.issue} {entry.decision} {entry.reason}"
        options = world.activities_by_city[draft.destination]
        if _mentions(text, [a for a in options if _barred(a, traveler)]):
            return False
        return any(wish in text for wish in traveler.wishes) or _mentions(text, skipped)

    return [entry for entry in draft.tradeoffs if stays(entry)]


# --- the entries of code ---


def _missed_because(
    world: WorldRepository, draft: PlanDraft, traveler: Traveler, bars: Bars
) -> str:
    """Every activity that this limit keeps the traveler out of. Empty: none."""
    parts = []
    for day, item, activity in _missed(world, draft, traveler):
        if not bars(activity, traveler):
            continue
        steps = f"{activity['steps']} מדרגות, " if bars is too_many_steps else ""
        part = f"{activity['name']} ({activity['id']}, {steps}{_day_month(day)})"
        meanwhile = [
            f"{world.activities_by_id[other.activity_id]['name']} ({other.activity_id})"
            for same_day in draft.days
            if same_day.date == day
            for other in same_day.items
            if traveler.id in other.traveler_ids
            and other.start < item.end
            and item.start < other.end
        ]
        parts.append(f"{part}, ובאותו זמן: {', '.join(meanwhile)}" if meanwhile else part)
    return "; ".join(parts)


def _split_nights(draft: PlanDraft) -> list[tuple[list[LodgingBooking], list[str]]]:
    """(bookings, nights) for every different way in which the group sleeps apart."""
    nights = sorted({
        date.fromordinal(n).isoformat()
        for b in draft.lodging
        for n in range(
            date.fromisoformat(b.check_in).toordinal(), date.fromisoformat(b.check_out).toordinal()
        )
    })
    found: list[tuple[list[LodgingBooking], list[str]]] = []
    for night in nights:
        bookings = [b for b in draft.lodging if b.check_in <= night < b.check_out]
        if len({b.hotel_id for b in bookings}) < 2:
            continue
        for known, dates in found:
            if [(b.hotel_id, b.rooms) for b in known] == [(b.hotel_id, b.rooms) for b in bookings]:
                dates.append(night)
                break
        else:
            found.append((bookings, [night]))
    return found


def _split_facts(
    world: WorldRepository, going: list[Traveler], bookings: list[LodgingBooking]
) -> tuple[str, list[str]]:
    """(who sleeps where, what the catalog says about it)."""
    guests: dict[str, set[str]] = {}
    price: dict[str, int] = {}
    for booking in bookings:
        rates = world.hotels_by_id[booking.hotel_id]["room_price_per_night"]
        guests.setdefault(booking.hotel_id, set()).update(
            i for room in booking.rooms for i in room.traveler_ids
        )
        price[booking.hotel_id] = price.get(booking.hotel_id, 0) + sum(
            rates[room.room_type] for room in booking.rooms
        )
    hotels = {hotel_id: world.hotels_by_id[hotel_id] for hotel_id in guests}

    where, facts = [], []
    all_quiet = all(hotel["quiet"] for hotel in hotels.values())
    for hotel_id, hotel in hotels.items():
        inside = [t for t in going if t.id in guests[hotel_id]]
        where.append(f"{hotel['name']} ({hotel_id}): {', '.join(t.name for t in inside)}")
        pleased = [t.name for t in inside if WISH_QUIET in t.wishes]
        if hotel["quiet"] and not all_quiet and pleased:
            facts.append(f"בקשת השקט של {', '.join(pleased)} מתמלאת ב-{hotel_id}")
        kept_out = [
            f"{t.name} (עד {t.max_steps})"
            for t in going
            if t not in inside and too_many_steps(hotel, t)
        ]
        if kept_out and not hotel.get("elevator"):
            names = ", ".join(kept_out)
            facts.append(f"ב-{hotel_id} יש {hotel['steps']} מדרגות, מעל המגבלה של {names}")
    if not facts:
        prices = ", ".join(f'{cost:,} ש"ח ב-{hotel_id}' for hotel_id, cost in price.items())
        facts.append(f"מחיר החדרים ללילה: {prices}")
    return "; ".join(where), facts


def limit_tradeoffs(
    world: WorldRepository, scenario: Scenario, draft: PlanDraft
) -> list[TradeoffItem]:
    going = _going(scenario, draft)
    entries = []
    for t in going:
        if steps := _missed_because(world, draft, t, too_many_steps):
            entries.append(TradeoffItem(
                traveler_id=t.id,
                issue=f"מגבלת המדרגות של {t.name}: עד {t.max_steps}",
                decision=f"בלי {t.name}: {steps}",
                reason=f"כדי להגיע לשם צריך לעלות יותר מ-{t.max_steps} מדרגות",
            ))
        if diet := _missed_because(world, draft, t, breaks_diet):
            entries.append(TradeoffItem(
                traveler_id=t.id,
                issue=f"תזונה צמחונית: {t.name}",
                decision=f"בלי {t.name}: {diet}",
                reason="אין שם אפשרות צמחונית",
            ))

    if splits := _split_nights(draft):
        first = min(b.check_in for b in draft.lodging)
        last = max(b.check_out for b in draft.lodging)
        nights = date.fromisoformat(last).toordinal() - date.fromisoformat(first).toordinal()
        decisions: list[str] = []
        reasons: list[str] = []
        for bookings, dates in splits:
            where, facts = _split_facts(world, going, bookings)
            when = ", ".join(map(_day_month, dates))
            decisions.append(where if len(dates) == nights else f"בלילות {when}: {where}")
            reasons += [fact for fact in facts if fact not in reasons]
        entries.append(TradeoffItem(
            issue="הקבוצה ישנה ביותר ממלון אחד",
            decision=". ".join(decisions),
            reason=". ".join(reasons),
        ))
    return entries


def _why_blocked(
    world: WorldRepository, scenario: Scenario, found: DestinationFeasibility
) -> str:
    """Every reason with its own numbers, so that none of them lands on another reason."""
    reasons = []
    for blocker in found.blockers:
        alone = found.model_copy(update={"blockers": [blocker]})
        [reason] = describe_blocked(world, scenario, alone).reasons_he
        reasons.append(with_blocked_facts(world, scenario, alone, reason))
    return f"{city_name(world, found.destination)} - {', '.join(reasons)}"


def destination_tradeoff(
    world: WorldRepository,
    scenario: Scenario,
    preflight: list[DestinationFeasibility],
    draft: PlanDraft,
    total_ils: int,
) -> list[TradeoffItem]:
    """What was possible, what it costs and what was blocked.

    Not why the model chose it: that is in the trace.
    """
    minimum = {f.destination: f.min_cost_ils for f in preflight if f.feasible}
    blocked = "; ".join(_why_blocked(world, scenario, f) for f in preflight if not f.feasible)
    names = {city: city_name(world, city) for city in minimum}
    chosen = names[draft.destination]
    if len(minimum) == 1:
        if not blocked:
            return []
        return [TradeoffItem(
            issue=f"רק יעד אחד אפשרי: {chosen}",
            decision=f"הטיול מתוכנן ל{chosen}",
            reason=f"יעדים שנפסלו: {blocked}",
        )]
    others = [names[city] for city in minimum if city != draft.destination]
    costs = ", ".join(f'{names[city]} {cost:,} ש"ח' for city, cost in minimum.items())
    reason = (
        f"עלות המינימום לקבוצה, בלי פעילויות: {costs}. "
        f'התוכנית המלאה ב{chosen} עולה {total_ils:,} ש"ח'
    )
    dearer = [names[city] for city, cost in minimum.items() if cost > total_ils]
    if dearer:
        reason += f", פחות מהמינימום של {', '.join(dearer)}"
    if blocked:
        reason += f". יעדים שנפסלו: {blocked}"
    return [TradeoffItem(
        issue=f"יש יותר מיעד אפשרי אחד: {', '.join(names.values())}",
        decision=f"נבחר היעד {chosen}, ולא {', '.join(others)}",
        reason=reason,
    )]

"""Builds exactly what each LLM agent sees (SPEC §2, §3.4). Deterministic, no LLM.

Hidden fields (design §4.1) are left out by construction: nothing is copied from the scenario
except the typed fields below, never `notes` or `story`. `notes` is read in one place, to find
who organizes the trip, and only the name is passed on.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from src.models import (
    ActivityOption,
    BlockedDestination,
    Bottleneck,
    BudgetInput,
    BudgetTraveler,
    DayOptions,
    DestinationFeasibility,
    DestinationOption,
    FindingLine,
    HotelOption,
    ItineraryInput,
    ItineraryProposal,
    ItineraryTraveler,
    LineOption,
    LogisticsProposal,
    NarrativeAlternative,
    NarrativeInput,
    OpenSlot,
    PlanDraft,
    Revision,
    Scenario,
    Traveler,
    ViolationDetail,
)
from src.tools.budget_calc import compute_budget
from src.tools.compliance_check import DOW, WISH_QUIET, validate_compliance
from src.tools.documents import build_documents
from src.tools.eligibility import breaks_diet, opening_hours, too_many_steps
from src.tools.preflight import preflight_check
from src.world import WorldRepository

ORGANIZER = re.compile(r"(?<![א-ת])ה?מארג(?:ן|נת)(?![א-ת])")


def _minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _trip_days(scenario: Scenario) -> list[date]:
    start = date.fromisoformat(scenario.trip.start_date)
    end = date.fromisoformat(scenario.trip.end_date)
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _may_join(activity: dict, traveler: Traveler) -> bool:
    return not too_many_steps(activity, traveler) and not breaks_diet(activity, traveler)


def _suitable(world: WorldRepository, city: str, traveler: Traveler, day: date) -> list[dict]:
    """Open that day, allowed for the traveler, and not nightlife for someone who wants quiet."""
    return [
        a
        for a in world.activities_by_city[city]
        if DOW[day.weekday()] in a["days"]
        and _may_join(a, traveler)
        and not (a["category"] == "nightlife" and WISH_QUIET in traveler.wishes)
    ]


def _middle_days_minimum(
    world: WorldRepository, city: str, traveler: Traveler, days: list[date]
) -> int | None:
    """Lowest total price of one suitable activity per middle day, all different."""
    totals: dict[frozenset[str], int] = {frozenset(): 0}
    for day in days[1:-1]:
        longer: dict[frozenset[str], int] = {}
        for used, total in totals.items():
            for activity in _suitable(world, city, traveler, day):
                if activity["id"] in used:
                    continue
                key, cost = used | {activity["id"]}, total + int(activity["price_pp"])
                longer[key] = min(cost, longer.get(key, cost))
        totals = longer
    return min(totals.values(), default=None)


def _lines(world: WorldRepository, city: str, days: list[date]) -> list[LineOption]:
    transfer = int(world.rules["destinations"][city]["transfer_min"])
    timing = world.rules["timing"]
    options = []
    for line in world.transport_by_city[city]:
        outbound = line["direction"] == "outbound"
        day = days[0] if outbound else days[-1]
        if DOW[day.weekday()] not in line["days"]:
            continue
        buffer = timing["flight_checkin_buffer_min" if line["mode"] == "flight" else "bus_buffer_min"]
        arrival = _clock(_minutes(line["arrive"]) + transfer)
        departure = _clock(_minutes(line["depart"]) - int(buffer) - transfer)
        options.append(
            LineOption(
                transport_id=line["id"],
                direction=line["direction"],
                mode=line["mode"],
                date=day.isoformat(),
                price_pp_ils=line["price_pp"],
                first_start=arrival if outbound else None,
                last_end=None if outbound else departure,
            )
        )
    return options


def _destination(
    world: WorldRepository,
    found: DestinationFeasibility,
    travelers: list[Traveler],
    days: list[date],
) -> DestinationOption:
    city = found.destination
    rules = world.rules["destinations"][city]
    fees = sum(int(world.rules["documents"][d]["fee_pp_ils"]) for d in rules["documents"])
    nights = len(days) - 1
    return DestinationOption(
        destination=city,
        min_cost_ils=found.min_cost_ils,
        min_cost_quiet_ils=found.min_cost_quiet_ils,
        fixed_cost_pp_ils=fees + int(rules["local_transport_pp_per_day"]) * len(days),
        transport=_lines(world, city, days),
        hotels=[
            HotelOption(
                hotel_id=h["id"],
                name=h["name"],
                stars=h["stars"],
                quiet=h["quiet"],
                notes=h["notes"],
                stay_price_ils={
                    room: int(price) * nights for room, price in h["room_price_per_night"].items()
                },
                eligible_traveler_ids=[t.id for t in travelers if not too_many_steps(h, t)],
            )
            for h in world.hotels_by_city[city]
        ],
        middle_days_min_ils={
            t.id: _middle_days_minimum(world, city, t, days)
            for t in travelers
            if t.personal_budget_ils is not None
        },
    )


def build_budget_input(
    world: WorldRepository,
    scenario: Scenario,
    relax: set[str] | None = None,
    active_traveler_ids: list[str] | None = None,
    previous: LogisticsProposal | None = None,
    revision: Revision | None = None,
) -> BudgetInput:
    relax = relax or set()
    travelers = [
        t
        for t in scenario.travelers
        if active_traveler_ids is None or t.id in active_traveler_ids
    ]
    days = _trip_days(scenario)
    return BudgetInput(
        start_date=scenario.trip.start_date,
        end_date=scenario.trip.end_date,
        group_budget_ils=scenario.group_budget_ils,
        relaxes=sorted(relax),
        travelers=[
            BudgetTraveler(
                id=t.id,
                name=t.name,
                max_steps=t.max_steps,
                personal_budget_ils=t.personal_budget_ils,
                wants_quiet=WISH_QUIET in t.wishes,
            )
            for t in travelers
        ],
        destinations=[
            _destination(world, found, travelers, days)
            for found in preflight_check(world, scenario, relax, active_traveler_ids)
            if found.feasible
        ],
        previous=previous,
        revision=revision,
    )


def build_itinerary_input(
    world: WorldRepository,
    scenario: Scenario,
    logistics: LogisticsProposal,
    relax: set[str] | None = None,
    previous: ItineraryProposal | None = None,
    revision: Revision | None = None,
) -> ItineraryInput:
    relax = relax or set()
    city = logistics.destination
    draft = PlanDraft(
        destination=city,
        traveler_ids=logistics.traveler_ids,
        transport=logistics.transport,
        lodging=logistics.lodging,
        days=[],
        documents=build_documents(world, city, logistics.traveler_ids),
    )
    report = validate_compliance(world, scenario, draft, relax)
    money = compute_budget(world, scenario, draft, relax)
    broken = sorted({v.code for v in [*report.hard_violations, *money.violations]})
    if broken:
        raise ValueError(f"the logistics have hard violations: {', '.join(broken)}")
    windows = report.traveler_windows
    travelers = [t for t in scenario.travelers if t.id in logistics.traveler_ids]
    days = _trip_days(scenario)
    activities = world.activities_by_city[city]

    bottlenecks = []
    for day in days[1:-1]:
        for traveler in travelers:
            options = [a["id"] for a in _suitable(world, city, traveler, day)]
            if len(options) <= 1:
                bottlenecks.append(
                    Bottleneck(
                        date=day.isoformat(), traveler_id=traveler.id, activity_ids=options
                    )
                )

    def open_on(day: date) -> list[OpenSlot]:
        weekday = DOW[day.weekday()]
        slots = []
        for activity in activities:
            if weekday in activity["days"]:
                opens, closes = opening_hours(activity, weekday)
                slots.append(OpenSlot(activity_id=activity["id"], open=opens, close=closes))
        return slots

    return ItineraryInput(
        destination=city,
        relaxes=sorted(relax),
        remaining_group_ils=money.remaining_group_ils,
        travelers=[
            ItineraryTraveler(
                id=t.id,
                name=t.name,
                wishes=t.wishes,
                dietary=t.dietary,
                max_steps=t.max_steps,
                remaining_ils=money.remaining_per_traveler_ils[t.id],
                first_start=_clock(windows[t.id].start_date_earliest_min),
                last_end=_clock(windows[t.id].end_date_latest_min),
            )
            for t in travelers
        ],
        activities=[
            ActivityOption(
                activity_id=a["id"],
                name=a["name"],
                category=a["category"],
                price_pp_ils=a["price_pp"],
                duration_min=a["duration_min"],
                eligible_traveler_ids=[t.id for t in travelers if _may_join(a, t)],
            )
            for a in activities
        ],
        days=[DayOptions(date=d.isoformat(), open_activities=open_on(d)) for d in days],
        bottlenecks=bottlenecks,
        previous=previous,
        revision=revision,
    )


def organizer_name(scenario: Scenario) -> str | None:
    return next((t.name for t in scenario.travelers if ORGANIZER.search(t.notes or "")), None)


def city_name(world: WorldRepository, city: str) -> str:
    return world.rules["destinations"][city]["name"]


def describe_blocked(
    world: WorldRepository, scenario: Scenario, found: DestinationFeasibility
) -> BlockedDestination:
    city, name = found.destination, city_name(world, found.destination)
    over = None
    if any(b.code == "BUDGET_GROUP" for b in found.blockers):
        over = found.min_cost_ils - scenario.group_budget_ils
    return BlockedDestination(
        name=name,
        reasons_he=[
            re.sub(rf"(?<!\w){re.escape(city)}(?!\w)", lambda _: name, b.message_he)
            for b in found.blockers
        ],
        min_cost_ils=found.min_cost_ils,
        over_group_budget_ils=over,
    )


def describe_alternatives(
    world: WorldRepository, scenario: Scenario, chosen: list[tuple[set[str], PlanDraft]]
) -> list[NarrativeAlternative]:
    """The validated alternatives in names and money, all of it computed by code."""
    names = {t.id: t.name for t in scenario.travelers}
    described = []
    for number, (relax, draft) in enumerate(chosen, start=1):
        money = compute_budget(world, scenario, draft, relax)
        minimum = quiet = None
        if "budget" in relax:
            [found] = [
                f
                for f in preflight_check(world, scenario, relax, draft.traveler_ids)
                if f.destination == draft.destination
            ]
            minimum, quiet = found.min_cost_ils, found.min_cost_quiet_ils
        described.append(
            NarrativeAlternative(
                number=number,
                relaxes=sorted(relax),
                destination_name=city_name(world, draft.destination),
                not_travelling=[n for i, n in names.items() if i not in draft.traveler_ids],
                total_ils=money.total,
                group_excess_ils=max(-money.remaining_group_ils, 0) or None,
                personal_excess_ils={
                    names[i]: -left
                    for i, left in money.remaining_per_traveler_ils.items()
                    if left is not None and left < 0
                },
                min_cost_ils=minimum,
                min_cost_quiet_ils=quiet,
            )
        )
    return described


def build_narrative_input(
    world: WorldRepository,
    scenario: Scenario,
    preflight: list[DestinationFeasibility],
    chosen: list[tuple[set[str], PlanDraft]],
) -> NarrativeInput:
    return NarrativeInput(
        organizer_name=organizer_name(scenario),
        group_budget_ils=scenario.group_budget_ils,
        blocked=[describe_blocked(world, scenario, f) for f in preflight if not f.feasible],
        alternatives=describe_alternatives(world, scenario, chosen),
    )


def _rename(message: str, one: Traveler, everyone: list[Traveler]) -> str:
    """The message of one finding, said about everyone in its group."""
    names = ", ".join(t.name for t in everyone)
    ids = ", ".join(t.id for t in everyone)
    message = re.sub(
        rf"(?<![א-ת])(ל?){re.escape(one.name)}(?![א-ת])", lambda m: m[1] + names, message
    )
    return re.sub(rf"(?<!\w){re.escape(one.id)}(?!\w)", lambda _: ids, message)


def group_findings(findings: list[ViolationDetail], scenario: Scenario) -> list[FindingLine]:
    """One line per cause, HARD_VETO first. Warnings are not something to revise."""
    order = {t.id: n for n, t in enumerate(scenario.travelers)}
    people = {t.id: t for t in scenario.travelers}
    groups: dict[tuple, list[ViolationDetail]] = {}
    for finding in findings:
        if finding.severity == "WARNING":
            continue
        ids = tuple(sorted(i for i in finding.offending_ids if i not in people))
        key = (finding.severity, finding.code, tuple(sorted(finding.dates)), ids)
        groups.setdefault(key, []).append(finding)

    lines = []
    for (severity, code, dates, ids), members in groups.items():
        who = sorted({i for f in members for i in f.offending_ids if i in people}, key=order.get)
        everyone = [people[i] for i in who]
        messages = []
        for finding in members:
            message = finding.message_he
            mine = [people[i] for i in finding.offending_ids if i in people]
            if len(mine) == 1:
                message = _rename(message, mine[0], everyone)
            messages.append(message)
        lines.append(
            FindingLine(
                severity=severity,
                code=code,
                dates=list(dates),
                ids=list(ids),
                traveler_ids=who,
                message_he="; ".join(dict.fromkeys(messages)),
            )
        )
    return sorted(lines, key=lambda line: line.severity != "HARD_VETO")

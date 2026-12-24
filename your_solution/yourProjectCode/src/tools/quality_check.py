"""Quality notes and warnings (SPEC §6). Hard rules stay in compliance_check and budget_calc."""

from __future__ import annotations

from datetime import date, timedelta

from src.models import ComplianceReport, PlanDraft, Scenario, Traveler, ViolationDetail
from src.tools.budget_calc import compute_budget
from src.tools.compliance_check import (
    WISH_NATURE,
    WISH_NIGHTLIFE,
    WISH_QUIET,
    validate_compliance,
)
from src.tools.eligibility import breaks_diet, opening_hours, too_many_steps
from src.tools.preflight import can_afford, preflight_check
from src.world import WorldRepository

DOW = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ACTIVITY_WISHES = {WISH_NATURE: "nature", WISH_NIGHTLIFE: "nightlife"}


def _tmin(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def _opening(activity: dict, weekday: str) -> tuple[int, int]:
    start, end = opening_hours(activity, weekday)
    return _tmin(start), _tmin(end)


def _fits(activity: dict, weekday: str, low: int, high: int, busy: list[tuple[int, int]]) -> bool:
    """Is there a free slot of duration_min inside opening hours and [low, high]?"""
    opens, closes = _opening(activity, weekday)
    cursor, limit = max(opens, low), min(closes, high)
    for busy_start, busy_end in sorted(busy):
        if busy_start - cursor >= activity["duration_min"] and cursor < limit:
            if cursor + activity["duration_min"] <= limit:
                return True
        cursor = max(cursor, busy_end)
    return cursor + activity["duration_min"] <= limit


class _Trip:
    def __init__(
        self, world: WorldRepository, scenario: Scenario, draft: PlanDraft, relax: set[str]
    ) -> None:
        self.world, self.scenario, self.draft, self.relax = world, scenario, draft, relax
        self.start = date.fromisoformat(scenario.trip.start_date)
        self.end = date.fromisoformat(scenario.trip.end_date)
        self.nights = (self.end - self.start).days
        self.dates = [self.start + timedelta(days=n) for n in range(self.nights + 1)]
        self.dest = draft.destination
        self.rules = world.rules["destinations"][self.dest]
        self.items: dict[str, list] = {}
        for day in draft.days:
            self.items.setdefault(day.date, []).extend(day.items)
        self.windows = validate_compliance(world, scenario, draft, relax).traveler_windows
        self.budget = compute_budget(world, scenario, draft, relax)
        feasibility = preflight_check(world, scenario, relax, draft.traveler_ids)
        self.min_group_cost = next(
            (f.min_cost_ils or 0 for f in feasibility if f.destination == self.dest), 0
        )

    def mine(self, traveler_id: str, day: date) -> list:
        return [i for i in self.items.get(day.isoformat(), []) if traveler_id in i.traveler_ids]

    def has_alternative(
        self, traveler: Traveler, day: date, current=None, ignore_budget: bool = False
    ) -> bool:
        """SPEC §6 "suitable alternative" for one slot (current=None means an empty day)."""
        used = {
            i.activity_id for d in self.dates for i in self.mine(traveler.id, d)
        }
        old = self.world.activities_by_id[current.activity_id] if current else None
        table = set(current.traveler_ids) if current else set()
        table.add(traveler.id)
        diners = [t for t in self.scenario.travelers if t.id in table]
        busy = [
            (_tmin(i.start), _tmin(i.end))
            for i in self.mine(traveler.id, day)
            if i is not current
        ]
        window = self.windows.get(traveler.id)
        low = window.start_date_earliest_min if window and day == self.start else 0
        high = window.end_date_latest_min if window and day == self.end else 24 * 60
        weekday = DOW[day.weekday()]
        for activity in self.world.activities_by_city[self.dest]:
            food = activity["category"] == "food"
            if activity["id"] in used or weekday not in activity["days"]:
                continue
            if old and food != (old["category"] == "food"):
                continue
            if too_many_steps(activity, traveler):
                continue
            if any(breaks_diet(activity, t) for t in diners):
                continue
            if activity["category"] == "nightlife" and WISH_QUIET in traveler.wishes:
                continue
            extra = activity["price_pp"] - (old["price_pp"] if old else 0)
            # A shared meal moves as one table, so everyone at it pays the difference.
            payers = table if food else {traveler.id}
            left = self.budget.remaining_per_traveler_ils
            if not ignore_budget and "budget" not in self.relax and (
                extra * len(payers) > self.budget.remaining_group_ils
                or any(left.get(p) is not None and extra > left[p] for p in payers)
            ):
                continue
            if _fits(activity, weekday, low, high, busy):
                return True
        return False

    # --- proof that a wish cannot be met, using lower bounds only ---

    def _affordable(self, traveler: Traveler, hotel_share: int, extra: int) -> bool:
        if "budget" in self.relax:
            return True
        fares = [
            min(
                (
                    t["price_pp"]
                    for t in self.world.transport_by_city[self.dest]
                    if t["direction"] == direction
                ),
                default=0,
            )
            for direction in ("outbound", "return")
        ]
        documents = sum(
            self.world.rules["documents"][d]["fee_pp_ils"] for d in self.rules["documents"]
        )
        local = self.rules["local_transport_pp_per_day"] * (self.nights + 1)
        personal = sum(fares) + documents + local + hotel_share + extra
        cap = traveler.personal_budget_ils
        if cap is not None and personal > cap:
            return False
        return self.min_group_cost + extra <= self.scenario.group_budget_ils

    def _hotels(self, traveler: Traveler) -> list[dict]:
        return [
            h
            for h in self.world.hotels_by_city[self.dest]
            if not too_many_steps(h, traveler)
        ]

    def _cheapest_share(self, hotels: list[dict]) -> int:
        return min(
            (
                min(h["room_price_per_night"]["single"], h["room_price_per_night"]["double"] // 2)
                * self.nights
                for h in hotels
            ),
            default=0,
        )

    def activity_wish_possible(self, traveler: Traveler, category: str) -> bool:
        share = self._cheapest_share(self._hotels(traveler))
        transfer = self.rules["transfer_min"]
        for day in self.dates:
            weekday = DOW[day.weekday()]
            low, high = 0, 24 * 60
            legs = [
                t for t in self.world.transport_by_city[self.dest] if weekday in t["days"]
            ]
            if day == self.start:
                low = min(
                    (_tmin(t["arrive"]) + transfer for t in legs if t["direction"] == "outbound"),
                    default=24 * 60,
                )
            if day == self.end:
                timing = self.world.rules["timing"]
                high = max(
                    (
                        _tmin(t["depart"])
                        - timing[
                            "flight_checkin_buffer_min" if t["mode"] == "flight" else "bus_buffer_min"
                        ]
                        - transfer
                        for t in legs
                        if t["direction"] == "return"
                    ),
                    default=0,
                )
            for activity in self.world.activities_by_city[self.dest]:
                if (
                    activity["category"] == category
                    and weekday in activity["days"]
                    and not too_many_steps(activity, traveler)
                    and self._affordable(traveler, share, activity["price_pp"])
                    and _fits(activity, weekday, low, high, [])
                ):
                    return True
        return False

    def quiet_hotel_possible(self, traveler: Traveler) -> bool:
        def allowed(hotel: dict, person: Traveler) -> bool:
            return not too_many_steps(hotel, person) and (person.id != traveler.id or hotel["quiet"])

        if "budget" in self.relax:
            return any(allowed(h, traveler) for h in self.world.hotels_by_city[self.dest])
        return can_afford(
            self.world, self.scenario, self.dest, self.draft.traveler_ids, allowed
        )


def check_quality(
    world: WorldRepository,
    scenario: Scenario,
    draft: PlanDraft,
    relax: set[str] | None = None,
) -> tuple[list[ViolationDetail], list[ViolationDetail]]:
    """Returns (QUALITY_REVISE notes, WARNINGs). Meant for drafts with no HARD_VETO."""
    trip = _Trip(world, scenario, draft, relax or set())
    notes: list[ViolationDetail] = []
    warnings: list[ViolationDetail] = []

    def add(
        code: str,
        message: str,
        ids: list[str],
        dates: list[str],
        target: str = "itinerary",
        level: str = "QUALITY_REVISE",
    ) -> None:
        finding = ViolationDetail(
            code=code,
            severity=level,
            target_agent=target,
            message_he=message,
            offending_ids=ids,
            dates=dates,
        )
        (notes if level == "QUALITY_REVISE" else warnings).append(finding)

    for traveler in scenario.travelers:
        tid, name = traveler.id, traveler.name
        if tid not in draft.traveler_ids:
            continue
        earlier: set[str] = set()
        repeated: set[str] = set()  # reported once: the note already lists every date
        done: list[dict] = []
        days_with: dict[str, list[str]] = {}
        for day in trip.dates:
            for aid in {i.activity_id for i in trip.mine(tid, day)}:
                days_with.setdefault(aid, []).append(day.isoformat())
        for day in trip.dates:
            on_day = [day.isoformat()]
            items = sorted(trip.mine(tid, day), key=lambda i: i.start)
            if not items and trip.start < day < trip.end:
                ids = [tid, day.isoformat()]
                if trip.has_alternative(traveler, day):
                    add("EMPTY_DAY", f"ל{name} אין פעילות ביום אמצע", ids, on_day)
                elif trip.has_alternative(traveler, day, ignore_budget=True):
                    message = f"ל{name} אין פעילות ביום אמצע, כי לא נשאר תקציב לפעילות מתאימה"
                    add("EMPTY_DAY", message, ids, on_day, level="WARNING")
            today: set[str] = set()
            duplicated: set[str] = set()  # reported once per day
            for item in items:
                aid = item.activity_id
                activity = world.activities_by_id[aid]
                done.append(activity)
                if aid in today:
                    if aid not in duplicated and trip.has_alternative(traveler, day, item):
                        duplicated.add(aid)
                        add("DUPLICATE_SAME_DAY", f"{name}: אותה פעילות פעמיים ביום", [tid, aid], on_day)
                elif aid in earlier - repeated and trip.has_alternative(traveler, day, item):
                    repeated.add(aid)
                    message = f"{name}: פעילות שחוזרת אף שיש חלופה"
                    add("REPEAT_ACTIVITY", message, [tid, aid], days_with[aid])
                if activity["category"] == "nightlife" and WISH_QUIET in traveler.wishes:
                    message = f"{name} ביקש/ה שקט ומשובץ/ת לבילוי לילה"
                    add("QUIET_NIGHTLIFE", message, [tid, aid], on_day)
                today.add(aid)
            earlier |= today

        for wish, category in ACTIVITY_WISHES.items():
            if wish in traveler.wishes and all(a["category"] != category for a in done):
                possible = trip.activity_wish_possible(traveler, category)
                add(
                    "SOFT_WISH",
                    f"הרצון '{wish}' של {name} לא מולא",
                    [tid, category],
                    [],
                    level="QUALITY_REVISE" if possible else "WARNING",
                )
        if WISH_QUIET in traveler.wishes:
            noisy = [
                booking.hotel_id
                for booking in draft.lodging
                if any(tid in room.traveler_ids for room in booking.rooms)
                and not world.hotels_by_id[booking.hotel_id]["quiet"]
            ]
            if noisy:
                add(
                    "SOFT_WISH",
                    f"{name} ביקש/ה שקט והמלון אינו שקט",
                    [tid, noisy[0]],
                    [],
                    target="budget",
                    level="QUALITY_REVISE" if trip.quiet_hotel_possible(traveler) else "WARNING",
                )
    return notes, warnings


# After these the quality checks would crash or mislead (SPEC §6).
BLOCKS_QUALITY = {"DESTINATION", "GROUNDING", "BUDGET_GROUP", "BUDGET_PERSONAL"}


def _is_readable(draft: PlanDraft) -> bool:
    """Can every date and time in the draft be parsed?"""
    try:
        for booking in draft.transport:
            date.fromisoformat(booking.date)
        for booking in draft.lodging:
            date.fromisoformat(booking.check_in), date.fromisoformat(booking.check_out)
        for day in draft.days:
            date.fromisoformat(day.date)
            for item in day.items:
                _tmin(item.start), _tmin(item.end)
    except ValueError:
        return False
    return True


def review_draft(
    world: WorldRepository,
    scenario: Scenario,
    draft: PlanDraft,
    relax: set[str] | None = None,
) -> ComplianceReport:
    """All code checks on one draft, so every issue surfaces together."""
    report = validate_compliance(world, scenario, draft, relax)
    hard = [*report.hard_violations, *compute_budget(world, scenario, draft, relax).violations]
    notes, warnings = [], []
    if _is_readable(draft) and not any(v.code in BLOCKS_QUALITY for v in hard):
        notes, warnings = check_quality(world, scenario, draft, relax)
    return report.model_copy(
        update={"hard_violations": hard, "quality_notes": notes, "soft_warnings": warnings}
    )

"""Deterministic hard-rule validator (HARD_VETO). Wishes live in quality_check."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from functools import partial

from src.models import (
    ComplianceReport,
    PlanDraft,
    Scenario,
    TimeWindow,
    ViolationDetail,
)
from src.tools.eligibility import breaks_diet, opening_hours, too_many_steps
from src.world import WorldRepository

DOW = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WISH_NATURE = "טבע"
WISH_NIGHTLIFE = "חיי לילה"
WISH_QUIET = "שקט"


def _d(value: str) -> date:
    return date.fromisoformat(value)


def _dow(value: date) -> str:
    return DOW[value.weekday()]


def _tmin(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def add_months(value: date, months: int) -> date:
    year, month = divmod(value.month - 1 + months, 12)
    year += value.year
    month += 1
    return date(year, month, min(value.day, calendar.monthrange(year, month)[1]))


def _violation(
    code: str,
    message: str,
    offending: list[str],
    target: str,
    severity: str = "HARD_VETO",
    dates: list[str] | None = None,
) -> ViolationDetail:
    return ViolationDetail(
        code=code,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        target_agent=target,  # type: ignore[arg-type]
        message_he=message,
        offending_ids=offending,
        dates=dates or [],
    )


def validate_compliance(
    world: WorldRepository,
    scenario: Scenario,
    draft: PlanDraft,
    relax: set[str] | None = None,
) -> ComplianceReport:
    relax = relax or set()
    hard: list[ViolationDetail] = []
    start = _d(scenario.trip.start_date)
    end = _d(scenario.trip.end_date)
    nights = (end - start).days
    travelers = {traveler.id: traveler for traveler in scenario.travelers}
    ids = [tid for tid in draft.traveler_ids if tid in travelers]
    unknown_plan_ids = [tid for tid in draft.traveler_ids if tid not in travelers]
    for tid in unknown_plan_ids:
        hard.append(_violation("GROUNDING", f"מטייל לא מוכר: {tid}", [tid], "budget"))
    repeated = sorted({tid for tid in ids if ids.count(tid) > 1})
    if repeated:
        hard.append(_violation("GROUNDING", "מטייל מופיע פעמיים ברשימת המטיילים", repeated, "budget"))
    if not ids:
        # validate.py reads an empty list as "everyone", so no relaxation makes this valid.
        hard.append(_violation("EVERYONE_TRAVELS", "אין אף מטייל בתוכנית", [], "budget"))

    def not_travelling(tid: str, where: str, target: str = "budget") -> None:
        hard.append(
            _violation("GROUNDING", f"{tid} מופיע ב{where} אך אינו ברשימת הנוסעים", [tid], target)
        )

    dest_code = draft.destination
    dest = world.rules["destinations"].get(dest_code)
    if dest is None or dest_code not in scenario.destinations_allowed:
        hard.append(
            _violation("DESTINATION", f"היעד {dest_code} אינו מותר בתרחיש", [dest_code], "budget")
        )
        return ComplianceReport(hard_violations=hard, traveler_windows={})

    if scenario.abroad_only and not dest["abroad"] and "abroad_only" not in relax:
        hard.append(_violation("ABROAD_ONLY", "היעד חייב להיות בחוץ לארץ", [dest_code], "budget"))

    missing = [traveler.id for traveler in scenario.travelers if traveler.id not in ids]
    if missing and "everyone_travels" not in relax:
        hard.append(
            _violation("EVERYONE_TRAVELS", "לא כל המטיילים נמצאים בתוכנית", missing, "budget")
        )

    passport_rule = dest.get("passport")
    if passport_rule and "passport" not in relax:
        for tid in ids:
            traveler = travelers[tid]
            expires = _d(traveler.passport_expires)
            if passport_rule["type"] == "schengen":
                need = add_months(end, int(passport_rule["min_validity_months_after_departure"]))
                if expires < need:
                    hard.append(
                        _violation(
                            "PASSPORT",
                            f"הדרכון של {traveler.name} אינו בתוקף הנדרש",
                            [tid],
                            "budget",
                        )
                    )
            elif passport_rule["type"] == "valid_through_stay" and expires < end:
                hard.append(
                    _violation(
                        "PASSPORT",
                        f"הדרכון של {traveler.name} פג לפני סוף הטיול",
                        [tid],
                        "budget",
                    )
                )

    docs: dict[str, set[str]] = {}
    for booking in draft.documents:
        if booking.doc_id not in world.rules["documents"]:
            hard.append(
                _violation("DOCUMENTS", f"מסמך לא קיים: {booking.doc_id}", [booking.doc_id], "budget")
            )
            continue
        docs.setdefault(booking.doc_id, set()).update(booking.traveler_ids)
        for tid in booking.traveler_ids:
            if tid not in travelers:
                hard.append(_violation("GROUNDING", f"מטייל לא מוכר במסמך: {tid}", [tid], "budget"))
            elif tid not in ids:
                not_travelling(tid, "מסמך")
    for need in dest["documents"]:
        have = docs.get(need, set())
        lack = [tid for tid in ids if tid not in have]
        if lack:
            hard.append(
                _violation("DOCUMENTS", f"חסר מסמך {need}", lack, "budget")
            )

    arrive: dict[str, int] = {}
    depart: dict[str, int] = {}
    seen: dict[tuple[str, str], list[str]] = {}
    windows: dict[str, TimeWindow] = {}
    for booking in draft.transport:
        item = world.transport_by_id.get(booking.transport_id)
        if item is None:
            hard.append(
                _violation("GROUNDING", f"תחבורה לא קיימת: {booking.transport_id}", [booking.transport_id], "budget")
            )
            continue
        if item["city"] != dest_code:
            hard.append(
                _violation("GROUNDING", f"{item['id']} שייך ליעד אחר", [item["id"]], "budget")
            )
            continue
        try:
            booked = _d(booking.date)
        except ValueError:
            hard.append(_violation("TRANSPORT", f"תאריך לא תקין ב-{item['id']}", [item["id"]], "budget"))
            continue
        if _dow(booked) not in item["days"]:
            hard.append(
                _violation(
                    "TRANSPORT",
                    f"{item['id']} לא פועל בתאריך {booking.date}",
                    [item["id"]],
                    "budget",
                    dates=[booking.date],
                )
            )
        want = start if item["direction"] == "outbound" else end
        if booked != want:
            hard.append(
                _violation(
                    "TRANSPORT",
                    f"{item['id']} צריך להיות ב-{want.isoformat()}",
                    [item["id"]],
                    "budget",
                    dates=[booking.date],
                )
            )
        for tid in booking.traveler_ids:
            if tid not in travelers:
                hard.append(_violation("GROUNDING", f"מטייל לא מוכר בתחבורה: {tid}", [tid], "budget"))
                continue
            if tid not in ids:
                not_travelling(tid, "תחבורה")
                continue
            seen.setdefault((tid, item["direction"]), []).append(item["id"])
            if item["direction"] == "outbound":
                arrive[tid] = _tmin(item["arrive"]) + int(dest["transfer_min"])
            else:
                buf = (
                    int(world.rules["timing"]["flight_checkin_buffer_min"])
                    if item["mode"] == "flight"
                    else int(world.rules["timing"]["bus_buffer_min"])
                )
                depart[tid] = _tmin(item["depart"]) - buf - int(dest["transfer_min"])
    for tid in ids:
        for direction, travel_day in (("outbound", start), ("return", end)):
            count = len(seen.get((tid, direction), []))
            if count != 1:
                hard.append(
                    _violation(
                        "TRANSPORT",
                        f"למטייל {tid} יש {count} כרטיסי {direction}",
                        [tid],
                        "budget",
                        dates=[travel_day.isoformat()],
                    )
                )
        windows[tid] = TimeWindow(
            start_date_earliest_min=arrive.get(tid, 0),
            end_date_latest_min=depart.get(tid, 24 * 60),
        )

    beds: dict[tuple[str, date], list[str]] = {}
    for booking in draft.lodging:
        hotel = world.hotels_by_id.get(booking.hotel_id)
        if hotel is None:
            hard.append(
                _violation("GROUNDING", f"מלון לא קיים: {booking.hotel_id}", [booking.hotel_id], "budget")
            )
            continue
        if hotel["city"] != dest_code:
            hard.append(
                _violation("GROUNDING", f"{hotel['id']} נמצא ביעד אחר", [hotel["id"]], "budget")
            )
            continue
        try:
            check_in, check_out = _d(booking.check_in), _d(booking.check_out)
        except ValueError:
            hard.append(_violation("LODGING", f"תאריכים לא תקינים ב-{hotel['id']}", [hotel["id"]], "budget"))
            continue
        stay_nights = (check_out - check_in).days
        if stay_nights <= 0:
            hard.append(
                _violation("LODGING", f"check_out חייב להיות אחרי check_in ב-{hotel['id']}", [hotel["id"]], "budget")
            )
            continue
        if check_in < start or check_out > end:
            hard.append(
                _violation("LODGING", f"תאריכי לינה מחוץ לטיול ב-{hotel['id']}", [hotel["id"]], "budget")
            )
        for room in booking.rooms:
            room_type = room.room_type
            if room_type not in hotel["room_price_per_night"]:
                hard.append(
                    _violation(
                        "LODGING",
                        f"סוג חדר לא קיים ב-{hotel['id']}: {room_type}",
                        [hotel["id"], str(room_type)],
                        "budget",
                    )
                )
                continue
            capacity = int(world.rules["room_types"].get(room_type, 0))
            if len(room.traveler_ids) > capacity:
                hard.append(
                    _violation(
                        "LODGING",
                        f"חריגה מתפוסת חדר {room_type} ב-{hotel['id']}",
                        [hotel["id"]],
                        "budget",
                    )
                )
            if not room.traveler_ids:
                hard.append(_violation("LODGING", f"חדר ריק ב-{hotel['id']}", [hotel["id"]], "budget"))
            for tid in room.traveler_ids:
                if tid not in travelers:
                    hard.append(_violation("GROUNDING", f"מטייל לא מוכר בלינה: {tid}", [tid], "budget"))
                    continue
                if tid not in ids:
                    not_travelling(tid, "לינה")
                    continue
                traveler = travelers[tid]
                if too_many_steps(hotel, traveler):
                    hard.append(
                        _violation(
                            "STEPS",
                            f"{traveler.name} לא יכול לעלות {hotel['steps']} מדרגות ב-{hotel['id']}",
                            [tid, hotel["id"]],
                            "budget",
                        )
                    )
                for offset in range(stay_nights):
                    night = check_in + timedelta(days=offset)
                    beds.setdefault((tid, night), []).append(hotel["id"])
    for tid in ids:
        for offset in range(nights):
            night = start + timedelta(days=offset)
            count = len(beds.get((tid, night), []))
            if count != 1:
                hard.append(
                    _violation(
                        "LODGING",
                        f"למטייל {tid} יש {count} מיטות בלילה של {night.isoformat()}",
                        [tid],
                        "budget",
                        dates=[night.isoformat()],
                    )
                )

    busy: dict[tuple[str, date], list[tuple[int, int, str]]] = {}
    for day in draft.days:
        try:
            day_date = _d(day.date)
        except ValueError:
            hard.append(_violation("TIMING", "תאריך פעילות לא תקין", [day.date], "itinerary"))
            continue
        on_day = partial(_violation, dates=[day.date])
        if not (start <= day_date <= end):
            hard.append(
                on_day("TIMING", f"{day.date} מחוץ לטיול", [day.date], "itinerary")
            )
        weekday = _dow(day_date)
        for item in day.items:
            activity = world.activities_by_id.get(item.activity_id)
            if activity is None:
                hard.append(
                    on_day("GROUNDING", f"פעילות לא קיימת: {item.activity_id}", [item.activity_id], "itinerary")
                )
                continue
            if activity["city"] != dest_code:
                hard.append(
                    on_day("GROUNDING", f"{activity['id']} נמצאת ביעד אחר", [activity["id"]], "itinerary")
                )
                continue
            if weekday not in activity["days"]:
                hard.append(
                    on_day(
                        "ACTIVITY_CLOSED",
                        f"{activity['id']} סגורה ביום {weekday}",
                        [activity["id"]],
                        "itinerary",
                    )
                )
                continue
            open_at, close_at = opening_hours(activity, weekday)
            try:
                start_min, end_min = _tmin(item.start), _tmin(item.end)
            except ValueError:
                hard.append(
                    on_day("ACTIVITY_HOURS", f"שעות לא תקינות ב-{activity['id']}", [activity["id"]], "itinerary")
                )
                continue
            if start_min < _tmin(open_at) or end_min > _tmin(close_at):
                hard.append(
                    on_day(
                        "ACTIVITY_HOURS",
                        f"{activity['id']} פתוחה {open_at}-{close_at}",
                        [activity["id"]],
                        "itinerary",
                    )
                )
            if end_min - start_min < int(activity["duration_min"]):
                hard.append(
                    on_day(
                        "ACTIVITY_DURATION",
                        f"{activity['id']} דורשת לפחות {activity['duration_min']} דקות",
                        [activity["id"]],
                        "itinerary",
                    )
                )
            if not item.traveler_ids:
                hard.append(
                    on_day("GROUNDING", f"{activity['id']} בלי משתתפים", [activity["id"]], "itinerary")
                )
            for tid in item.traveler_ids:
                if tid not in travelers or tid not in ids:
                    hard.append(
                        on_day("GROUNDING", f"מטייל לא מוכר בפעילות: {tid}", [tid], "itinerary")
                    )
                    continue
                traveler = travelers[tid]
                if too_many_steps(activity, traveler):
                    hard.append(
                        on_day(
                            "STEPS",
                            f"{traveler.name} לא יכול לעלות {activity['steps']} מדרגות ב-{activity['id']}",
                            [tid, activity["id"]],
                            "itinerary",
                        )
                    )
                if breaks_diet(activity, traveler):
                    hard.append(
                        on_day(
                            "DIETARY",
                            f"{traveler.name} צמחוני ו-{activity['id']} לא מתאימה",
                            [tid, activity["id"]],
                            "itinerary",
                        )
                    )
                if day_date == start and tid in arrive and start_min < arrive[tid]:
                    hard.append(
                        on_day(
                            "TIMING",
                            f"{traveler.name} מגיע רק אחרי תחילת {activity['id']}",
                            [tid, activity["id"]],
                            "itinerary",
                        )
                    )
                if day_date == end and tid in depart and end_min > depart[tid]:
                    hard.append(
                        on_day(
                            "TIMING",
                            f"{traveler.name} צריך לצאת לפני סוף {activity['id']}",
                            [tid, activity["id"]],
                            "itinerary",
                        )
                    )
                for busy_start, busy_end, busy_id in busy.get((tid, day_date), []):
                    if start_min < busy_end and busy_start < end_min:
                        hard.append(
                            on_day(
                                "OVERLAP",
                                f"{traveler.name} בשתי פעילויות באותו זמן",
                                [tid, busy_id, activity["id"]],
                                "itinerary",
                            )
                        )
                busy.setdefault((tid, day_date), []).append((start_min, end_min, activity["id"]))

    return ComplianceReport(
        hard_violations=hard,
        traveler_windows=windows,
    )

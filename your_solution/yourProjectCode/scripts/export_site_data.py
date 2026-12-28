"""Builds web/data/site_data.json for the control room site (SPEC §8).

Reads the submitted files and `demo_cache/`, and reuses `src/`; changes none. No key, no network.
Run from any directory: python scripts/export_site_data.py
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from collections.abc import Callable
from datetime import date, timedelta
from itertools import zip_longest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from src.cache import ResponseCache  # noqa: E402
from src.config import DEFAULT_MODEL, AppConfig  # noqa: E402
from src.errors import TripQuestError  # noqa: E402
from src.llm_client import LLMClient  # noqa: E402
from src.models import (  # noqa: E402
    ActivityItem,
    ComplianceReport,
    DestinationFeasibility,
    PlanDraft,
    Scenario,
    Traveler,
)
from src.orchestrator.narrative import with_blocked_facts  # noqa: E402
from src.orchestrator.trace import AGENT_HE, RELAXED_HE, describe_veto  # noqa: E402
from src.orchestrator.travel_agent import _Run  # noqa: E402
from src.tools.agent_inputs import describe_blocked, group_findings  # noqa: E402
from src.tools.budget_calc import compute_budget  # noqa: E402
from src.tools.compliance_check import WISH_QUIET, validate_compliance  # noqa: E402
from src.tools.eligibility import breaks_diet, too_many_steps  # noqa: E402
from src.tools.preflight import preflight_check  # noqa: E402
from src.world import WorldRepository, load_scenario  # noqa: E402

SOLUTION = PROJECT.parent
SCENARIOS = SOLUTION.parent / "instructions_and_data" / "scenarios"
OUTPUTS = SOLUTION / "outputs"
STAGE1 = SOLUTION / "stage1-single-agent"
ROLES = SOLUTION / "stage2-team-design" / "roles.md"
DEMO_CACHE = PROJECT / "demo_cache"
TRAVEL_AGENT = SOLUTION / "stage4-travel-agent" / "travel-agent.md"
WEB = PROJECT / "web"
TARGET = WEB / "data" / "site_data.json"

AGENT_KINDS = {
    "travel_agent": "code_llm_narrative",
    "budget": "llm_code",
    "itinerary": "llm_code",
    "compliance": "code",
}
MODEL_LABEL = "נימוק המודל:"
QUESTION_LABEL = "שאלה למארגנ/ת:"
RETURN_LABEL = "מחזיר לתיקון."
CANDIDATE = re.compile(r"מועמד לחלופה, משחרר (.+?): ")
GAPS_HEADING = "## מגבלות ופערים שמצאנו בקריאה"
MIN_FREE_MINUTES = 120
FREE_TIME_NOTE = (
    "זמן חופשי: שעתיים ומעלה בלי פעילות לאף אחד, בין פעילויות או אחרי האחרונה. "
    "ארוחות שלא מופיעות בלוח לא תוכננו ולא תומחרו. ארוחות הבוקר כלולות במחיר המלון."
)
IMAGE_FIELDS = (
    "file", "alt_he", "author", "license", "license_url", "source_url", "changes_he",
)
IMAGE_LIMIT = 250_000  # bytes
PLAN_KEYS = (
    "destination", "traveler_ids", "transport", "lodging", "days", "documents", "tradeoffs",
)
CATALOG_FIELDS = {
    "destinations": ("name",),
    "transport": ("name", "depart", "arrive", "price_pp"),
    "hotels": ("name", "stars", "steps", "elevator", "quiet", "notes"),
    "activities": ("name", "category", "price_pp", "steps", "notes"),
    "documents": ("name", "fee_pp_ils"),
}


class ExportError(Exception):
    """A source does not say what the site needs, so nothing is written."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise ExportError(message)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def read_json(path: Path):
    return json.loads(read_text(path))


def plain(markdown: str) -> str:
    """The text without links, bold and code marks."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", markdown)
    return text.replace("**", "").replace("`", "").strip()


# --- agents ---


def export_agents() -> list[dict]:
    """Name and role as in the table of roles.md."""
    rows = re.findall(r"^\| \*\*(.+?)\*\* \(`(\w+)`\) \| (.+?) \|", read_text(ROLES), re.M)
    require([row[1] for row in rows] == list(AGENT_KINDS), "roles.md: unexpected agents")
    return [
        {"id": agent, "name_he": name, "role_he": plain(role), "kind": AGENT_KINDS[agent]}
        for name, agent, role in rows
    ]


# --- trace ---


def split_summary(event: dict) -> list[dict]:
    """The summary by author, without losing a character."""
    if event["agent"] in AGENT_HE:
        label, kind = MODEL_LABEL, "model"
    elif event["action"] == "escalate":
        label, kind = QUESTION_LABEL, "mixed"
    else:
        return [{"kind": "code", "text": event["summary"]}]
    before, found, after = event["summary"].partition(label)
    require(found and after, f"trace step {event['step']}: no '{label}'")
    return [{"kind": "code", "text": before + found}, {"kind": kind, "text": after}]


def target_agents(event: dict) -> list[str]:
    if event["agent"] != "travel_agent" or RETURN_LABEL not in event["summary"]:
        return []
    found = [agent for agent, name in AGENT_HE.items() if f" {name}: " in event["summary"]]
    require(found, f"trace step {event['step']}: a return that names no agent")
    return found


def export_phases(trace: list[dict], plans: list[dict]) -> list[dict]:
    """One phase per event. Only an infeasible run has more than one."""
    if not any(event["action"] == "escalate" for event in trace):
        return [{"kind": "planning", "number": None, "label_he": "תכנון"} for _ in trace]
    phases, number = [], 0
    for event in trace:
        if event["action"] == "escalate":
            phases.append({"kind": "closing", "number": None, "label_he": "פנייה למארגנ/ת"})
            continue
        if event["agent"] == "budget" and event["action"] == "propose":
            number += 1
            require(number <= len(plans), "trace: more alternatives than in the plan")
            named = CANDIDATE.match(event["summary"])
            relaxed = ", ".join(plans[number - 1]["relaxes_he"])
            require(
                named and named[1] == relaxed,
                f"trace step {event['step']}: does not name alternative {number} ({relaxed})",
            )
        phases.append(
            {
                "kind": "alternative",
                "number": number,
                "label_he": f"חלופה {number}, משחררת {relaxed}",
            }
            if number
            else {"kind": "opening", "number": None, "label_he": "בדיקת יעדים"}
        )
    require(number == len(plans), "trace: fewer alternatives than in the plan")
    return phases


def export_trace(trace: list[dict], plans: list[dict]) -> list[dict]:
    return [
        {
            **{key: event[key] for key in ("step", "agent", "action", "round")},
            "phase": phase,
            "target_agents": target_agents(event),
            "segments": split_summary(event),
        }
        for event, phase in zip(trace, export_phases(trace, plans), strict=True)
    ]


# --- plans ---


def to_draft(plan: dict) -> PlanDraft:
    """Tradeoffs are left out: they change no cost and no measure."""
    return PlanDraft(**{key: plan.get(key) or [] for key in PLAN_KEYS if key != "tradeoffs"})


def minutes(clock: str) -> int:
    hours, mins = clock.split(":")
    return int(hours) * 60 + int(mins)


def clock(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def export_free_time(
    world: WorldRepository, scenario: Scenario, draft: PlanDraft, relax: set[str]
) -> list[dict]:
    """Gaps with no activity for anyone, between activities or after the last one of a day."""
    windows = validate_compliance(world, scenario, draft, relax).traveler_windows
    require(windows, f"{scenario.scenario_id}: no traveler windows")
    leave = min(window.end_date_latest_min for window in windows.values())
    evening = max(
        minutes(hours[1])
        for activity in world.activities_by_city[draft.destination]
        for hours in ((activity["open"], activity["close"]), *activity["hours_override"].values())
    )
    found = []
    for day in draft.days:
        items = sorted(day.items, key=lambda item: item.start)
        if not items:
            continue
        last_day = day.date == scenario.trip.end_date
        free_from = minutes(items[0].end)
        gaps = []
        for item in items[1:]:
            gaps.append((free_from, minutes(item.start), clock(minutes(item.start))))
            free_from = max(free_from, minutes(item.end))
        limit = leave if last_day else evening
        gaps.append((free_from, limit, clock(limit) if last_day else None))
        found += [
            {"date": day.date, "start": clock(start), "end": shown}
            for start, end, shown in gaps
            if end - start >= MIN_FREE_MINUTES
        ]
    return found


def absence_reason(
    world: WorldRepository,
    scenario: Scenario,
    draft: PlanDraft,
    relax: set[str],
    day: str,
    item: ActivityItem,
    traveler: Traveler,
) -> dict | None:
    """The first rule that explains it, or None. A computed fact, not what the model meant."""

    def reason(kind: str, text: str) -> dict:
        return {"kind": kind, "text_he": text}

    activity = world.activities_by_id[item.activity_id]
    if too_many_steps(activity, traveler):
        return reason("steps", f"{activity['steps']} מדרגות, המגבלה {traveler.max_steps}")
    if breaks_diet(activity, traveler):
        return reason("diet", "אין אפשרות צמחונית")
    if activity["category"] == "nightlife" and WISH_QUIET in traveler.wishes:
        return reason("quiet", "חיי לילה — ביקש/ה שקט")

    mine = [
        (planned.date, other)
        for planned in draft.days
        for other in planned.items
        if traveler.id in other.traveler_ids
    ]
    for when, other in mine:
        if when == day and minutes(other.start) < minutes(item.end) and (
            minutes(item.start) < minutes(other.end)
        ):
            name = world.activities_by_id[other.activity_id]["name"]
            return reason("parallel", f"באותו זמן: {name}")

    if "budget" not in relax:
        joined = item.model_copy(update={"traveler_ids": [*item.traveler_ids, traveler.id]})
        days = [
            planned.model_copy(
                update={"items": [joined if other is item else other for other in planned.items]}
            )
            for planned in draft.days
        ]
        money = compute_budget(world, scenario, draft.model_copy(update={"days": days}), relax)
        own = money.remaining_per_traveler_ils[traveler.id]
        for left, limit in ((own, "מהתקרה האישית"), (money.remaining_group_ils, "מתקציב הקבוצה")):
            if left is not None and left < 0:
                return reason("budget", f'הצטרפות הייתה חורגת {limit} ב-{-left:,} ש"ח')

    again = [date.fromisoformat(d) for d, other in mine if other.activity_id == item.activity_id]
    if again:
        dates = ", ".join(f"{d.day}.{d.month}" for d in sorted(set(again)))
        return reason("other_day", f"משתתפ/ת בפעילות הזאת ב-{dates}")
    return None


def export_absences(
    world: WorldRepository, scenario: Scenario, draft: PlanDraft, relax: set[str]
) -> list[dict]:
    """Every traveler of the plan who is not in an activity of the plan."""
    return [
        {
            "date": day.date,
            "activity_id": item.activity_id,
            "start": item.start,
            "traveler_id": traveler.id,
            "reason": absence_reason(world, scenario, draft, relax, day.date, item, traveler),
        }
        for day in draft.days
        for item in day.items
        for traveler in scenario.travelers
        if traveler.id in draft.traveler_ids and traveler.id not in item.traveler_ids
    ]


def export_money(
    world: WorldRepository, scenario: Scenario, draft: PlanDraft, relax: set[str]
) -> dict:
    money = compute_budget(world, scenario, draft, relax)
    return {
        "total": money.total,
        "remaining_group_ils": money.remaining_group_ils,
        "per_traveler": [
            {
                "traveler_id": t.id,
                "cost_ils": money.per_traveler[t.id],
                "cap_ils": t.personal_budget_ils,
                "remaining_ils": money.remaining_per_traveler_ils[t.id],
            }
            for t in scenario.travelers
            if t.id in money.per_traveler
        ],
    }


def export_plan(world: WorldRepository, scenario: Scenario, plan: dict) -> dict:
    relaxes = plan.get("relaxes", [])
    draft, relax = to_draft(plan), set(relaxes)
    money = compute_budget(world, scenario, draft, relax)
    submitted = plan["budget"]
    require(
        money.total == submitted["total"] and money.by_category == submitted["by_category"],
        f"{scenario.scenario_id}: the submitted budget differs from the calculator",
    )
    return {
        "relaxes": relaxes,
        "relaxes_he": [RELAXED_HE[key] for key in relaxes],
        **{key: plan[key] for key in PLAN_KEYS},
        "free_time": export_free_time(world, scenario, draft, relax),
        "absences": export_absences(world, scenario, draft, relax),
        "budget": {
            "by_category": money.by_category,
            **export_money(world, scenario, draft, relax),
        },
    }


# --- what changed after a veto ---


def no_model(*args, **kwargs) -> str:
    raise RuntimeError("no saved answer in demo_cache for this call")


def replay(
    world: WorldRepository, scenario: Scenario, output: dict, trace: list[dict]
) -> list[dict]:
    """Every draft of the submitted run, from the saved answers. Sends and writes nothing."""
    sid = scenario.scenario_id
    # The settings that the answers were saved with, as in `run --demo`.
    config = AppConfig(gemini_api_key=None, gemini_model=DEFAULT_MODEL, role_models={})
    client = LLMClient(generate_fn=no_model, config=config, cache=ResponseCache(DEMO_CACHE))
    run = _Run(client, world, scenario, saved_only=True)
    try:
        plan = run.plan()
    except TripQuestError as error:
        raise ExportError(f"{sid}: the replay of demo_cache stopped: {error.message}") from error
    require(not run.narrative_problems, f"{sid}: the replay used a template for the narrative")
    require(plan == output, f"{sid}: the replayed plan differs from outputs/")
    require(run.trace.dump() == trace, f"{sid}: the replayed trace differs from outputs/")
    return run.drafts


def export_changes(before: PlanDraft, after: PlanDraft) -> list[dict]:
    """Activities that were removed, added, moved to another time or given other travelers."""

    def slots(draft: PlanDraft) -> dict[tuple[str, str], list[dict]]:
        found: dict[tuple[str, str], list[dict]] = {}
        for day in draft.days:
            for item in sorted(day.items, key=lambda item: item.start):
                slot = item.model_dump(include={"start", "end", "traveler_ids"})
                found.setdefault((day.date, item.activity_id), []).append(slot)
        return found

    def same(old: dict, new: dict) -> bool:
        times = all(old[key] == new[key] for key in ("start", "end"))
        return times and set(old["traveler_ids"]) == set(new["traveler_ids"])

    old_slots, new_slots = slots(before), slots(after)
    changes = []
    for day, activity in {**old_slots, **new_slots}:
        key = (day, activity)
        for old, new in zip_longest(old_slots.get(key, []), new_slots.get(key, [])):
            if old and new and same(old, new):
                continue
            was, now = (slot["traveler_ids"] if old and new else [] for slot in (old, new))
            changes.append({
                "kind": "changed" if old and new else "removed" if old else "added",
                "date": day,
                "activity_id": activity,
                "before": old,
                "after": new,
                "left": [t for t in was if t not in now],
                "joined": [t for t in now if t not in was],
            })
    kinds = ("removed", "changed", "added")
    return sorted(changes, key=lambda c: (
        c["date"], (c["before"] or c["after"])["start"], kinds.index(c["kind"]), c["activity_id"],
    ))


def logistics(draft: PlanDraft) -> tuple:
    return draft.destination, draft.traveler_ids, draft.transport, draft.lodging


def export_revisions(
    world: WorldRepository, scenario: Scenario, plan: dict, drafts: list[dict], vetoes: list[dict]
) -> list[dict]:
    """One entry per rejected draft. `drafts` and `vetoes` (trace events) are of this plan only."""
    sid, relax = scenario.scenario_id, set(plan.get("relaxes", []))
    parsed = [PlanDraft.model_validate(entry["draft"]) for entry in drafts]
    rounds = [entry["round"] for entry in drafts]
    revisions = []
    for event in vetoes:
        where = f"{sid}: the veto in trace step {event['step']}"
        require(rounds.count(event["round"]) == 1, f"{where} has no single draft")
        number = rounds.index(event["round"])
        require(number + 1 < len(drafts), f"{where} has no draft after it")
        before, after = parsed[number], parsed[number + 1]
        report = ComplianceReport.model_validate(drafts[number]["report"])
        lines = group_findings([*report.hard_violations, *report.quality_notes], scenario)
        require(lines and describe_veto(lines) in event["summary"], f"{where} has other reasons")
        revisions.append({
            "veto_step": event["step"],
            "round_before": rounds[number],
            "round_after": rounds[number + 1],
            "reasons": [
                {
                    "severity": line.severity,
                    "code": line.code,
                    "traveler_ids": line.traveler_ids,
                    "text_he": line.message_he,
                }
                for line in lines
            ],
            "before": export_money(world, scenario, before, relax),
            "after": export_money(world, scenario, after, relax),
            "logistics_changed": logistics(before) != logistics(after),
            "changes": export_changes(before, after),
        })
    if revisions:
        submitted = to_draft(plan)
        require(
            after.days == submitted.days
            and logistics(after) == logistics(submitted)
            and revisions[-1]["after"]["total"] == plan["budget"]["total"],
            f"{sid}: the last corrected draft is not the submitted plan",
        )
    return revisions


def blocked_reasons(
    world: WorldRepository, scenario: Scenario, found: DestinationFeasibility
) -> list[str]:
    """One reason per blocker, each with its own numbers."""
    reasons = []
    for blocker in found.blockers:
        alone = found.model_copy(update={"blockers": [blocker]})
        [reason] = describe_blocked(world, scenario, alone).reasons_he
        reasons.append(with_blocked_facts(world, scenario, alone, reason))
    return reasons


def export_catalog(world: WorldRepository, plans: list[dict]) -> dict:
    """Only the items that a submitted plan uses, or that a revision names."""
    named = [c["activity_id"] for p in plans for r in p["revisions"] for c in r["changes"]]
    used = {
        "destinations": [p["destination"] for p in plans],
        "transport": [b["transport_id"] for p in plans for b in p["transport"]],
        "hotels": [b["hotel_id"] for p in plans for b in p["lodging"]],
        "activities": [
            *(i["activity_id"] for p in plans for d in p["days"] for i in d["items"]), *named,
        ],
        "documents": [b["doc_id"] for p in plans for b in p["documents"]],
    }
    tables = {
        "destinations": world.rules["destinations"],
        "transport": world.transport_by_id,
        "hotels": world.hotels_by_id,
        "activities": world.activities_by_id,
        "documents": world.rules["documents"],
    }
    return {
        kind: {
            item_id: {field: tables[kind][item_id][field] for field in CATALOG_FIELDS[kind]}
            for item_id in sorted(set(ids))
        }
        for kind, ids in used.items()
    }


# --- known gaps ---


def export_gaps(steps: dict[str, int]) -> dict[str, list[dict]]:
    """`steps`: the number of trace steps of every scenario."""
    text = read_text(TRAVEL_AGENT)
    require(text.count(GAPS_HEADING) == 1, f"travel-agent.md: no single '{GAPS_HEADING}'")
    lines = re.split(r"^#", text.split(GAPS_HEADING)[1], maxsplit=1, flags=re.M)[0].splitlines()
    names = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, steps))})(?!\w)")
    gaps: dict[str, list[dict]] = {scenario_id: [] for scenario_id in steps}

    rows = [[plain(c) for c in line.strip("| ").split(" | ")] for line in lines if line[:1] == "|"]
    require(len(rows) > 2 and all(len(r) == 3 for r in rows[2:]), "travel-agent.md: no gap table")
    for where, *cells in rows[2:]:
        place = re.fullmatch(r"(\w+), שורה (\d+)", where)
        require(
            place and place[1] in steps and 1 <= int(place[2]) <= steps[place[1]],
            f"travel-agent.md: '{where}' is not a step of a trace",
        )
        written = "\n".join(f"{t}: {c}" for t, c in zip(rows[0][1:], cells, strict=True))
        gaps[place[1]].append({"kind": "trace", "step": int(place[2]), "text_he": written})

    bullets: list[tuple[str, list[str]]] = []
    for line in lines:
        if line.startswith("- "):
            bullets.append((plain(line[2:]), []))
        elif line.startswith("  - "):
            require(bullets, "travel-agent.md: a nested gap with no parent")
            bullets[-1][1].append(plain(line[4:]))
    require(bullets, "travel-agent.md: no gaps of the plans")
    for parent, children in bullets:
        named = [set(names.findall(part)) for part in (parent, *children)]
        everywhere = set().union(*named)
        require(everywhere, f"travel-agent.md: a gap that names no scenario: {parent[:40]}")
        for scenario_id in steps:
            if scenario_id not in everywhere:
                continue
            parts = [parent] + [
                child
                for child, who in zip(children, named[1:], strict=True)
                if scenario_id in who or not who
            ]
            gaps[scenario_id].append({"kind": "plan", "step": None, "text_he": "\n".join(parts)})
    return gaps


# --- Stage 1 against the team ---

Measure = Callable[[WorldRepository, Scenario, PlanDraft, int], int]


def export_images(destinations: set[str], web: Path = WEB) -> dict[str, dict]:
    """The photos of `credits.json`: one for the hero and one for each of these destinations."""
    images = read_json(web / "images" / "credits.json")
    wanted = {"hero"} | destinations
    require(set(images) == wanted, f"credits.json must have exactly {sorted(wanted)}")
    for name, image in images.items():
        require(set(image) == set(IMAGE_FIELDS), f"image {name}: the fields are not {IMAGE_FIELDS}")
        for field, value in image.items():
            require(isinstance(value, str) and value.strip(), f"image {name}: {field} is empty")
        for field in ("source_url", "license_url"):
            require(image[field].startswith("https://"), f"image {name}: {field} is not https")
        path = (web / image["file"]).resolve()
        require(path.parent == (web / "images").resolve(), f"image {name}: not in web/images/")
        require(path.is_file(), f"image {name}: no file {image['file']}")
        content = path.read_bytes()
        webp = content[:4] == b"RIFF" and content[8:12] == b"WEBP"
        require(webp, f"image {name}: not a WebP file")
        require(len(content) <= IMAGE_LIMIT, f"image {name}: over {IMAGE_LIMIT} bytes")
    return images


def middle_days(scenario: Scenario) -> set[str]:
    start = date.fromisoformat(scenario.trip.start_date)
    end = date.fromisoformat(scenario.trip.end_date)
    return {(start + timedelta(days=n)).isoformat() for n in range(1, (end - start).days)}


def empty_middle_days(scenario: Scenario, draft: PlanDraft) -> int:
    busy = {day.date for day in draft.days if any(item.traveler_ids for item in day.items)}
    return len(middle_days(scenario) - busy)


def repeated_activities(draft: PlanDraft) -> int:
    """For each traveler and activity, the dates beyond the first."""
    done = {
        (traveler, item.activity_id, day.date)
        for day in draft.days
        for item in day.items
        for traveler in item.traveler_ids
    }
    dates = Counter((traveler, activity) for traveler, activity, _ in done)
    return sum(count - 1 for count in dates.values())


def noisy_evenings(world: WorldRepository, scenario: Scenario, draft: PlanDraft) -> int:
    quiet = {t.id for t in scenario.travelers if WISH_QUIET in t.wishes}
    return len({
        day.date
        for day in draft.days
        for item in day.items
        if world.activities_by_id[item.activity_id]["category"] == "nightlife"
        and quiet.intersection(item.traveler_ids)
    })


# By the number of the failure in failure-log.md. The last argument is the total the plan states.
MEASURES: dict[int, tuple[str, Measure]] = {
    1: (
        'הפרש בין הסכום שנרשם לסכום המחושב, בש"ח',
        lambda world, scenario, draft, stated: abs(
            stated - compute_budget(world, scenario, draft).total
        ),
    ),
    2: (
        "ימי אמצע בלי פעילות לאף אחד",
        lambda world, scenario, draft, stated: empty_middle_days(scenario, draft),
    ),
    3: (
        "חזרות: לכל מטייל ופעילות, מספר הימים מעבר לראשון. נספרות גם חזרות מוסברות או בלי חלופה",
        lambda world, scenario, draft, stated: repeated_activities(draft),
    ),
    4: (
        "ערבים שבהם מי שביקש/ה שקט שובץ/ה לחיי לילה",
        lambda world, scenario, draft, stated: noisy_evenings(world, scenario, draft),
    ),
}


def comparison_result(stage1: int, team: int) -> str:
    if team == 0:
        return "solved"
    return "reduced" if team < stage1 else "not_solved"


def export_comparison(
    world: WorldRepository, scenarios: dict[str, Scenario], outputs: dict[str, dict]
) -> dict[str, list[dict]]:
    log = read_text(STAGE1 / "failure-log.md")
    sections = re.findall(r"^## כשל (\d+): ([^\n]+)\n(.*?)(?=^## |\Z)", log, re.M | re.S)
    require([int(s[0]) for s in sections] == list(MEASURES), "failure-log.md: unexpected failures")
    found: dict[str, list[dict]] = {scenario_id: [] for scenario_id in scenarios}
    total_quotes = 0
    for number, title, body in sections:
        where = re.search(r"^- \*\*תרחיש:\*\* (\w+)", body, re.M)
        what = re.search(r"^- \*\*מה קרה:\*\* (.+)$", body, re.M)
        # The same format that verify_quotes.py checks.
        quotes = re.findall(r"<!-- quote: (\S+) -->\n```[a-z]*\n(.*?)\n```", body, re.S)
        runs = {source.split("/")[0] for source, _ in quotes}
        require(
            where and where[1] in scenarios and what and len(runs) == 1,
            f"failure-log.md: failure {number} has no scenario, description or single run",
        )
        [run] = runs
        folder = STAGE1 / "runs" / run
        for source, quote in quotes:
            path = STAGE1 / "runs" / source
            path = path / "raw.txt" if path.is_dir() else path
            require(quote in read_text(path), f"failure-log.md: a quote is not in {source}")
        total_quotes += len(quotes)

        scenario_id = where[1]
        single = read_json(folder / f"trip_plan_{scenario_id}.json")
        measure_he, measure = MEASURES[int(number)]
        stage1, team = (
            measure(world, scenarios[scenario_id], to_draft(p), p["budget"]["total"])
            for p in (single, outputs[scenario_id])
        )
        found[scenario_id].append({
            "title_he": plain(title),
            "what_happened_he": plain(what[1]),
            "run": run,
            "quotes": [quote for _, quote in quotes],
            "measure_he": measure_he,
            "stage1_value": stage1,
            "team_value": team,
            "result": comparison_result(stage1, team),
        })
    require(total_quotes == log.count("<!-- quote:"), "failure-log.md: a quote was not read")
    return found


# --- everything ---


def build_site_data() -> dict:
    world = WorldRepository.load()
    scenarios = {s.scenario_id: s for s in map(load_scenario, sorted(SCENARIOS.glob("*.json")))}
    require(scenarios, "no scenarios")
    outputs = {s: read_json(OUTPUTS / f"trip_plan_{s}.json") for s in scenarios}
    traces = {s: read_json(OUTPUTS / f"trace_{s}.json") for s in scenarios}
    gaps = export_gaps({s: len(trace) for s, trace in traces.items()})
    comparison = export_comparison(world, scenarios, outputs)

    exported = []
    for scenario_id, scenario in scenarios.items():
        output, trace = outputs[scenario_id], traces[scenario_id]
        submitted = output["alternatives"] if output["status"] == "infeasible" else [output]
        plans = [export_plan(world, scenario, plan) for plan in submitted]
        exported.append({
            "id": scenario_id,
            "title_he": scenario.title,
            "story_he": scenario.story,
            "status": output["status"],
            "has_veto": any(event["action"] == "veto" for event in trace),
            "dates": {"start": scenario.trip.start_date, "end": scenario.trip.end_date},
            "group_budget_ils": scenario.group_budget_ils,
            "travelers": [
                t.model_dump(include={
                    "id", "name", "max_steps", "dietary", "personal_budget_ils", "wishes",
                    "passport_expires",
                })
                for t in scenario.travelers
            ],
            "blocked_destinations": [
                {
                    "destination": found.destination,
                    "reasons_he": blocked_reasons(world, scenario, found),
                }
                for found in preflight_check(world, scenario)
                if not found.feasible
            ],
            "trace_steps": export_trace(trace, plans),
            "plans": plans,
            "violated_constraints": output.get("violated_constraints", []),
            "question_for_human": output.get("question_for_human"),
            "known_gaps": gaps[scenario_id],
            "stage1_comparison": comparison[scenario_id],
        })

    # The site opens on a run that was rejected, corrected and approved.
    opening = [s["id"] for s in exported if s["status"] == "feasible" and s["has_veto"]]
    require(opening, "no feasible run with a veto to open on")
    agents = export_agents()
    images = export_images({plan["destination"] for s in exported for plan in s["plans"]})

    # Last, after every other source was read and checked.
    for shown in exported:
        sid = shown["id"]
        drafts = replay(world, scenarios[sid], outputs[sid], traces[sid])
        for number, plan in enumerate(shown["plans"], 1):
            label = ", ".join(plan["relaxes_he"]) or None
            vetoes = [
                event
                for event, step in zip(traces[sid], shown["trace_steps"], strict=True)
                if event["action"] == "veto"
                and step["phase"]["number"] == (number if label else None)
            ]
            mine = [entry for entry in drafts if entry["candidate"] == label]
            plan["revisions"] = export_revisions(world, scenarios[sid], plan, mine, vetoes)
    return {
        "meta": {
            "generated_from": "your_solution/outputs",
            "model": DEFAULT_MODEL,
            "default_scenario_id": opening[0],
            "recording_note_he": "הקלטה של ריצה אמיתית, מתוך קובצי ההגשה",
            "free_time_note_he": FREE_TIME_NOTE,
            "copyright": "חומרי האתגר הם קניינה של Place IL. © Place IL",
            "repo_url": "https://github.com/sgr25/MyPlaceAgents",
        },
        "images": images,
        "agents": agents,
        "catalog": export_catalog(world, [p for s in exported for p in s["plans"]]),
        "scenarios": exported,
    }


def write_site_data(data: dict) -> None:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    temporary = TARGET.with_name(TARGET.name + ".tmp")
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, TARGET)


def main() -> int:
    try:
        data = build_site_data()
    except (ExportError, TripQuestError, OSError, ValueError, KeyError) as error:
        message = f"export stopped, nothing was written: {type(error).__name__}: {error}\n"
        sys.stderr.buffer.write(message.encode("utf-8"))
        return 1
    write_site_data(data)
    print(f"{TARGET.relative_to(PROJECT).as_posix()}: {len(data['scenarios'])} scenarios")
    return 0


if __name__ == "__main__":
    sys.exit(main())

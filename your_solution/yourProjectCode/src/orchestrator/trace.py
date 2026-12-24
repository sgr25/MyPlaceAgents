"""The run log: numbered events, and the Hebrew wording of their summaries (SPEC §6)."""

from __future__ import annotations

from src.models import (
    ActionType,
    AgentName,
    FindingLine,
    ItineraryProposal,
    LogisticsProposal,
    PlanDraft,
    Scenario,
    TraceEvent,
    ViolationDetail,
)
from src.orchestrator.alternatives import Candidate
from src.tools.agent_inputs import city_name
from src.tools.budget_calc import compute_budget
from src.world import WorldRepository

AGENT_HE = {"budget": "תקציב ולוגיסטיקה", "itinerary": "מסלול"}
RELAXED_HE = {
    "abroad_only": 'יעד בחו"ל',
    "budget": "תקציב",
    "passport": "כלל הדרכון",
    "everyone_travels": "השתתפות של כולם",
}
FINDING_HE = {
    "DESTINATION": "יעד לא מותר",
    "ABROAD_ONLY": 'יעד שאינו בחו"ל',
    "EVERYONE_TRAVELS": "לא כולם נוסעים",
    "PASSPORT": "דרכון",
    "DOCUMENTS": "מסמכים",
    "TRANSPORT": "תחבורה",
    "LODGING": "לינה",
    "GROUNDING": "פריט או מטייל שלא קיים",
    "ACTIVITY_CLOSED": "פעילות סגורה",
    "ACTIVITY_HOURS": "שעות פתיחה",
    "ACTIVITY_DURATION": "פעילות קצרה מדי",
    "STEPS": "יותר מדי מדרגות",
    "DIETARY": "אוכל לא צמחוני",
    "TIMING": "זמני הגעה ויציאה",
    "OVERLAP": "פעילויות חופפות",
    "BUDGET_GROUP": "תקציב הקבוצה",
    "BUDGET_PERSONAL": "תקרה אישית",
    "SOFT_WISH": "בקשה שלא מולאה",
    "DUPLICATE_SAME_DAY": "פעילות פעמיים ביום",
    "EMPTY_DAY": "יום אמצע ריק",
    "REPEAT_ACTIVITY": "פעילות שחוזרת",
    "QUIET_NIGHTLIFE": "בילוי לילה למי שביקש/ה שקט",
}
KINDS = ("חוק", "תקציב", "איכות")


class TraceRecorder:
    def __init__(self) -> None:
        self._events: list[TraceEvent] = []

    def log(self, agent: AgentName, action: ActionType, summary: str, round: int) -> None:
        step = len(self._events) + 1
        self._events.append(
            TraceEvent(step=step, agent=agent, action=action, summary=summary, round=round)
        )

    def dump(self) -> list[dict]:
        return [event.model_dump() for event in self._events]


def describe_candidate(scenario: Scenario, candidate: Candidate) -> str:
    """What is relaxed and who stays home."""
    text = ", ".join(RELAXED_HE[key] for key in sorted(candidate.relax))
    home = [t.name for t in scenario.travelers if t.id == candidate.stays_home]
    return f"{text}, בלי {home[0]}" if home else text


def _kind(finding: FindingLine) -> str:
    if finding.severity != "HARD_VETO":
        return "איכות"
    return "תקציב" if finding.code.startswith("BUDGET_") else "חוק"


def _line(message: str, ids: list[str], dates: list[str]) -> str:
    details = ", ".join(i for i in dict.fromkeys([*ids, *dates]) if i not in message)
    return f"{message} ({details})" if details else message


def describe_findings(findings: list[FindingLine]) -> str:
    return "; ".join(_line(f.message_he, f.ids, f.dates) for f in findings)


def describe_veto(findings: list[FindingLine]) -> str:
    kinds = {_kind(finding) for finding in findings}
    return f"{', '.join(k for k in KINDS if k in kinds)}: {describe_findings(findings)}"


def describe_warnings(warnings: list[ViolationDetail]) -> str:
    """Every open warning, by name. Empty when there is none."""
    lines = dict.fromkeys(_line(w.message_he, w.offending_ids[1:], w.dates) for w in warnings)
    return f"אזהרות פתוחות: {'; '.join(lines)}" if lines else ""


def describe_return(findings: dict[str, list[FindingLine]]) -> str:
    """Who has to fix what. The findings themselves are in the veto before it."""
    parts = [
        f"{AGENT_HE[agent]}: {', '.join(dict.fromkeys(FINDING_HE[line.code] for line in lines))}"
        for agent, lines in findings.items()
        if lines
    ]
    return f"מחזיר לתיקון. {'; '.join(parts)}"


def _with_reason(facts: str, summary_he: str) -> str:
    return f"{facts} נימוק המודל: {summary_he.strip()}" if summary_he.strip() else facts


def _sum(label: str, amount: int, partial: bool) -> str:
    text = f'{label}: {amount:,} ש"ח'
    return f"{text} (סכום חלקי, כי יש פריט שלא קיים בקטלוג של היעד)." if partial else f"{text}."


def describe_logistics(
    world: WorldRepository, scenario: Scenario, draft: PlanDraft, proposal: LogisticsProposal
) -> str:
    """Facts by code, then the reason of the model. `draft` has no activities."""
    city = draft.destination
    lines = list(dict.fromkeys(b.transport_id for b in draft.transport))
    hotels = list(dict.fromkeys(b.hotel_id for b in draft.lodging))

    def here(table: dict[str, dict], item_id: str) -> bool:
        return item_id in table and table[item_id]["city"] == city

    known = (
        all(here(world.transport_by_id, i) for i in lines)
        and all(here(world.hotels_by_id, i) for i in hotels)
        and all(
            room.room_type in world.hotels_by_id[b.hotel_id]["room_price_per_night"]
            for b in draft.lodging
            if b.hotel_id in world.hotels_by_id
            for room in b.rooms
        )
    )
    total = compute_budget(world, scenario, draft).total
    facts = (
        f"{city_name(world, city)}. תחבורה: {', '.join(lines) or 'אין'}. "
        f"מלונות: {', '.join(hotels) or 'אין'}. "
        f"{_sum('עלות בלי פעילויות', total, not known)}"
    )
    return _with_reason(facts, proposal.summary_he)


def describe_schedule(
    world: WorldRepository, scenario: Scenario, draft: PlanDraft, proposal: ItineraryProposal
) -> str:
    ids = list(dict.fromkeys(i.activity_id for d in draft.days for i in d.items))
    known = all(
        i in world.activities_by_id and world.activities_by_id[i]["city"] == draft.destination
        for i in ids
    )
    cost = compute_budget(world, scenario, draft).by_category["activities"]
    facts = f"פעילויות: {', '.join(ids) or 'אין'}. {_sum('עלות הפעילויות', cost, not known)}"
    return _with_reason(facts, proposal.summary_he)

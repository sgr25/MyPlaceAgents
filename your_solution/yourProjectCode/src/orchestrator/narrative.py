"""Words the infeasible answer: one checked LLM call, or the FR-21 templates (SPEC §6)."""

from __future__ import annotations

import json
import logging
import re
from datetime import date

from src.agents.base import run_agent
from src.errors import TripQuestError
from src.llm_client import LLMClient
from src.models import (
    BlockedDestination,
    DestinationFeasibility,
    NarrativeAlternative,
    NarrativeInput,
    PlanDraft,
    Scenario,
    TravelAgentNarrative,
)
from src.tools.agent_inputs import build_narrative_input
from src.tools.preflight import passport_required_until
from src.world import WorldRepository

NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?!\d)|\d+")
YEAR_FIRST = re.compile(r"(?<!\d)(\d{4})[-./](\d{1,2})[-./](\d{1,2})(?!\d)")
SENTENCE_START = re.compile(r"[.!]\s+")  # not the dots of 20.5.2027
DAY_FIRST = re.compile(r"(?<!\d)(\d{1,2})[-./](\d{1,2})[-./](\d{4})(?!\d)")
WAIVED_HE = {
    "abroad_only": 'בלי הדרישה ליעד בחו"ל',
    "budget": "בלי מגבלת התקציב",
    "passport": "בלי כלל הדרכון",
    "everyone_travels": "בלי הדרישה שכולם נוסעים",
}
log = logging.getLogger("tripquest.narrative")


def _numbers(text: str) -> set[int]:
    """21,305 and 21305 are the same number; a date counts as its parts, in any order."""
    return {int(found.replace(",", "")) for found in NUMBER.findall(text)}


def _dates(text: str) -> set[date]:
    parts = [
        *YEAR_FIRST.findall(text),
        *((year, month, day) for day, month, year in DAY_FIRST.findall(text)),
    ]
    found = set()
    for year, month, day in parts:
        try:
            found.add(date(int(year), int(month), int(day)))
        except ValueError:
            pass  # not a date
    return found


def _short(day: date) -> str:
    return f"{day.day}.{day.month}.{day.year}"


def check_narrative(seen: NarrativeInput, answer: TravelAgentNarrative) -> list[str]:
    """What is wrong with the model's answer. Empty: it can be used."""
    problems = []
    lines, question = answer.violated_constraints, answer.question_for_human or ""
    if len(lines) != len(seen.blocked) or not all(line.strip() for line in lines):
        problems.append(f"{len(lines)} constraint lines for {len(seen.blocked)} blocked")
    if question.count("?") != 1:
        problems.append(f"{question.count('?')} question marks")
    known = _numbers(json.dumps(seen.model_dump(mode="json"), ensure_ascii=False))
    invented = _numbers("\n".join([*lines, question])) - known
    if invented:
        problems.append(f"numbers that are not in the input: {sorted(invented)}")
    return problems


def _budget_facts(alternative: NarrativeAlternative) -> list[tuple[int, str]]:
    """(number, how to say it) of everything a budget alternative must disclose."""
    facts = [(alternative.total_ils, f'העלות {alternative.total_ils:,} ש"ח')]
    if alternative.group_excess_ils is not None:
        excess = alternative.group_excess_ils
        facts.append((excess, f'חריגה של {excess:,} ש"ח מתקציב הקבוצה'))
    for name, excess in alternative.personal_excess_ils.items():
        facts.append((excess, f'חריגה של {excess:,} ש"ח מהתקרה האישית של {name}'))
    if alternative.min_cost_ils is not None:
        minimum = alternative.min_cost_ils
        facts.append((minimum, f'המינימום ליעד {minimum:,} ש"ח'))
    return facts


def before_question(text: str, facts: list[str]) -> str:
    """Puts the facts right before the sentence of the question, so that the question stays last."""
    starts = [found.end() for found in SENTENCE_START.finditer(text, 0, text.find("?"))]
    start = starts[-1] if starts else 0
    return text[:start] + "".join(f"{fact} " for fact in facts) + text[start:]


def _with_budget_facts(question: str, alternatives: list[NarrativeAlternative]) -> str:
    """STD-41: adds what the model left out."""
    written = _numbers(question)
    added = []
    for alternative in alternatives:
        if "budget" not in alternative.relaxes:
            continue
        missing = [text for number, text in _budget_facts(alternative) if number not in written]
        if missing:
            title = f"חלופה {alternative.number} ({alternative.destination_name})"
            added.append(f"{title}: {', '.join(missing)}.")
    return before_question(question, added)


def passport_facts(
    world: WorldRepository, scenario: Scenario, city: str, traveler_ids: list[str], text: str
) -> list[str]:
    """Whose passport is too short for `city`, and until when it must be valid: what `text` lacks."""
    rule = world.rules["destinations"][city]["passport"]
    required = passport_required_until(rule, date.fromisoformat(scenario.trip.end_date))
    if required is None:
        return []
    short = [
        (t.name, expires)
        for t in scenario.travelers
        if t.id in traveler_ids and (expires := date.fromisoformat(t.passport_expires)) < required
    ]
    written = _dates(text)
    facts = [
        f"הדרכון של {name} בתוקף עד {_short(expires)}"
        for name, expires in short
        if name not in text or expires not in written
    ]
    if short and required not in written:
        facts.append(f"נדרש תוקף עד {_short(required)}")
    return facts


def _with_passport_facts(
    world: WorldRepository,
    scenario: Scenario,
    question: str,
    alternatives: list[NarrativeAlternative],
    chosen: list[tuple[set[str], PlanDraft]],
) -> str:
    """STD-41: whose passport the organizer is asked to ignore, and by how much."""
    added: list[str] = []
    for alternative, (relax, draft) in zip(alternatives, chosen, strict=True):
        if "passport" not in relax:
            continue
        written = " ".join([question, *added])
        facts = passport_facts(world, scenario, draft.destination, draft.traveler_ids, written)
        if facts:
            title = f"חלופה {alternative.number} ({alternative.destination_name})"
            added.append(f"{title}: {', '.join(facts)}.")
    return before_question(question, added)


def with_blocked_facts(
    world: WorldRepository, scenario: Scenario, found: DestinationFeasibility, line: str
) -> str:
    """STD-53: the numbers behind the block. Pre-flight has none for BUDGET_PERSONAL."""
    facts = []
    if any(b.code == "BUDGET_GROUP" for b in found.blockers):
        minimum, budget = found.min_cost_ils, scenario.group_budget_ils
        written = _numbers(line)
        facts += [
            f'{label} {number:,} ש"ח'
            for label, number in (
                ("המינימום", minimum), ("התקציב", budget), ("החריגה", minimum - budget),
            )
            if number not in written
        ]
    barred = [b.offending_ids[0] for b in found.blockers if b.code == "PASSPORT"]
    facts += passport_facts(world, scenario, found.destination, barred, line)
    return f"{line.rstrip(' .')} ({', '.join(facts)})" if facts else line


def _question_template(organizer: str | None, alternatives: list[NarrativeAlternative]) -> str:
    parts = [f"{organizer or 'שלום'}, לא נמצאה תוכנית שעומדת בכל האילוצים, ונדרשת החלטה."]
    for alternative in alternatives:
        details = [WAIVED_HE[key] for key in alternative.relaxes]
        if alternative.not_travelling:
            details.append(f"לא נוסעים: {', '.join(alternative.not_travelling)}")
        if "budget" in alternative.relaxes:
            details += [text for _, text in _budget_facts(alternative)]
        else:
            details.append(f'העלות {alternative.total_ils:,} ש"ח')
        title = f"חלופה {alternative.number}, {alternative.destination_name}"
        parts.append(f"{title}: {', '.join(details)}.")
    return " ".join([*parts, "איזו חלופה לבחור?"])


def _blocked_template(blocked: BlockedDestination) -> str:
    return f"{blocked.name}: {'; '.join(blocked.reasons_he)}"


def write_narrative(
    client: LLMClient,
    world: WorldRepository,
    scenario: Scenario,
    preflight: list[DestinationFeasibility],
    chosen: list[tuple[set[str], PlanDraft]],
    saved_only: bool = False,
) -> tuple[TravelAgentNarrative, list[str]]:
    """(narrative, why a template replaced the answer or a line of it - empty if none did).

    `saved_only`: a call that failed is an error and not a reason for a template.
    """
    seen = build_narrative_input(world, scenario, preflight, chosen)
    try:
        answer = run_agent(
            client, "travel_agent", "infeasible_narrative", seen, TravelAgentNarrative
        )
        problems = check_narrative(seen, answer)
    except TripQuestError as exc:
        if saved_only:
            raise
        problems = [exc.code]
    if problems:
        log.warning("narrative template used: %s", "; ".join(problems))
        answer = TravelAgentNarrative(
            violated_constraints=[_blocked_template(b) for b in seen.blocked],
            question_for_human=_question_template(seen.organizer_name, seen.alternatives),
        )
    blocked = [found for found in preflight if not found.feasible]
    lines = []
    for destination, found, line in zip(
        seen.blocked, blocked, answer.violated_constraints, strict=True
    ):
        if destination.name not in line:  # its numbers would land on another destination
            problems.append(f"only the line of {destination.name}: it did not name its destination")
            log.warning("narrative template used for %s", problems[-1])
            line = _blocked_template(destination)
        lines.append(with_blocked_facts(world, scenario, found, line))
    question = _with_budget_facts(answer.question_for_human, seen.alternatives)
    question = _with_passport_facts(world, scenario, question, seen.alternatives, chosen)
    update = {"violated_constraints": lines, "question_for_human": question}
    return answer.model_copy(update=update), problems

"""Words the infeasible answer: one checked LLM call, or the FR-21 templates (SPEC §6)."""

from __future__ import annotations

import json
import logging
import re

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
from src.orchestrator.alternatives import escalation_status
from src.tools.agent_inputs import (
    build_narrative_input,
    describe_alternatives,
    organizer_name,
)
from src.world import WorldRepository

NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?!\d)|\d+")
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


def _with_budget_facts(question: str, alternatives: list[NarrativeAlternative]) -> str:
    """STD-41: adds what the model left out."""
    written = _numbers(question)
    for alternative in alternatives:
        if "budget" not in alternative.relaxes:
            continue
        missing = [text for number, text in _budget_facts(alternative) if number not in written]
        if missing:
            title = f"חלופה {alternative.number} ({alternative.destination_name})"
            question += f" {title}: {', '.join(missing)}."
    return question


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
    line = f"{blocked.name}: {'; '.join(blocked.reasons_he)}"
    if blocked.over_group_budget_ils is not None:
        line += f' (מינימום {blocked.min_cost_ils:,} ש"ח, {blocked.over_group_budget_ils:,} ש"ח מעל התקציב)'
    return line


def write_narrative(
    client: LLMClient,
    world: WorldRepository,
    scenario: Scenario,
    preflight: list[DestinationFeasibility],
    chosen: list[tuple[set[str], PlanDraft]],
) -> tuple[TravelAgentNarrative, list[str]]:
    """(narrative, why the model's answer was replaced by the template - empty if it was not)."""
    reason, not_converged = escalation_status(preflight)
    if not_converged:
        # No deterministic reason exists that a model could explain, so it is not asked.
        alternatives = describe_alternatives(world, scenario, chosen)
        question = _question_template(organizer_name(scenario), alternatives)
        return TravelAgentNarrative(violated_constraints=[reason], question_for_human=question), []

    seen = build_narrative_input(world, scenario, preflight, chosen)
    try:
        answer = run_agent(
            client, "travel_agent", "infeasible_narrative", seen, TravelAgentNarrative
        )
        problems = check_narrative(seen, answer)
    except TripQuestError as exc:
        problems = [exc.code]
    if problems:
        log.warning("narrative template used: %s", "; ".join(problems))
        answer = TravelAgentNarrative(
            violated_constraints=[_blocked_template(b) for b in seen.blocked],
            question_for_human=_question_template(seen.organizer_name, seen.alternatives),
        )
    question = _with_budget_facts(answer.question_for_human, seen.alternatives)
    return answer.model_copy(update={"question_for_human": question}), problems

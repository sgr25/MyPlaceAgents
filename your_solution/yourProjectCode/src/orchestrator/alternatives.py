"""Infeasible alternatives and the reason given when escalating."""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

from src.errors import ERR_ALTERNATIVES_INSUFFICIENT, TripQuestError
from src.models import DestinationFeasibility, PlanDraft, Scenario
from src.orchestrator.guard import is_empty_plan
from src.tools.documents import build_documents
from src.tools.preflight import preflight_check
from src.tools.quality_check import review_draft
from src.world import WorldRepository

NOT_CONVERGED_HE = "התכנון לא התכנס ב-3 סבבים, אף שנמצא יעד אפשרי"
NO_DESTINATION_HE = "אין יעד שעומד בכל האילוצים"


TARGET = 3  # with 2, one that fits the budget could stay hidden behind the first two
MINIMUM = 2  # the official rule
PERSONAL_BLOCKS = {"PASSPORT", "BUDGET_PERSONAL"}


class Candidate(NamedTuple):
    relax: set[str]
    stays_home: str | None = None  # traveler id


Chosen = list[tuple[set[str], PlanDraft]]


def travelling(scenario: Scenario, candidate: Candidate) -> list[str]:
    return [t.id for t in scenario.travelers if t.id != candidate.stays_home]


def alternative_candidates(
    world: WorldRepository, scenario: Scenario, preflight: list[DestinationFeasibility]
) -> list[Candidate]:
    """In the order of design.md §4.3, only those that open a destination."""
    blocked = {
        blocker.offending_ids[0]
        for found in preflight
        for blocker in found.blockers
        if blocker.code in PERSONAL_BLOCKS
    }
    candidates = [
        *([Candidate({"abroad_only"})] if scenario.abroad_only else []),
        Candidate({"budget"}),
        Candidate({"passport"}),
        *(Candidate({"everyone_travels"}, t.id) for t in scenario.travelers if t.id in blocked),
    ]
    return [
        c
        for c in candidates
        if (going := travelling(scenario, c))
        and any(f.feasible for f in preflight_check(world, scenario, c.relax, going))
    ]


def _identity(draft: PlanDraft) -> tuple:
    """Alternatives must differ in destination, travelers or hotels, not only in schedule."""
    return (
        draft.destination,
        frozenset(draft.traveler_ids),
        frozenset(booking.hotel_id for booking in draft.lodging),
    )


def is_distinct(draft: PlanDraft, chosen: Chosen) -> bool:
    return all(_identity(draft) != _identity(other) for _, other in chosen)


def select_alternatives(
    world: WorldRepository,
    scenario: Scenario,
    candidates: list[Candidate],
    build: Callable[[Candidate, Chosen], PlanDraft | None],
) -> Chosen:
    """Tries candidates in order until TARGET distinct drafts pass every gate."""
    chosen: Chosen = []
    for candidate in candidates:
        if len(chosen) == TARGET:
            break
        relax = candidate.relax
        draft = build(candidate, chosen)
        if draft is None:
            continue
        documents = build_documents(world, draft.destination, draft.traveler_ids)
        draft = draft.model_copy(update={"documents": documents})
        report = review_draft(world, scenario, draft, relax)
        if report.hard_violations or is_empty_plan(draft, report):
            continue
        if not is_distinct(draft, chosen):
            continue
        chosen.append((relax, draft))
    if len(chosen) < MINIMUM:
        raise TripQuestError(
            ERR_ALTERNATIVES_INSUFFICIENT, f"only {len(chosen)} of {MINIMUM} alternatives are valid"
        )
    return chosen


def escalation_status(preflight: list[DestinationFeasibility]) -> tuple[str, bool]:
    """(reason, needs_investigation). A feasible destination means planning failed."""
    if any(result.feasible for result in preflight):
        return NOT_CONVERGED_HE, True
    return NO_DESTINATION_HE, False

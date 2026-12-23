"""Infeasible alternatives and the reason given when escalating."""

from __future__ import annotations

from collections.abc import Callable

from src.errors import ERR_ALTERNATIVES_INSUFFICIENT, TripQuestError
from src.models import DestinationFeasibility, PlanDraft, Scenario
from src.tools.documents import build_documents
from src.tools.quality_check import review_draft
from src.world import WorldRepository

NOT_CONVERGED_HE = "התכנון לא התכנס ב-3 סבבים, אף שנמצא יעד אפשרי"
NO_DESTINATION_HE = "אין יעד שעומד בכל האילוצים"


def _identity(draft: PlanDraft) -> tuple:
    """Alternatives must differ in destination, travelers or hotels, not only in schedule."""
    return (
        draft.destination,
        frozenset(draft.traveler_ids),
        frozenset(booking.hotel_id for booking in draft.lodging),
    )


def select_alternatives(
    world: WorldRepository,
    scenario: Scenario,
    candidates: list[set[str]],
    build: Callable[[set[str]], PlanDraft | None],
    wanted: int = 2,
) -> list[tuple[set[str], PlanDraft]]:
    """Tries candidates in order until `wanted` distinct drafts have no HARD_VETO."""
    chosen: list[tuple[set[str], PlanDraft]] = []
    for relax in candidates:
        if len(chosen) == wanted:
            break
        draft = build(relax)
        if draft is None:
            continue
        documents = build_documents(world, draft.destination, draft.traveler_ids)
        draft = draft.model_copy(update={"documents": documents})
        if review_draft(world, scenario, draft, relax).hard_violations:
            continue
        if any(_identity(draft) == _identity(other) for _, other in chosen):
            continue
        chosen.append((relax, draft))
    if len(chosen) < wanted:
        raise TripQuestError(
            ERR_ALTERNATIVES_INSUFFICIENT, f"only {len(chosen)} of {wanted} alternatives are valid"
        )
    return chosen


def escalation_status(preflight: list[DestinationFeasibility]) -> tuple[str, bool]:
    """(reason, needs_investigation). A feasible destination means planning failed."""
    if any(result.feasible for result in preflight):
        return NOT_CONVERGED_HE, True
    return NO_DESTINATION_HE, False

"""HardOutputGuard: the last code check on a trip plan and its trace."""

from __future__ import annotations

from typing import get_args

from pydantic import ValidationError

from src.models import ComplianceReport, PlanDraft, RelaxKey, Scenario, TraceEvent
from src.tools.budget_calc import compute_budget
from src.tools.quality_check import review_draft
from src.world import WorldRepository


def is_empty_plan(draft: PlanDraft, report: ComplianceReport) -> bool:
    """The empty-plan gate of SPEC §6. `report` is a fresh review of `draft`."""
    busy = {day.date for day in draft.days for item in day.items if item.traveler_ids}
    if not busy:
        return True
    return any(
        note.code == "EMPTY_DAY" and note.dates and not busy & set(note.dates)
        for note in report.quality_notes
    )


def _plan_errors(
    world: WorldRepository, scenario: Scenario, plan: dict, relax: set[str], label: str
) -> list[str]:
    fields = {k: v for k, v in plan.items() if k in PlanDraft.model_fields}
    fields.setdefault("traveler_ids", [t.id for t in scenario.travelers])
    fields.setdefault("documents", [])
    try:
        draft = PlanDraft.model_validate(fields)
    except ValidationError as exc:
        return [f"{label}: invalid plan ({exc.error_count()} schema errors)"]
    report = review_draft(world, scenario, draft, relax)
    errors = [f"{label}: {v.code} {v.message_he}" for v in report.hard_violations]
    if is_empty_plan(draft, report):
        errors.append(f"{label}: empty plan, or a middle day that is empty for everyone")
    if (plan.get("budget") or {}).get("total") != compute_budget(world, scenario, draft, relax).total:
        errors.append(f"{label}: budget.total does not match the catalog")
    return errors


def check_output(
    world: WorldRepository, scenario: Scenario, plan: dict, trace: list
) -> list[str]:
    errors: list[str] = []
    if plan.get("scenario_id") != scenario.scenario_id:
        errors.append("scenario_id mismatch")
    status = plan.get("status")
    if status == "feasible":
        errors += _plan_errors(world, scenario, plan, set(), "plan")
    elif status == "infeasible":
        if not plan.get("violated_constraints"):
            errors.append("missing violated_constraints")
        if not str(plan.get("question_for_human") or "").strip():
            errors.append("missing question_for_human")
        alternatives = plan.get("alternatives") or []
        if len(alternatives) < 2:
            errors.append("fewer than 2 alternatives")
        for number, alternative in enumerate(alternatives, 1):
            relax = set(alternative.get("relaxes") or [])
            if not relax or not relax <= set(get_args(RelaxKey)):
                errors.append(f"alternative {number}: bad relaxes")
                continue
            errors += _plan_errors(world, scenario, alternative, relax, f"alternative {number}")
    else:
        errors.append("status must be feasible or infeasible")

    try:
        events = [TraceEvent.model_validate(event) for event in trace]
    except (ValidationError, TypeError):
        return [*errors, "invalid trace"]
    if len({event.agent for event in events}) < 2:
        errors.append("trace needs at least 2 agents")
    if status == "infeasible" and all(event.action != "escalate" for event in events):
        errors.append("trace needs an escalate event")
    return errors

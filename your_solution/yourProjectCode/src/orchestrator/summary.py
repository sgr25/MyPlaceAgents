"""The terminal summary of one scenario (FR-15). Nothing here goes into an output file."""

from __future__ import annotations

from src.llm_client import LLMClient
from src.models import PlanDraft, Scenario
from src.orchestrator.travel_agent import RunResult
from src.tools.budget_calc import compute_budget
from src.world import WorldRepository

ROLES = ("budget", "itinerary", "travel_agent")


def call_lines(client: LLMClient) -> list[str]:
    """One line per answer and one per HTTP request, also of a call that failed."""
    lines = []
    for number, record in enumerate(client.call_records, start=1):
        counts = (record.input_tokens, record.thinking_tokens, record.output_tokens)
        tokens = " / ".join("not reported" if n is None else str(n) for n in counts)
        lines.append(
            f"answer {number}: finish_reason {record.finish_reason}, "
            f"tokens in / thinking / out: {tokens}"
        )
    for number, request in enumerate(client.request_records, start=1):
        lines.append(f"request {number}: {request.seconds:.1f} seconds, {request.outcome}")
    return lines


def model_lines(client: LLMClient) -> list[str]:
    settings = [(role, *client.settings_for(role)) for role in ROLES]
    return ["models: " + ", ".join(f"{role} {model} ({level})" for role, model, level in settings)]


def _money(world: WorldRepository, scenario: Scenario, plan: dict) -> tuple[str, str]:
    """(total against the group budget, cost of everyone who has a personal cap)."""
    draft = PlanDraft.model_validate({k: plan[k] for k in PlanDraft.model_fields if k in plan})
    costs = compute_budget(world, scenario, draft).per_traveler
    capped = [
        f"{t.id} {costs[t.id]:,} of {t.personal_budget_ils:,}"
        for t in scenario.travelers
        if t.personal_budget_ils is not None and t.id in costs
    ]
    total = f"total {plan['budget']['total']:,} of {scenario.group_budget_ils:,} ILS"
    return total, ", ".join(capped) or "none"


def _plan_lines(world: WorldRepository, scenario: Scenario, result: RunResult) -> list[str]:
    plan = result.plan
    lines = [f"status: {plan['status']}"]
    if plan["status"] == "feasible":
        total, personal = _money(world, scenario, plan)
        return [*lines, f"destination: {plan['destination']}", total, f"personal caps: {personal}"]
    for number, alternative in enumerate(plan["alternatives"], start=1):
        total, personal = _money(world, scenario, alternative)
        lines.append(
            f"alternative {number}: {alternative['destination']}, "
            f"relaxes {', '.join(alternative['relaxes'])}, {total}; personal caps: {personal}"
        )
    problems = "; ".join(result.narrative_problems)
    return [*lines, f"narrative: template ({problems})" if problems else "narrative: model"]


def scenario_summary(
    world: WorldRepository,
    scenario: Scenario,
    result: RunResult,
    client: LLMClient,
    seconds: float,
    code: int,
) -> str:
    if result.skipped:
        lines = ["already finished, skipped (use --force to run it again)"]
    else:
        if result.plan is not None:
            lines = _plan_lines(world, scenario, result)
        else:
            lines = [f"error: {result.error_code}: {result.message}", f"saved in: {result.saved}"]
        if result.trace:
            lines.append(f"rounds: {max(event['round'] for event in result.trace)}")
        lines += [
            f"seconds: {seconds:.1f}",
            f"logical calls: {client.logical_calls}",
            f"http retries: {client.http_retries}",
            f"answers from the cache: {client.cache_hits}",
            *call_lines(client),
        ]
    return "\n".join(f"- {line}" for line in [*lines, f"exit code: {code}"])

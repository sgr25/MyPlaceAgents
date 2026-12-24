"""The reviewer and sole veto owner. Code only: same draft, same report, no LLM."""

from __future__ import annotations

from src.models import ComplianceInput, ComplianceReport
from src.tools.quality_check import review_draft
from src.world import WorldRepository


def review(world: WorldRepository, seen: ComplianceInput) -> ComplianceReport:
    return review_draft(world, seen.scenario, seen.draft, set(seen.relaxes))

"""best_hard_valid_plan and the Round 3 demotion of open notes (SPEC §6)."""

from __future__ import annotations

from src.models import ComplianceReport, PlanDraft, TradeoffItem, ViolationDetail
from src.tools.quality_check import mentions


REPEATS = {"DUPLICATE_SAME_DAY", "REPEAT_ACTIVITY"}


def _weight(report: ComplianceReport) -> tuple[int, int]:
    """(other notes, repeated activities). A group repeating one activity counts once."""
    notes = report.quality_notes
    repeats = {(n.code, tuple(n.offending_ids[1:2])) for n in notes if n.code in REPEATS}
    return sum(n.code not in REPEATS for n in notes), len(repeats)


class BestDraft:
    """Fewest unmet wishes and gaps, then fewest repeats; then cheaper; then newer."""

    def __init__(self) -> None:
        self.draft: PlanDraft | None = None
        self.report: ComplianceReport | None = None
        self.cost = 0
        self.round = 0

    def consider(self, draft: PlanDraft, report: ComplianceReport, cost: int, round: int) -> None:
        if report.hard_violations:
            return
        rank = (_weight(report), cost, -round)
        if self.report is None or rank < (_weight(self.report), self.cost, -self.round):
            self.draft, self.report, self.cost, self.round = draft, report, cost, round


def demote_to_warnings(
    draft: PlanDraft, notes: list[ViolationDetail]
) -> tuple[PlanDraft, list[ViolationDetail]]:
    """Turns open notes into WARNINGs and records a tradeoff where none covers one."""
    tradeoffs = list(draft.tradeoffs)
    for note in notes:
        # Usually [traveler, id]; a semantic note may carry only one of them, or neither.
        ids = note.offending_ids
        traveler_id = ids[0] if ids and ids[0] in draft.traveler_ids else None
        rest = ids[1:] if traveler_id else ids
        ref = rest[0] if rest else None
        issue = f"{note.message_he} ({ref})" if ref else note.message_he
        if traveler_id and ref and any(mentions(t, traveler_id, ref) for t in tradeoffs):
            continue
        if any(t.traveler_id == traveler_id and t.issue == issue for t in tradeoffs):
            continue
        tradeoffs.append(
            TradeoffItem(
                traveler_id=traveler_id,
                issue=issue,
                decision="התוכנית נשארת כפי שהיא",
                reason="לא נמצא תיקון שעומד בכל האילוצים בתוך מספר הסבבים",
            )
        )
    warnings = [note.model_copy(update={"severity": "WARNING"}) for note in notes]
    return draft.model_copy(update={"tradeoffs": tradeoffs}), warnings

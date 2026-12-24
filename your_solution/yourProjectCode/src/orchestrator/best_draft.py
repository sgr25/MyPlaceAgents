"""best_hard_valid_plan and the Round 3 demotion of open notes (SPEC §6)."""

from __future__ import annotations

import re

from src.models import ComplianceReport, PlanDraft, TradeoffItem, ViolationDetail
from src.orchestrator.guard import is_empty_plan


REPEATS = {"DUPLICATE_SAME_DAY", "REPEAT_ACTIVITY"}


def _weight(report: ComplianceReport) -> tuple[int, int]:
    """(other notes, repeated activities). A group repeating one activity counts once."""
    notes = report.quality_notes
    repeats = {(n.code, tuple(n.offending_ids[1:2])) for n in notes if n.code in REPEATS}
    return sum(n.code not in REPEATS for n in notes), len(repeats)


class BestDraft:
    """Not empty; then fewest unmet wishes and gaps; then fewest repeats; cheaper; newer."""

    def __init__(self) -> None:
        self.draft: PlanDraft | None = None
        self.report: ComplianceReport | None = None
        self.cost = 0
        self.round = 0
        self.is_empty = False

    def consider(self, draft: PlanDraft, report: ComplianceReport, cost: int, round: int) -> None:
        if report.hard_violations:
            return
        is_empty = is_empty_plan(draft, report)
        rank = (is_empty, _weight(report), cost, -round)
        if self.report is None or rank < (
            self.is_empty, _weight(self.report), self.cost, -self.round
        ):
            self.draft, self.report, self.cost, self.round = draft, report, cost, round
            self.is_empty = is_empty


OUT_OF_ROUNDS = "לא נמצא תיקון שעומד בכל האילוצים בתוך מספר הסבבים"
WARNING_REASONS = {
    "EMPTY_DAY": "לא נשאר תקציב לפעילות מתאימה",
    "SOFT_WISH": "ביעד הזה אי אפשר למלא את הבקשה בתוך האילוצים",
}


def _subject(finding: ViolationDetail, draft: PlanDraft) -> tuple[str | None, str | None]:
    """(traveler, id). Usually both; a finding may carry only one of them, or neither."""
    ids = finding.offending_ids
    traveler_id = ids[0] if ids and ids[0] in draft.traveler_ids else None
    rest = ids[1:] if traveler_id else ids
    return traveler_id, rest[0] if rest else None


def _names(tradeoff: TradeoffItem, traveler_id: str | None, ref: str | None) -> bool:
    """Does a tradeoff name this traveler and this id?"""
    if not traveler_id or not ref or tradeoff.traveler_id != traveler_id:
        return False
    text = f"{tradeoff.issue} {tradeoff.decision} {tradeoff.reason}"
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(ref)}(?![0-9])", text) is not None


def _tradeoff(finding: ViolationDetail, draft: PlanDraft, reason: str) -> TradeoffItem:
    traveler_id, ref = _subject(finding, draft)
    details = ", ".join(dict.fromkeys([*([ref] if ref else []), *finding.dates]))
    return TradeoffItem(
        traveler_id=traveler_id,
        issue=f"{finding.message_he} ({details})" if details else finding.message_he,
        decision="התוכנית נשארת כפי שהיא",
        reason=reason,
    )


def demote_to_warnings(
    draft: PlanDraft,
    notes: list[ViolationDetail],
    warnings: list[ViolationDetail] | None = None,
) -> tuple[PlanDraft, list[ViolationDetail]]:
    """Closes the returned plan: open notes become WARNINGs, and code writes the tradeoff of
    every open finding, replacing a model tradeoff about the same traveler and id."""
    warnings = warnings or []
    subjects = [_subject(f, draft) for f in [*notes, *warnings]]
    written = [_tradeoff(n, draft, OUT_OF_ROUNDS) for n in notes]
    written += [_tradeoff(w, draft, WARNING_REASONS.get(w.code, OUT_OF_ROUNDS)) for w in warnings]
    unique = [t for n, t in enumerate(written) if t not in written[:n]]
    kept = [
        t for t in draft.tradeoffs if t not in unique and not any(_names(t, *s) for s in subjects)
    ]
    demoted = [note.model_copy(update={"severity": "WARNING"}) for note in notes]
    return draft.model_copy(update={"tradeoffs": [*kept, *unique]}), [*demoted, *warnings]

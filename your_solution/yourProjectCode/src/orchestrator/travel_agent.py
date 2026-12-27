"""The travel_agent: a state machine in code. Every message goes through it (SPEC §6, §7)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from src.agents import budget_agent, compliance_agent, itinerary_agent
from src.errors import (
    ERR_ALTERNATIVES_INSUFFICIENT,
    ERR_NOT_CONVERGED,
    ERR_OUTPUT_REJECTED,
    TripQuestError,
)
from src.llm_client import LLMClient
from src.models import (
    AlternativePlan,
    BudgetSummary,
    ComplianceInput,
    ComplianceReport,
    DestinationFeasibility,
    FindingLine,
    ItineraryProposal,
    LogisticsProposal,
    PlanDraft,
    Revision,
    Scenario,
    TripPlanOutput,
    ViolationDetail,
)
from src.orchestrator.alternatives import (
    Candidate,
    Chosen,
    alternative_candidates,
    escalation_status,
    is_distinct,
    select_alternatives,
    travelling,
)
from src.orchestrator.best_draft import BestDraft, demote_to_warnings
from src.orchestrator.guard import check_output
from src.orchestrator.narrative import write_narrative
from src.orchestrator.runs import is_finished, save_unfinished, write_outputs
from src.orchestrator.trace import (
    TraceRecorder,
    describe_candidate,
    describe_findings,
    describe_logistics,
    describe_return,
    describe_schedule,
    describe_veto,
    describe_warnings,
)
from src.orchestrator.tradeoffs import destination_tradeoff, limit_tradeoffs, model_tradeoffs
from src.tools.agent_inputs import (
    build_budget_input,
    build_itinerary_input,
    city_name,
    describe_blocked,
    group_findings,
)
from src.tools.budget_calc import compute_budget
from src.tools.documents import build_documents
from src.tools.preflight import preflight_check
from src.world import WorldRepository

MAIN_ROUNDS = 3
ALTERNATIVE_ROUNDS = 2
KEPT_HE = "הלוח הקודם נשמר, כי הוא נשאר תקין עם הלוגיסטיקה החדשה"


@dataclass(frozen=True)
class RunResult:
    scenario_id: str
    trace: list[dict] = field(default_factory=list)
    plan: dict | None = None  # None: nothing was written to outputs/
    error_code: str | None = None
    message: str = ""
    narrative_problems: list[str] = field(default_factory=list)  # why a template was used
    skipped: bool = False  # already finished by an earlier run
    saved: Path | None = None  # the folder under .runs/


class _Planning:
    """The rounds of one plan: the main run, or one candidate for an alternative."""

    def __init__(
        self,
        client: LLMClient,
        world: WorldRepository,
        scenario: Scenario,
        trace: TraceRecorder,
        drafts: list[dict],
        rounds: int = MAIN_ROUNDS,
        candidate: Candidate | None = None,
        chosen: Chosen | None = None,
    ) -> None:
        self.client, self.world, self.trace, self.rounds = client, world, trace, rounds
        self.relax = candidate.relax if candidate else set()
        self.chosen = chosen or []
        self.label = describe_candidate(scenario, candidate) if candidate else ""
        # Whoever stays home is not part of this trip. Reviewing it as a trip of the others
        # keeps the model from leaving one more traveler behind.
        going = travelling(scenario, candidate) if candidate else None
        self.scenario = scenario.model_copy(
            update={"travelers": [t for t in scenario.travelers if going is None or t.id in going]}
        )
        self.review_relax = self.relax - {"everyone_travels"}
        self.logistics: LogisticsProposal | None = None
        self.schedule: ItineraryProposal | None = None
        self.kept = False
        self.findings: list[ViolationDetail] = []  # open after the last review
        self.rejected: dict[str, list[FindingLine]] = {"budget": [], "itinerary": []}
        self.best = BestDraft()
        self.best_entry: dict | None = None
        self.drafts = drafts

    # --- one round ---

    def _log(self, agent: str, action: str, text: str, round: int) -> None:
        prefix = f"מועמד לחלופה, משחרר {self.label}: " if self.label else ""
        self.trace.log(agent, action, prefix + text, round)

    def _draft(self, with_schedule: bool = True) -> PlanDraft:
        logistics = self.logistics
        schedule = self.schedule if with_schedule else None
        return PlanDraft(
            destination=logistics.destination,
            traveler_ids=logistics.traveler_ids,
            transport=logistics.transport,
            lodging=logistics.lodging,
            days=schedule.days if schedule else [],
            documents=build_documents(self.world, logistics.destination, logistics.traveler_ids),
            tradeoffs=schedule.tradeoffs if schedule else [],
        )

    def _review(self, draft: PlanDraft) -> ComplianceReport:
        seen = ComplianceInput(
            scenario=self.scenario, draft=draft, relaxes=sorted(self.review_relax)
        )
        return compliance_agent.review(self.world, seen)

    def _lines(self, agent: str) -> list[FindingLine]:
        mine = [f for f in self.findings if f.target_agent == agent]
        return group_findings(mine, self.scenario)

    def _revision(self, agent: str, round: int) -> Revision:
        lines = self._lines(agent)
        earlier = [line for line in self.rejected[agent] if line not in lines]
        return Revision(round=round, findings=lines, earlier_rounds=earlier)

    def _veto(self, round: int, note: str = "") -> None:
        text = describe_veto(group_findings(self.findings, self.scenario))
        self._log("compliance", "veto", f"{text}. {note}" if note else text, round)
        for agent, seen in self.rejected.items():
            seen += [line for line in self._lines(agent) if line not in seen]

    def _record(self, draft: PlanDraft, report: ComplianceReport, round: int) -> None:
        entry = {
            "candidate": self.label or None,
            "round": round,
            "best": False,
            "draft": draft.model_dump(mode="json"),
            "report": report.model_dump(mode="json"),
        }
        self.drafts.append(entry)
        cost = compute_budget(self.world, self.scenario, draft, self.relax).total
        self.best.consider(draft, report, cost, round)
        if self.best.draft is draft:
            if self.best_entry:
                self.best_entry["best"] = False
            entry["best"], self.best_entry = True, entry

    def _ask_budget(self, round: int) -> bool:
        """New logistics and their gate. False: rejected, and the round is over."""
        before = self.logistics
        seen = build_budget_input(
            self.world,
            self.scenario,
            self.relax,
            previous=before,
            revision=self._revision("budget", round) if before else None,
        )
        self.logistics = budget_agent.propose(self.client, seen)
        if before and before.destination != self.logistics.destination:
            self.schedule = None
            self.rejected["itinerary"] = []
        facts = describe_logistics(
            self.world, self.scenario, self._draft(with_schedule=False), self.logistics
        )
        self._log("budget", "revise" if before else "propose", facts, round)

        draft = self._draft()
        report = self._review(draft)
        self.findings = [*report.hard_violations, *report.quality_notes]
        if not any(
            f.severity == "HARD_VETO" and f.target_agent == "budget" for f in self.findings
        ):
            return True
        # Only `budget` can act now; the schedule is checked again with the next logistics.
        self.findings = [f for f in self.findings if f.target_agent == "budget"]
        self._record(draft, report, round)
        self._veto(round)
        return False

    def _ask_itinerary(self, round: int) -> None:
        before = self.schedule
        seen = build_itinerary_input(
            self.world,
            self.scenario,
            self.logistics,
            self.relax,
            previous=before,
            revision=self._revision("itinerary", round) if before else None,
        )
        self.schedule = itinerary_agent.propose(self.client, seen)
        facts = describe_schedule(self.world, self.scenario, self._draft(), self.schedule)
        self._log("itinerary", "revise" if before else "propose", facts, round)

    def _round(self, round: int) -> bool:
        """True: the draft is clean and the run can close."""
        if round > 1:
            lines = {agent: self._lines(agent) for agent in self.rejected}
            self._log("travel_agent", "revise", describe_return(lines), round)
        if self.logistics is None or self._lines("budget"):
            if not self._ask_budget(round):
                return False
        self.kept = self.schedule is not None and not self._lines("itinerary")
        if not self.kept:
            self._ask_itinerary(round)

        draft = self._draft()
        report = self._review(draft)
        self.findings = [*report.hard_violations, *report.quality_notes]
        self._record(draft, report, round)
        if report.hard_violations or (self.findings and round < self.rounds):
            self._veto(round, KEPT_HE if self.kept else "")
        return not self.findings

    # --- closing ---

    def run(self) -> tuple[PlanDraft | None, int]:
        """(the approved plan or None, the round that ended the run)."""
        for round in range(1, self.rounds + 1):
            if self._round(round):
                break
        return self._close(round), round

    def _why_not_the_last(self, round: int) -> str:
        if any(f.severity == "HARD_VETO" for f in self.findings):
            return f"הטיוטה של סבב {round} נפסלה"
        # Legal, so no veto recorded its notes.
        text = f"הטיוטה של סבב {round} חוקית אבל טובה פחות"
        lines = group_findings(self.findings, self.scenario)
        return f"{text}. מה שנשאר פתוח בה: {describe_findings(lines)}" if lines else text

    def _close(self, round: int) -> PlanDraft | None:
        best = self.best
        if best.draft is None:
            return None  # the veto of the last round is already in the trace
        if best.is_empty:
            text = f"איכות: התוכנית ריקה, או שיש בה יום אמצע ריק לכולם (טיוטה מסבב {best.round})"
            self._log("compliance", "veto", text, round)
            return None
        if not is_distinct(best.draft, self.chosen):
            text = "איכות: אותו יעד, אותם נוסעים ואותם מלונות כמו בחלופה שכבר אושרה"
            self._log("compliance", "veto", text, round)
            return None
        if best.round != round:
            text = f"חוזר לטיוטה מסבב {best.round}. {self._why_not_the_last(round)}"
            self._log("travel_agent", "revise", text, round)

        report = self._review(best.draft)
        own = model_tradeoffs(self.world, self.scenario, best.draft)
        final, warnings = demote_to_warnings(
            best.draft.model_copy(update={"tradeoffs": own}),
            report.quality_notes,
            report.soft_warnings,
        )
        # Last, so that a finding about an activity named in them does not replace them.
        limits = limit_tradeoffs(self.world, self.scenario, final)
        final = final.model_copy(update={"tradeoffs": [*final.tradeoffs, *limits]})
        kept = KEPT_HE if self.kept and best.round == round else ""
        details = ". ".join(filter(None, ["אין הפרות", kept, describe_warnings(warnings)]))
        if self.label:
            title = f"אושרה כחלופה {len(self.chosen) + 1}, משחררת {self.label}"
            self.trace.log("compliance", "approve", f"{title}: {details}", round)
        else:
            self.trace.log("compliance", "approve", f"אושר: {details}", round)
        return final


def _opening(
    world: WorldRepository, scenario: Scenario, preflight: list[DestinationFeasibility]
) -> str:
    open_to = [city_name(world, f.destination) for f in preflight if f.feasible]
    blocked = []
    for found in preflight:
        if not found.feasible:
            seen = describe_blocked(world, scenario, found)
            blocked.append(f"{seen.name} ({', '.join(seen.reasons_he)})")
    text = f"פותח את התכנון. יעדים אפשריים: {', '.join(open_to) or 'אין'}."
    if blocked:
        text += f" נחסמו: {'; '.join(blocked)}."
    return text


class _Run:
    """One scenario from Pre-flight to a written output, or to an error."""

    def __init__(
        self,
        client: LLMClient,
        world: WorldRepository,
        scenario: Scenario,
        saved_only: bool = False,
    ) -> None:
        self.client, self.world, self.scenario = client, world, scenario
        self.saved_only = saved_only
        self.trace = TraceRecorder()
        self.drafts: list[dict] = []
        self.narrative_problems: list[str] = []
        self.rejected: dict | None = None  # an output that failed the last check

    def plan(self) -> dict:
        preflight = preflight_check(self.world, self.scenario)
        opening = _opening(self.world, self.scenario, preflight)
        self.trace.log("travel_agent", "propose", opening, 1)
        output = (
            self._feasible(preflight)
            if any(found.feasible for found in preflight)
            else self._infeasible(preflight)
        )
        plan = output.model_dump(mode="json", exclude_none=True)
        problems = check_output(self.world, self.scenario, plan, self.trace.dump())
        if problems:
            self.rejected = {"reasons": problems, "plan": plan}
            raise TripQuestError(ERR_OUTPUT_REJECTED, "; ".join(problems))
        return plan

    def _planning(self, **alternative) -> _Planning:
        return _Planning(
            self.client, self.world, self.scenario, self.trace, self.drafts, **alternative
        )

    def _budget(self, draft: PlanDraft, relax: set[str]) -> BudgetSummary:
        money = compute_budget(self.world, self.scenario, draft, relax)
        return BudgetSummary(total=money.total, by_category=money.by_category)

    def _feasible(self, preflight: list[DestinationFeasibility]) -> TripPlanOutput:
        draft, round = self._planning().run()
        if draft is None:
            reason, _ = escalation_status(preflight)
            self.trace.log("travel_agent", "escalate", reason, round)
            raise TripQuestError(ERR_NOT_CONVERGED, reason)
        budget = self._budget(draft, set())
        choice = destination_tradeoff(
            self.world, self.scenario, preflight, draft, budget.total
        )
        draft = draft.model_copy(update={"tradeoffs": [*draft.tradeoffs, *choice]})
        text = f'התוכנית מוכנה: {city_name(self.world, draft.destination)}, {budget.total:,} ש"ח'
        self.trace.log("travel_agent", "approve", text, round)
        return TripPlanOutput(
            scenario_id=self.scenario.scenario_id,
            status="feasible",
            budget=budget,
            **{name: getattr(draft, name) for name in PlanDraft.model_fields},
        )

    def _infeasible(self, preflight: list[DestinationFeasibility]) -> TripPlanOutput:
        def build(candidate: Candidate, chosen: Chosen) -> PlanDraft | None:
            planning = self._planning(
                rounds=ALTERNATIVE_ROUNDS, candidate=candidate, chosen=chosen
            )
            return planning.run()[0]

        reason, _ = escalation_status(preflight)
        candidates = alternative_candidates(self.world, self.scenario, preflight)
        try:
            chosen = select_alternatives(self.world, self.scenario, candidates, build)
        except TripQuestError as exc:
            if exc.code == ERR_ALTERNATIVES_INSUFFICIENT:
                text = f"{reason}, ולא נמצאו שתי חלופות תקינות"
                self.trace.log("travel_agent", "escalate", text, 1)
            raise
        answer, self.narrative_problems = write_narrative(
            self.client, self.world, self.scenario, preflight, chosen, self.saved_only
        )
        text = f"{reason}. שאלה למארגנ/ת: {answer.question_for_human}"
        self.trace.log("travel_agent", "escalate", text, 1)
        return TripPlanOutput(
            scenario_id=self.scenario.scenario_id,
            status="infeasible",
            violated_constraints=answer.violated_constraints,
            question_for_human=answer.question_for_human,
            alternatives=[
                AlternativePlan(
                    relaxes=sorted(relax),
                    budget=self._budget(draft, relax),
                    **{name: getattr(draft, name) for name in PlanDraft.model_fields},
                )
                for relax, draft in chosen
            ],
        )


def run_scenario(
    client: LLMClient,
    world: WorldRepository,
    scenario: Scenario,
    out_dir: str | Path,
    runs_dir: str | Path,
    force: bool = False,
    saved_only: bool = False,
) -> RunResult:
    """Plans one scenario and writes its two files, or nothing at all (SPEC §7).

    `saved_only`: every answer must come from the cache, the narrative too (`--demo`, SPEC §4).
    """
    sid = scenario.scenario_id
    client.new_scenario()
    if not force and is_finished(out_dir, world, scenario):
        return RunResult(sid, skipped=True)
    run = _Run(client, world, scenario, saved_only)
    try:
        plan = run.plan()
    except TripQuestError as exc:
        trace = run.trace.dump()
        saved = save_unfinished(runs_dir, sid, trace, run.drafts, exc.raw, run.rejected)
        return RunResult(
            sid, trace, error_code=exc.code, message=exc.message,
            narrative_problems=run.narrative_problems, saved=saved,
        )
    trace = run.trace.dump()
    write_outputs(out_dir, plan, trace)
    return RunResult(sid, trace, plan, narrative_problems=run.narrative_problems)

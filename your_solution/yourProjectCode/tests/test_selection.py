"""Best hard-valid draft (STD-27), alternatives and non-convergence."""

from __future__ import annotations

import importlib.util

import pytest

from src.errors import ERR_ALTERNATIVES_INSUFFICIENT, TripQuestError
from src.models import TradeoffItem
from src.orchestrator.alternatives import (
    Candidate,
    alternative_candidates,
    escalation_status,
    select_alternatives,
)
from src.orchestrator.best_draft import BestDraft, demote_to_warnings
from src.tools.budget_calc import compute_budget
from src.tools.preflight import preflight_check
from src.tools.quality_check import check_quality, review_draft
from tests.conftest import REPO_ROOT
from tests.helpers import (
    ath_draft,
    clean_days,
    clean_lon_draft,
    day,
    eth_draft,
    traveler_with_wish,
)


def _reports(world, scenario):
    quiet = traveler_with_wish(scenario, "שקט").id
    noisy = eth_draft(
        scenario, days=[day("2027-03-08", ("A-ETH-07", "20:30", "23:30", [quiet]))]
    )
    broken = eth_draft(scenario, lodging=[])
    return noisy, review_draft(world, scenario, noisy), broken, review_draft(world, scenario, broken)


def test_std_27_broken_later_round_keeps_the_valid_draft(world, scenarios) -> None:
    noisy, noisy_report, broken, broken_report = _reports(world, scenarios["s1"])
    best = BestDraft()
    best.consider(noisy, noisy_report, cost=500, round=2)
    best.consider(broken, broken_report, cost=1, round=3)
    assert best.draft == noisy
    assert best.round == 2


def test_best_draft_prefers_fewer_notes_then_cheaper_then_newer(world, scenarios) -> None:
    noisy, report, _, _ = _reports(world, scenarios["s1"])
    fewer = report.model_copy(update={"quality_notes": report.quality_notes[:1]})
    best = BestDraft()
    best.consider(noisy, report, cost=100, round=1)
    best.consider(noisy, fewer, cost=900, round=2)
    assert (best.round, best.cost) == (2, 900)
    best.consider(noisy, fewer, cost=800, round=3)
    assert best.cost == 800
    best.consider(noisy, fewer, cost=800, round=4)
    assert best.round == 4
    best.consider(noisy, report, cost=1, round=5)
    assert best.round == 4


def test_std_26_open_notes_become_warnings_with_tradeoffs(world, scenarios) -> None:
    scenario = scenarios["s1"]
    noisy, report, _, _ = _reports(world, scenario)
    quiet = traveler_with_wish(scenario, "שקט").id
    final, warnings = demote_to_warnings(noisy, report.quality_notes)
    assert warnings and all(w.severity == "WARNING" for w in warnings)
    assert any(t.traveler_id == quiet and "A-ETH-07" in t.issue for t in final.tradeoffs)
    notes, _ = check_quality(world, scenario, final)
    assert "QUIET_NIGHTLIFE" in {n.code for n in notes}  # a tradeoff never exempts it
    assert len(final.tradeoffs) == len({(n.message_he, *n.offending_ids) for n in warnings})
    again, _ = demote_to_warnings(final, report.quality_notes)
    assert again.tradeoffs == final.tradeoffs


def test_std_50_code_owns_the_tradeoffs_of_open_findings(world, scenarios) -> None:
    scenario = scenarios["s1"]
    noisy, report, _, _ = _reports(world, scenario)
    quiet = traveler_with_wish(scenario, "שקט").id
    note = next(n for n in report.quality_notes if n.code == "QUIET_NIGHTLIFE")

    def item(traveler_id, issue, reason="כי כך"):
        return TradeoffItem(traveler_id=traveler_id, issue=issue, decision="x", reason=reason)

    matching = item(quiet, "ערב ב-A-ETH-07")
    no_reason = item(quiet, "שוב A-ETH-07", reason=" ")
    vague = item(None, "ערב ב-A-ETH-07")
    voluntary = item(quiet, "בחרנו ב-A-ETH-08")
    draft = noisy.model_copy(update={"tradeoffs": [matching, no_reason, vague, voluntary]})

    final, _ = demote_to_warnings(draft, [note])

    assert final.tradeoffs[:2] == [vague, voluntary]
    [code] = final.tradeoffs[2:]
    assert code.traveler_id == quiet
    assert "A-ETH-07" in code.issue and "2027-03-08" in code.issue


def test_std_50_same_activity_on_two_days_gives_two_tradeoffs(world, scenarios) -> None:
    scenario = scenarios["s1"]
    quiet = traveler_with_wish(scenario, "שקט").id
    evenings = [
        day(d, ("A-ETH-07", "20:30", "23:30", [quiet])) for d in ("2027-03-08", "2027-03-09")
    ]
    draft = eth_draft(scenario, days=evenings)
    notes = [
        n for n in check_quality(world, scenario, draft)[0] if n.code == "QUIET_NIGHTLIFE"
    ]
    final, _ = demote_to_warnings(draft, notes)
    assert len(notes) == len(final.tradeoffs) == 2


def test_std_50_a_wish_the_destination_cannot_meet_gets_a_tradeoff(world, scenarios) -> None:
    """scenarios/README: a wish that is given up must be explained in tradeoffs."""
    scenario = scenarios["s4"]
    quiet = traveler_with_wish(scenario, "שקט").id
    draft = ath_draft(scenario)
    report = review_draft(world, scenario, draft, {"passport"})
    hotel = [w for w in report.soft_warnings if "H-ATH-2" in w.offending_ids]
    assert [w.offending_ids[0] for w in hotel] == [quiet]

    final, warnings = demote_to_warnings(draft, [], report.soft_warnings)

    assert warnings == report.soft_warnings
    [found] = [t for t in final.tradeoffs if "H-ATH-2" in t.issue]
    assert found.traveler_id == quiet
    assert "סבבים" not in found.reason  # it was never a matter of rounds


def _builders(scenario):
    return {
        "abroad_only": lambda: eth_draft(scenario, days=clean_days(scenario, "ETH")),
        "budget": lambda: clean_lon_draft(scenario),
        "passport": lambda: ath_draft(scenario, days=clean_days(scenario, "ATH")),
    }


def _oracle():
    path = REPO_ROOT / "instructions_and_data" / "selfValidationTool" / "validate.py"
    spec = importlib.util.spec_from_file_location("validate_oracle", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, module.World(str(REPO_ROOT / "instructions_and_data" / "data"))


def test_alternatives_stop_at_three_and_pass_the_official_validator(world, scenarios) -> None:
    scenario = scenarios["s4"]
    built: list[str] = []
    builders = _builders(scenario)

    def build(candidate, chosen):
        assert len(chosen) == len(built)
        key = next(iter(candidate.relax))
        built.append(key)
        return builders[key]()

    order = ("abroad_only", "budget", "passport", "everyone_travels")
    chosen = select_alternatives(world, scenario, [Candidate({k}) for k in order], build)
    assert [relax for relax, _ in chosen] == [{"abroad_only"}, {"budget"}, {"passport"}]
    assert built == ["abroad_only", "budget", "passport"]  # the fourth is never built
    validate, oracle_world = _oracle()
    for relax, draft in chosen:
        plan = draft.model_dump(exclude_none=True)
        plan["budget"] = {"total": compute_budget(world, scenario, draft, relax).total}
        plan["_relax"] = list(relax)
        fails: list[str] = []
        validate.compute(oracle_world, scenario.model_dump(), plan, fails)
        assert fails == []


def test_alternatives_skip_invalid_and_near_identical_drafts(world, scenarios) -> None:
    scenario = scenarios["s4"]
    drafts = iter(
        [
            eth_draft(scenario, lodging=[]),  # hard veto
            eth_draft(scenario, days=[]),  # fails the empty-plan gate (STD-57)
            eth_draft(scenario, days=clean_days(scenario, "ETH")),  # accepted
            # same trip, only the schedule differs
            eth_draft(scenario, days=clean_days(scenario, "ETH", nightlife=False)),
            clean_lon_draft(scenario),  # accepted
        ]
    )
    candidates = [*[Candidate({"abroad_only"})] * 4, Candidate({"budget"})]
    chosen = select_alternatives(world, scenario, candidates, lambda *_: next(drafts))
    assert [draft.destination for _, draft in chosen] == ["ETH", "LON"]


def test_two_alternatives_are_enough_when_the_candidates_run_out(world, scenarios) -> None:
    scenario = scenarios["s4"]
    builders = _builders(scenario) | {"passport": lambda: None}
    chosen = select_alternatives(
        world, scenario, [Candidate({k}) for k in builders],
        lambda candidate, _: builders[next(iter(candidate.relax))](),
    )
    assert [draft.destination for _, draft in chosen] == ["ETH", "LON"]


@pytest.mark.parametrize("valid", [0, 1])
def test_fewer_than_two_alternatives_is_an_error(world, scenarios, valid) -> None:
    scenario = scenarios["s4"]
    drafts = iter([clean_lon_draft(scenario)] * valid + [None] * 3)
    with pytest.raises(TripQuestError) as exc:
        select_alternatives(world, scenario, [Candidate({"budget"})] * 3, lambda *_: next(drafts))
    assert exc.value.code == ERR_ALTERNATIVES_INSUFFICIENT
    assert f"only {valid} of 2" in exc.value.message


def test_non_convergence_is_flagged_for_investigation(world, scenarios) -> None:
    reason, investigate = escalation_status(preflight_check(world, scenarios["s1"]))
    assert investigate is True
    assert "לא התכנס" in reason
    reason, investigate = escalation_status(preflight_check(world, scenarios["s4"]))
    assert investigate is False
    assert "לא התכנס" not in reason


def test_std_18_candidates_open_a_destination_and_exclude_only_the_blocked(
    world, scenarios
) -> None:
    """Leaving anyone home would open London in s4, but only one traveler caused a block."""
    scenario = scenarios["s4"]
    found = alternative_candidates(world, scenario, preflight_check(world, scenario))
    blocked = {
        b.offending_ids[0]
        for f in preflight_check(world, scenario)
        for b in f.blockers
        if b.code == "PASSPORT"
    }
    assert [c.relax for c in found] == [
        {"abroad_only"}, {"budget"}, {"passport"}, {"everyone_travels"},
    ]
    assert [c.stays_home for c in found[:3]] == [None] * 3
    assert {found[3].stays_home} == blocked

    only_athens = scenario.model_copy(update={"destinations_allowed": ["ATH"]})
    found = alternative_candidates(world, only_athens, preflight_check(world, only_athens))
    assert [c.relax for c in found] == [{"passport"}, {"everyone_travels"}]


def test_std_57_a_draft_that_passes_the_empty_plan_gate_is_preferred(world, scenarios) -> None:
    scenario = scenarios["s1"]
    empty, noisy = eth_draft(scenario, days=[]), _reports(world, scenario)[0]
    report = review_draft(world, scenario, empty)
    best = BestDraft()
    best.consider(empty, report.model_copy(update={"quality_notes": []}), cost=1, round=1)
    full = eth_draft(scenario, days=clean_days(scenario, "ETH"))
    best.consider(full, review_draft(world, scenario, noisy), cost=999, round=2)
    assert best.round == 2

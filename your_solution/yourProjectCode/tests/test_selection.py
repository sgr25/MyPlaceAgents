"""Best hard-valid draft (STD-27), alternatives and non-convergence."""

from __future__ import annotations

import importlib.util

import pytest

from src.errors import ERR_ALTERNATIVES_INSUFFICIENT, TripQuestError
from src.orchestrator.alternatives import escalation_status, select_alternatives
from src.orchestrator.best_draft import BestDraft, demote_to_warnings
from src.tools.budget_calc import compute_budget
from src.tools.preflight import preflight_check
from src.tools.quality_check import check_quality, review_draft
from tests.conftest import REPO_ROOT
from tests.helpers import ath_draft, day, eth_draft, lon_draft, traveler_with_wish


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
    again, _ = demote_to_warnings(final, report.quality_notes)
    assert len(again.tradeoffs) == len(final.tradeoffs)


def _builders(scenario):
    return {
        "abroad_only": lambda: eth_draft(scenario, days=[]),
        "budget": lambda: lon_draft(scenario),
        "passport": lambda: ath_draft(scenario),
    }


def _oracle():
    path = REPO_ROOT / "instructions_and_data" / "selfValidationTool" / "validate.py"
    spec = importlib.util.spec_from_file_location("validate_oracle", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, module.World(str(REPO_ROOT / "instructions_and_data" / "data"))


def test_alternatives_stop_at_two_and_pass_the_official_validator(world, scenarios) -> None:
    scenario = scenarios["s4"]
    built: list[str] = []
    builders = _builders(scenario)

    def build(relax):
        key = next(iter(relax))
        built.append(key)
        return builders[key]()

    chosen = select_alternatives(
        world, scenario, [{"abroad_only"}, {"budget"}, {"passport"}], build
    )
    assert [relax for relax, _ in chosen] == [{"abroad_only"}, {"budget"}]
    assert built == ["abroad_only", "budget"]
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
            eth_draft(scenario, days=[]),  # accepted
            eth_draft(scenario),  # same trip, only the schedule differs
            lon_draft(scenario),  # accepted
        ]
    )
    candidates = [{"abroad_only"}, {"abroad_only"}, {"abroad_only"}, {"budget"}]
    chosen = select_alternatives(world, scenario, candidates, lambda _: next(drafts))
    assert [draft.destination for _, draft in chosen] == ["ETH", "LON"]


def test_fewer_than_two_alternatives_is_an_error(world, scenarios) -> None:
    scenario = scenarios["s4"]
    with pytest.raises(TripQuestError) as exc:
        select_alternatives(world, scenario, [{"budget"}], lambda _: None)
    assert exc.value.code == ERR_ALTERNATIVES_INSUFFICIENT


def test_non_convergence_is_flagged_for_investigation(world, scenarios) -> None:
    reason, investigate = escalation_status(preflight_check(world, scenarios["s1"]))
    assert investigate is True
    assert "לא התכנס" in reason
    reason, investigate = escalation_status(preflight_check(world, scenarios["s4"]))
    assert investigate is False
    assert "לא התכנס" not in reason

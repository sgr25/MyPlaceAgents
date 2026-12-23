from __future__ import annotations

from src.tools.preflight import preflight_check
from src.world import WorldRepository


def _by_dest(results):
    return {item.destination: item for item in results}


def test_std_04_real_scenarios(world: WorldRepository, scenarios) -> None:
    for sid in ("s1", "s2", "s3", "s4"):
        results = _by_dest(preflight_check(world, scenarios[sid]))
        ath = results["ATH"]
        assert ath.feasible is False
        assert any(blocker.code == "PASSPORT" for blocker in ath.blockers)

    s4 = _by_dest(preflight_check(world, scenarios["s4"]))
    assert all(not item.feasible for item in s4.values())
    assert any(blocker.code == "ABROAD_ONLY" for blocker in s4["ETH"].blockers)
    assert any(blocker.code == "PASSPORT" for blocker in s4["ATH"].blockers)
    assert any(blocker.code in {"BUDGET_GROUP", "BUDGET_PERSONAL"} for blocker in s4["LON"].blockers)

    s2_eth = _by_dest(preflight_check(world, scenarios["s2"]))["ETH"]
    assert s2_eth.feasible is True
    assert s2_eth.min_cost_ils == 6240


def test_std_05_s4_relaxations(world: WorldRepository, scenarios) -> None:
    s4 = scenarios["s4"]
    abroad = _by_dest(preflight_check(world, s4, relax={"abroad_only"}))
    budget = _by_dest(preflight_check(world, s4, relax={"budget"}))
    passport = _by_dest(preflight_check(world, s4, relax={"passport"}))
    assert abroad["ETH"].feasible is True
    assert budget["LON"].feasible is True
    assert passport["ATH"].feasible is True

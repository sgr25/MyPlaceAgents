from __future__ import annotations

from datetime import date

import pytest

from src.tools.preflight import passport_required_until, preflight_check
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


def test_std_40_quiet_minimum(world: WorldRepository, scenarios) -> None:
    s4 = scenarios["s4"]
    results = _by_dest(preflight_check(world, s4, relax={"budget"}))
    assert (results["LON"].min_cost_ils, results["LON"].min_cost_quiet_ils) == (21305, 22185)
    assert results["ATH"].min_cost_ils is not None
    assert results["ATH"].min_cost_quiet_ils is None  # no quiet hotel in Athens


def test_std_40_quiet_minimum_counts_only_travelers_who_go_and_ask(
    world: WorldRepository, scenarios
) -> None:
    s4 = scenarios["s4"]
    staying = [t.id for t in s4.travelers if "שקט" not in t.wishes]
    nobody_asks = s4.model_copy(
        update={"travelers": [t.model_copy(update={"wishes": []}) for t in s4.travelers]}
    )
    for results in (
        preflight_check(world, nobody_asks, relax={"budget"}),
        preflight_check(world, s4, {"budget", "everyone_travels"}, staying),
    ):
        assert all(r.min_cost_ils is not None for r in results)
        assert [r.min_cost_quiet_ils for r in results] == [r.min_cost_ils for r in results]


def test_std_40_quiet_minimum_over_budget_is_still_reported(
    world: WorldRepository, scenarios
) -> None:
    """Like min_cost_ils: None means impossible, not too expensive."""
    tight = scenarios["s1"].model_copy(update={"group_budget_ils": 22184})
    london = _by_dest(preflight_check(world, tight))["LON"]
    assert (london.feasible, london.min_cost_quiet_ils) == (True, 22185)


@pytest.mark.parametrize(
    ("rule", "end", "required"),
    [
        ({"type": "schengen", "min_validity_months_after_departure": 3}, "2027-03-11", "2027-06-11"),
        ({"type": "schengen", "min_validity_months_after_departure": 3}, "2027-11-30", "2028-02-29"),
        ({"type": "valid_through_stay"}, "2027-03-11", "2027-03-11"),
        ({"type": "something new"}, "2027-03-11", None),
        (None, "2027-03-11", None),
    ],
)
def test_passport_required_until(rule, end, required) -> None:
    found = passport_required_until(rule, date.fromisoformat(end))
    assert found == (required and date.fromisoformat(required))


@pytest.mark.parametrize("city", ["ATH", "LON"])
def test_the_required_date_is_the_limit_that_preflight_uses(world, scenarios, city) -> None:
    scenario = scenarios["s1"]
    rule = world.rules["destinations"][city]["passport"]
    required = passport_required_until(rule, date.fromisoformat(scenario.trip.end_date))

    def blocked(expires: date) -> list[str]:
        people = [
            t.model_copy(update={"passport_expires": expires.isoformat()})
            for t in scenario.travelers
        ]
        found = _by_dest(
            preflight_check(world, scenario.model_copy(update={"travelers": people}))
        )[city]
        return [b.message_he for b in found.blockers if b.code == "PASSPORT"]

    assert blocked(required) == []
    messages = blocked(date.fromordinal(required.toordinal() - 1))
    assert len(messages) == len(scenario.travelers)
    # The messages are in the traces of every scenario, so they hold no date.
    assert not any(c.isdigit() for c in "".join(messages))

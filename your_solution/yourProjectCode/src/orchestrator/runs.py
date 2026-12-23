"""Atomic outputs and resume (SPEC §7)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from src.models import Scenario
from src.orchestrator.alternatives import escalation_status
from src.orchestrator.guard import check_output
from src.tools.preflight import preflight_check
from src.world import WorldRepository


def _paths(out_dir: str | Path, scenario_id: str) -> tuple[Path, Path]:
    root = Path(out_dir)
    return root / f"trip_plan_{scenario_id}.json", root / f"trace_{scenario_id}.json"


def write_outputs(out_dir: str | Path, plan: dict, trace: list) -> None:
    for path, payload in zip(_paths(out_dir, plan["scenario_id"]), (plan, trace), strict=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)


def is_finished(out_dir: str | Path, world: WorldRepository, scenario: Scenario) -> bool:
    """True when the scenario can be skipped: valid outputs that are a final answer."""
    try:
        plan, trace = (
            json.loads(path.read_text(encoding="utf-8"))
            for path in _paths(out_dir, scenario.scenario_id)
        )
    except (OSError, ValueError):
        return False
    if check_output(world, scenario, plan, trace):
        return False
    if plan["status"] == "infeasible":
        # "Did not converge" is something to investigate and rerun, not a final result.
        return not escalation_status(preflight_check(world, scenario))[1]
    return True

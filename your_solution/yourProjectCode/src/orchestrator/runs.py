"""Atomic outputs and resume (SPEC §7)."""

from __future__ import annotations

import json
import os
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import Any

from src.models import Scenario
from src.orchestrator.alternatives import escalation_status
from src.orchestrator.guard import check_output
from src.tools.preflight import preflight_check
from src.world import WorldRepository


def output_paths(out_dir: str | Path, scenario_id: str) -> tuple[Path, Path]:
    root = Path(out_dir)
    return root / f"trip_plan_{scenario_id}.json", root / f"trace_{scenario_id}.json"


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(item) for item in value]
    return value


def write_outputs(out_dir: str | Path, plan: dict, trace: list) -> None:
    plan = _without_nulls(plan)  # validate.py crashes on some of them
    for path, payload in zip(output_paths(out_dir, plan["scenario_id"]), (plan, trace), strict=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)


def save_unfinished(
    runs_dir: str | Path,
    scenario_id: str,
    trace: list,
    drafts: list,
    raw: str | None = None,
    rejected: dict | None = None,
) -> Path:
    """What a scenario with no output leaves behind, in a folder of its own."""
    parent = Path(runs_dir) / "run"
    parent.mkdir(parents=True, exist_ok=True)
    name = f"{scenario_id}_{datetime.now():%Y%m%d_%H%M%S_%f}"
    for number in count():
        folder = parent / (f"{name}_{number}" if number else name)
        try:
            folder.mkdir()
            break
        except FileExistsError:
            continue  # same microsecond
    payloads = {"trace.json": trace, "drafts.json": drafts}
    if rejected is not None:
        payloads["rejected_output.json"] = rejected
    for file_name, payload in payloads.items():
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        (folder / file_name).write_text(text, encoding="utf-8")
    if raw is not None:
        (folder / "raw.txt").write_text(raw, encoding="utf-8")
    return folder


def is_finished(out_dir: str | Path, world: WorldRepository, scenario: Scenario) -> bool:
    """True when the scenario can be skipped: valid outputs that are a final answer."""
    try:
        plan, trace = (
            json.loads(path.read_text(encoding="utf-8"))
            for path in output_paths(out_dir, scenario.scenario_id)
        )
    except (OSError, ValueError):
        return False
    if check_output(world, scenario, plan, trace):
        return False
    if plan["status"] == "infeasible":
        # "Did not converge" is something to investigate and rerun, not a final result.
        return not escalation_status(preflight_check(world, scenario))[1]
    return True

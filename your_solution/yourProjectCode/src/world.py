"""Read-only world catalog and scenario loader."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.errors import ERR_WORLD_SCHEMA_INVALID, TripQuestError
from src.models import Scenario

REQUIRED_WORLD_VERSION = "1.0"


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def default_data_dir() -> Path:
    return _project_root().parents[1] / "instructions_and_data" / "data"


def default_scenario_dir() -> Path:
    return _project_root().parents[1] / "instructions_and_data" / "scenarios"


def _load_json(path: Path) -> Any:
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise TripQuestError(
            ERR_WORLD_SCHEMA_INVALID,
            f"failed to read {path}: {exc}",
        ) from exc


def _index_by_id(rows: list[dict[str, Any]], label: str) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for row in rows:
        item_id = row.get("id")
        if not item_id or item_id in indexed:
            raise TripQuestError(
                ERR_WORLD_SCHEMA_INVALID,
                f"invalid or duplicate {label} id: {item_id}",
            )
        indexed[item_id] = row
    return indexed


def _group_by_city(rows: dict[str, dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows.values():
        grouped[row["city"]].append(row)
    return dict(grouped)


@dataclass(frozen=True)
class WorldRepository:
    rules: dict[str, Any]
    transport_by_id: dict[str, dict[str, Any]]
    hotels_by_id: dict[str, dict[str, Any]]
    activities_by_id: dict[str, dict[str, Any]]
    transport_by_city: dict[str, list[dict[str, Any]]]
    hotels_by_city: dict[str, list[dict[str, Any]]]
    activities_by_city: dict[str, list[dict[str, Any]]]

    @classmethod
    def load(cls, data_dir: str | Path | None = None) -> WorldRepository:
        root = Path(data_dir) if data_dir is not None else default_data_dir()
        rules = _load_json(root / "rules.json")
        if rules.get("world_version") != REQUIRED_WORLD_VERSION:
            raise TripQuestError(
                ERR_WORLD_SCHEMA_INVALID,
                f"world_version must be {REQUIRED_WORLD_VERSION}",
            )
        transport = _index_by_id(_load_json(root / "transport.json"), "transport")
        hotels = _index_by_id(_load_json(root / "hotels.json"), "hotel")
        activities = _index_by_id(_load_json(root / "activities.json"), "activity")
        return cls(
            rules=rules,
            transport_by_id=transport,
            hotels_by_id=hotels,
            activities_by_id=activities,
            transport_by_city=_group_by_city(transport),
            hotels_by_city=_group_by_city(hotels),
            activities_by_city=_group_by_city(activities),
        )


def load_scenario(path: str | Path) -> Scenario:
    payload = _load_json(Path(path))
    try:
        return Scenario.model_validate(payload)
    except Exception as exc:
        raise TripQuestError(
            ERR_WORLD_SCHEMA_INVALID,
            f"invalid scenario {path}: {exc}",
        ) from exc

from __future__ import annotations

from pathlib import Path

import pytest

from src.errors import ERR_WORLD_SCHEMA_INVALID, TripQuestError
from src.world import WorldRepository, default_data_dir, load_scenario

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = REPO_ROOT / "instructions_and_data" / "data"
SCENARIO_DIR = REPO_ROOT / "instructions_and_data" / "scenarios"


def test_default_data_dir_points_at_read_only_catalog() -> None:
    assert default_data_dir() == DATA_DIR


def test_world_loads_catalog_and_asserts_version() -> None:
    world = WorldRepository.load(DATA_DIR)
    assert world.rules["world_version"] == "1.0"
    assert "T-ETH-B1" in world.transport_by_id
    assert "H-ETH-1" in world.hotels_by_id
    assert "A-ETH-01" in world.activities_by_id
    assert {hotel["id"] for hotel in world.hotels_by_city["ETH"]} == {
        "H-ETH-1",
        "H-ETH-2",
        "H-ETH-3",
    }


def test_world_rejects_wrong_version(tmp_path: Path) -> None:
    for name in ("rules.json", "transport.json", "hotels.json", "activities.json"):
        (tmp_path / name).write_text((DATA_DIR / name).read_text(encoding="utf-8"), encoding="utf-8")
    rules = (tmp_path / "rules.json").read_text(encoding="utf-8").replace(
        '"world_version": "1.0"',
        '"world_version": "9.9"',
    )
    (tmp_path / "rules.json").write_text(rules, encoding="utf-8")
    with pytest.raises(TripQuestError) as exc:
        WorldRepository.load(tmp_path)
    assert exc.value.code == ERR_WORLD_SCHEMA_INVALID


def test_load_scenario_reads_s1_through_s4() -> None:
    for sid in ("s1", "s2", "s3", "s4"):
        scenario = load_scenario(SCENARIO_DIR / f"{sid}.json")
        assert scenario.scenario_id == sid
        assert len(scenario.travelers) == 5


def test_world_load_does_not_mutate_source_files() -> None:
    before = {
        path.name: path.read_bytes()
        for path in DATA_DIR.glob("*.json")
    }
    WorldRepository.load(DATA_DIR)
    after = {
        path.name: path.read_bytes()
        for path in DATA_DIR.glob("*.json")
    }
    assert after == before

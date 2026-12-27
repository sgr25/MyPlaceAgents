"""`python -m src.cli run` (STD-59). No live call."""

from __future__ import annotations

import json
import re
import shutil

import pytest

from src import cli, errors
from src.llm_client import LLMClient
from src.orchestrator.travel_agent import RunResult
from tests.conftest import SCENARIO_DIR
from tests.test_llm_client import FakeAPIError
from tests.test_orchestrator_mock import Model, _s4, days_of, eth, narrative, schedule

QUOTA = FakeAPIError(429, "limit per day")
DOWN = FakeAPIError(503)


@pytest.fixture(autouse=True)
def sleeps(monkeypatch, tmp_path) -> list[float]:
    monkeypatch.setattr(cli, "ENV_FILE", tmp_path / "missing.env")
    monkeypatch.setattr(cli, "RUNS_DIR", tmp_path / "runs")
    waits: list[float] = []
    monkeypatch.setattr("time.sleep", waits.append)
    for name in (
        "MODEL_BUDGET", "MODEL_ITINERARY", "MODEL_TRAVEL_AGENT", "LLM_THINKING_LEVEL",
        "LLM_TIMEOUT_SEC", "INTER_SCENARIO_SLEEP_SEC",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "model-x")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    return waits


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    """(exit code, stdout, stderr). `model` stands in for the SDK call."""

    def _run(model: Model, *argv: str) -> tuple[int, str, str]:
        monkeypatch.setattr(LLMClient, "_sdk_generate", model._generate)
        code = cli.main(["run", "--out", str(tmp_path / "out"), *argv])
        return code, *capsys.readouterr()

    return _run


def files(tmp_path) -> list[str]:
    folder = tmp_path / "out"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def good(*scenarios) -> Model:
    return Model(
        [eth(s) for s in scenarios], [schedule(days_of(s, "clean")) for s in scenarios]
    )


def pair(sid: str) -> list[str]:
    return [f"trace_{sid}.json", f"trip_plan_{sid}.json"]


def test_default_is_every_scenario_file_in_name_order(
    run, scenarios, tmp_path, monkeypatch, sleeps
) -> None:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    for sid in ("s3", "s1"):
        shutil.copy(SCENARIO_DIR / f"{sid}.json", folder)
    (folder / "README.md").write_text("not a scenario", encoding="utf-8")
    monkeypatch.setattr(cli, "SCENARIOS_DIR", folder)
    model = good(scenarios["s1"], scenarios["s3"])
    code, out, _ = run(model, "--sleep", "7.5")

    assert code == 0
    assert files(tmp_path) == sorted([*pair("s1"), *pair("s3")])
    assert out.index("=== s1") < out.index("=== s3")
    assert model.order == ["budget", "itinerary"] * 2
    assert sleeps == [7.5]  # between two scenarios, not after the last


def test_the_real_folder_holds_the_four_scenarios() -> None:
    assert sorted(cli.scenario_files()) == ["s1", "s2", "s3", "s4"]


def test_order_of_the_command_line_is_kept_and_repeats_are_dropped(run, scenarios) -> None:
    model = good(scenarios["s3"], scenarios["s1"])
    code, out, _ = run(model, "--scenarios", "s3", "s1", "s3")
    assert code == 0
    assert re.findall(r"=== (s\d)", out) == ["s3", "s1"]


def test_unknown_id_stops_before_any_call(run, scenarios, tmp_path) -> None:
    model = good(scenarios["s1"])
    code, _, err = run(model, "--scenarios", "s1", "nope")
    assert (code, model.calls, files(tmp_path)) == (2, [], [])
    assert "nope" in err and "s1" in err  # and what does exist


def test_summary_of_a_feasible_scenario(run, scenarios) -> None:
    scenario = scenarios["s1"]
    model = Model(
        [DOWN, eth(scenario)], [schedule(days_of(scenario, k)) for k in ("broken", "clean")]
    )
    code, out, _ = run(model, "--scenarios", "s1")
    assert code == 0
    for expected in (
        "status: feasible", "destination: ETH", "rounds: 2", "14,015 of 38,000",
        "ran 2,665 of 8,000", "logical calls: 3", "answers from the cache: 0", "exit code: 0",
        "budget model-x (low)", "itinerary model-x (low)",
    ):
        assert expected in out, expected
    lines = [line for line in out.splitlines() if line.startswith("- request ")]
    assert [line.rsplit(", ", 1)[1] for line in lines] == ["503", *["answered"] * 3]


def test_summary_of_an_infeasible_scenario(run, scenarios) -> None:
    model = Model(*_s4(scenarios["s4"]), [narrative()])
    code, out, _ = run(model, "--scenarios", "s4")
    assert code == 0
    for expected in (
        "status: infeasible", "alternative 1: ETH, relaxes abroad_only, total 14,015 of 17,000",
        "alternative 2: LON, relaxes budget, total 26,120 of 17,000",
        "alternative 3: ATH, relaxes passport, total ", "narrative: model",
    ):
        assert expected in out, expected


def test_finished_scenario_is_skipped_and_force_replays_the_cache(
    run, scenarios, sleeps
) -> None:
    assert run(good(scenarios["s1"]), "--scenarios", "s1")[0] == 0
    code, out, _ = run(Model(), "--scenarios", "s1")
    assert code == 0 and "already finished" in out and "exit code: 0" in out

    code, out, _ = run(Model(), "--scenarios", "s1", "--force")
    assert code == 0 and "answers from the cache: 2" in out and "logical calls: 0" in out

    model = good(scenarios["s1"])
    code, out, _ = run(model, "--scenarios", "s1", "--force", "--no-cache")
    assert code == 0 and len(model.calls) == 2 and "answers from the cache: 0" in out
    assert sleeps == []


def test_no_wait_next_to_a_skipped_scenario(run, scenarios, sleeps) -> None:
    run(good(scenarios["s1"]), "--scenarios", "s1")
    assert run(good(scenarios["s3"]), "--scenarios", "s1", "s3")[0] == 0
    assert sleeps == []


# --- failures ---

CONTINUES = {
    errors.ERR_OUTPUT_REJECTED: 1,
    errors.ERR_ALTERNATIVES_INSUFFICIENT: 1,
    errors.ERR_NOT_CONVERGED: 1,
    errors.ERR_LLM_OUTPUT_TRUNCATED: 1,
    errors.ERR_LLM_SCHEMA_VIOLATION: 1,
    errors.ERR_CIRCUIT_BREAKER_TRIPPED: 2,
}
STOPS = {
    errors.ERR_LLM_API_TRANSIENT: 2,
    errors.ERR_RETRY_LIMIT: 2,
    errors.ERR_DAILY_QUOTA: 2,
    errors.ERR_LLM_API_FATAL: 2,
}
SETUP = {errors.ERR_CONFIG_MISSING_KEY, errors.ERR_WORLD_SCHEMA_INVALID}


def test_the_table_covers_every_error_code() -> None:
    known = {value for name, value in vars(errors).items() if name.startswith("ERR_")}
    assert known == {*CONTINUES, *STOPS, *SETUP}


@pytest.mark.parametrize(("error", "expected"), [*CONTINUES.items(), *STOPS.items()])
def test_std_59_exit_code_and_stop_rule_of_every_error(
    run, monkeypatch, tmp_path, error, expected
) -> None:
    ran: list[str] = []

    def fake(client, world, scenario, out_dir, runs_dir, force=False):
        ran.append(scenario.scenario_id)
        if len(ran) == 1:
            return RunResult(
                scenario.scenario_id, error_code=error, message="why", saved=tmp_path / "saved"
            )
        return RunResult(scenario.scenario_id, skipped=True)

    monkeypatch.setattr(cli, "run_scenario", fake)
    code, out, _ = run(Model(), "--scenarios", "s1", "s2", "s3")

    assert code == expected
    assert error in out and "why" in out and "saved" in out
    stopped = error in STOPS
    assert ran == (["s1"] if stopped else ["s1", "s2", "s3"])
    assert ("not run: s2, s3" in out) is stopped


def test_std_59_the_highest_code_wins(run, scenarios) -> None:
    s1, s3 = scenarios["s1"], scenarios["s3"]
    broken = [schedule(days_of(s1, "broken"))] * 3
    model = Model([eth(s1), eth(s3)], [*broken, schedule(days_of(s3, "clean"))])
    code, out, _ = run(model, "--scenarios", "s1", "s3")
    assert code == 1 and "ERR_NOT_CONVERGED" in out
    assert out.count("exit code: 1") == out.count("exit code: 0") == 1

    code, out, _ = run(
        Model([eth(s1), QUOTA], broken), "--scenarios", "s1", "s3", "--force", "--no-cache"
    )
    assert code == 2 and "ERR_DAILY_QUOTA" in out


@pytest.mark.parametrize("failure", [[QUOTA], [DOWN] * 3])
def test_std_59_failed_narrative_writes_the_output_and_stops_the_rest(
    run, scenarios, tmp_path, failure
) -> None:
    code, out, _ = run(
        Model(*_s4(scenarios["s4"]), failure), "--scenarios", "s4", "s1"
    )
    assert code == 2 and "not run: s1" in out
    assert files(tmp_path) == pair("s4")
    assert "narrative: template (ERR_" in out

    code, out, _ = run(
        Model(*_s4(scenarios["s4"]), failure), "--scenarios", "s4", "--force", "--no-cache"
    )
    assert code == 0 and "not run" not in out
    assert "narrative: template (ERR_" in out  # also when nothing is left to stop


def test_a_rejected_narrative_answer_does_not_stop_the_rest(run, scenarios, tmp_path) -> None:
    s4, s1 = scenarios["s4"], scenarios["s1"]
    budget, itinerary = _s4(s4)
    model = Model(
        [*budget, eth(s1)], [*itinerary, schedule(days_of(s1, "clean"))], [narrative("בלי שאלה")]
    )
    code, out, _ = run(model, "--scenarios", "s4", "s1")
    assert code == 0 and "narrative: template (0 question marks)" in out
    assert len(files(tmp_path)) == 4


def test_missing_key_is_a_configuration_error(run, monkeypatch, scenarios) -> None:
    monkeypatch.delenv("GEMINI_API_KEY")
    model = good(scenarios["s1"])
    code, _, err = run(model, "--scenarios", "s1")
    assert (code, model.calls) == (2, []) and "ERR_CONFIG_MISSING_KEY" in err


def test_a_broken_scenario_file_stops_before_any_call(
    run, scenarios, tmp_path, monkeypatch
) -> None:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    shutil.copy(SCENARIO_DIR / "s1.json", folder)
    (folder / "s9.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "SCENARIOS_DIR", folder)
    model = good(scenarios["s1"])
    code, _, err = run(model)
    assert (code, model.calls) == (2, []) and "ERR_WORLD_SCHEMA_INVALID" in err


def test_an_output_that_cannot_be_written_stops_the_run(run, scenarios, tmp_path) -> None:
    (tmp_path / "out").write_text("a file, not a folder", encoding="utf-8")
    model = good(scenarios["s1"], scenarios["s3"])
    code, out, _ = run(model, "--scenarios", "s1", "s3")
    assert code == 2 and "not run: s3" in out and "cannot write" in out
    assert len(model.calls) == 2


def test_help_explains_the_cache_flags(capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["run", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--force" in text and "do not read saved answers, but save the new ones" in text


def test_the_key_never_reaches_the_summary(run, scenarios) -> None:
    failure = RuntimeError("bad key test-key")
    code, out, err = run(Model([failure]), "--scenarios", "s1")
    assert code == 2 and "ERR_LLM_API_FATAL" in out
    assert "test-key" not in out + err


def test_written_files_are_what_the_official_validator_reads(run, scenarios, tmp_path) -> None:
    run(good(scenarios["s1"]), "--scenarios", "s1")
    plan = json.loads((tmp_path / "out" / "trip_plan_s1.json").read_text(encoding="utf-8"))
    assert plan["scenario_id"] == "s1" and plan["status"] == "feasible"


def test_a_setting_that_is_not_a_number_is_a_configuration_error(
    run, monkeypatch, scenarios
) -> None:
    monkeypatch.setenv("LLM_TIMEOUT_SEC", "ten minutes")
    model = good(scenarios["s1"])
    code, _, err = run(model, "--scenarios", "s1")
    assert (code, model.calls) == (2, []) and "ten minutes" in err

"""`python -m src.cli run` (STD-59). No live call."""

from __future__ import annotations

import json
import re
import shutil
import socket
from pathlib import Path

import pytest

from src import cli, errors
from src.cache import ResponseCache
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

    def fake(client, world, scenario, out_dir, runs_dir, force=False, saved_only=False):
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


# --- `--demo` (STD-64) ---

SDK_GENERATE = LLMClient._sdk_generate


@pytest.fixture
def saved(run, scenarios, monkeypatch, tmp_path) -> Path:
    """Answers of s1 and s4 as `demo_cache/`, and the files of the run that saved them."""
    with monkeypatch.context() as patch:
        patch.delenv("GEMINI_MODEL")
        budgets, itineraries = _s4(scenarios["s4"])
        model = Model(
            [eth(scenarios["s1"]), *budgets],
            [schedule(days_of(scenarios["s1"], "clean")), *itineraries],
            [narrative()],
        )
        assert run(model, "--scenarios", "s1", "s4")[0] == 0
    (tmp_path / "runs" / "cache").rename(tmp_path / "demo_cache")
    monkeypatch.setattr(cli, "DEMO_CACHE", tmp_path / "demo_cache")
    return tmp_path / "demo_cache"


@pytest.fixture
def demo(monkeypatch, capsys):
    """The real client with no key: a missing answer reaches the check before the network."""

    def refuse(*_, **__):
        raise AssertionError("the demo read the settings")

    def _demo(*argv: str) -> tuple[int, str, str]:
        monkeypatch.setattr(LLMClient, "_sdk_generate", SDK_GENERATE)
        monkeypatch.setattr(cli, "load_config", refuse)
        monkeypatch.setenv("LLM_THINKING_LEVEL", "high")
        code = cli.main(["run", "--demo", *argv])
        return code, *capsys.readouterr()

    return _demo


def _forget(cache: Path, field: str) -> None:
    """Deletes the saved answers that have this field."""
    found = [p for p in cache.iterdir() if field in json.loads(p.read_text(encoding="utf-8"))]
    assert found
    for path in found:
        path.unlink()


def test_std_64_demo_gives_the_same_files_from_any_folder(
    saved, demo, monkeypatch, tmp_path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    before = sorted(p.name for p in saved.iterdir())
    for _ in range(2):  # it never skips a finished scenario
        code, out, _ = demo("--scenarios", "s1", "s4")
        assert code == 0 and "- request " not in out and "already finished" not in out
        assert "answers from the cache: 2" in out and "answers from the cache: 7" in out
    folder = tmp_path / "runs" / "demo"
    assert sorted(p.name for p in folder.iterdir()) == files(tmp_path)
    for name in files(tmp_path):
        assert (folder / name).read_bytes() == (tmp_path / "out" / name).read_bytes()
    assert sorted(p.name for p in saved.iterdir()) == before
    assert list(elsewhere.iterdir()) == []


def test_std_64_demo_cache_is_next_to_the_code() -> None:
    project = Path(cli.__file__).resolve().parents[1]
    assert cli.DEMO_CACHE == project / "demo_cache" and cli.DEMO_CACHE.is_absolute()


@pytest.mark.parametrize("worked_before", [False, True])
@pytest.mark.parametrize(
    ("field", "sid"), [("question_for_human", "s4"), ("days", "s1"), ("days", "s4")]
)
def test_std_64_missing_answer_fails_and_leaves_no_output(
    saved, demo, tmp_path, caplog, field, sid, worked_before
) -> None:
    folder = tmp_path / "runs" / "demo"
    if worked_before:
        assert demo("--scenarios", sid)[0] == 0
        assert sorted(p.name for p in folder.iterdir()) == pair(sid)
    _forget(saved, field)
    code, out, err = demo("--scenarios", sid)
    assert code == 2 and errors.ERR_LLM_API_FATAL in out and "- request " not in out
    assert "do not match" in err
    assert "template" not in out + err + caplog.text  # none was used
    assert not folder.exists() or list(folder.iterdir()) == []


@pytest.mark.parametrize("place", ["{0}", "{0}/inside", "../outputs", "../outputs/../outputs"])
def test_std_64_demo_refuses_the_submitted_folder(
    saved, demo, monkeypatch, tmp_path, place
) -> None:
    submitted, project = tmp_path / "outputs", tmp_path / "project"
    submitted.mkdir()
    project.mkdir()
    (submitted / "trip_plan_s1.json").write_text("submitted", encoding="utf-8")
    monkeypatch.setattr(cli, "OUTPUTS_DIR", submitted)
    monkeypatch.chdir(project)
    code, out, err = demo("--scenarios", "s1", "--out", place.format(submitted))
    assert code == 2 and "===" not in out and "--demo" in err
    assert [p.name for p in submitted.iterdir()] == ["trip_plan_s1.json"]
    assert (submitted / "trip_plan_s1.json").read_text(encoding="utf-8") == "submitted"


@pytest.mark.parametrize(
    ("argv", "reason"),
    [(("s1", "--no-cache"), "--no-cache"), (("s1", "nowhere"), "unknown scenarios: nowhere")],
)
def test_std_64_a_refused_demo_removes_nothing(saved, demo, tmp_path, argv, reason) -> None:
    assert demo("--scenarios", "s1")[0] == 0
    folder = tmp_path / "runs" / "demo"
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    code, out, err = demo("--scenarios", *argv)
    assert code == 2 and "===" not in out and reason in err
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    assert sorted(before) == pair("s1")


def test_std_64_the_real_saved_answers_give_the_submitted_outputs(
    demo, monkeypatch, tmp_path
) -> None:
    """The real `demo_cache/`: enough for all four scenarios, and with no file left unused."""

    def no_network(*_, **__):
        raise AssertionError("the demo tried to use the network")

    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, no_network)
    for name in ("create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, no_network)
    used: set[str] = set()
    read = ResponseCache.get

    def get(cache: ResponseCache, key: str) -> str | None:
        answer = read(cache, key)
        if answer is not None:
            used.add(f"{key}.json")
        return answer

    monkeypatch.setattr(ResponseCache, "get", get)
    code, out, _ = demo()
    assert code == 0 and "- request " not in out
    assert len(used) == 16 and used == {p.name for p in cli.DEMO_CACHE.iterdir()}
    folder = tmp_path / "runs" / "demo"
    names = sorted(name for sid in cli.scenario_files() for name in pair(sid))
    assert len(names) == 8 and sorted(p.name for p in folder.iterdir()) == names
    for name in names:  # as JSON: git may change the line endings
        written, submitted = (
            json.loads((where / name).read_text(encoding="utf-8"))
            for where in (folder, cli.OUTPUTS_DIR)
        )
        assert written == submitted, name

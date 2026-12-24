"""`python -m src.cli agent` (STD-55). No live call."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from src import cli
from src.agents.base import render_prompt
from src.errors import ERR_LLM_OUTPUT_TRUNCATED, TripQuestError
from src.llm_client import LLMClient
from src.models import ComplianceInput, ItineraryProposal, LogisticsProposal
from src.tools.agent_inputs import build_budget_input, build_itinerary_input
from tests.helpers import eth_draft, stage1_overlap_draft


@pytest.fixture(autouse=True)
def no_local_env(monkeypatch, tmp_path) -> None:
    """The developer's own .env must not decide a test."""
    monkeypatch.setattr(cli, "ENV_FILE", tmp_path / "missing.env")
    monkeypatch.setattr(cli, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr("src.llm_client.time.sleep", lambda _: None)
    for name in ("MODEL_BUDGET", "MODEL_ITINERARY", "LLM_THINKING_LEVEL", "LLM_TIMEOUT_SEC"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "model-x")


class Server:
    """Stands in for the SDK call, so the CLI builds its own client as in real use."""

    def __init__(self, monkeypatch) -> None:
        self.replies: list[Any] = []
        self.prompts: list[str] = []
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
        monkeypatch.setattr(LLMClient, "_sdk_generate", self._generate)

    def _generate(self, prompt: str, **_: Any) -> str:
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def server(monkeypatch) -> Server:
    return Server(monkeypatch)


def _logistics(scenario) -> LogisticsProposal:
    draft = eth_draft(scenario)
    keep = {k: getattr(draft, k) for k in ("destination", "traveler_ids", "transport", "lodging")}
    return LogisticsProposal(**keep, summary_he="נימוק")


def _case(name, world, scenarios):
    """(input, a valid answer or None)."""
    if name == "budget":
        return build_budget_input(world, scenarios["s1"]), _logistics(scenarios["s1"])
    if name == "itinerary":
        seen = build_itinerary_input(world, scenarios["s1"], _logistics(scenarios["s1"]))
        return seen, ItineraryProposal(days=[], summary_he="לוח")
    return ComplianceInput(scenario=scenarios["s3"], draft=stage1_overlap_draft()), None


def _run(tmp_path, name: str, text: str):
    """(exit code, output path)."""
    source, target = tmp_path / "in.json", tmp_path / "out.json"
    source.write_text(text, encoding="utf-8")
    argv = ["agent", "--name", name, "--input", str(source), "--output", str(target)]
    return cli.main(argv), target


@pytest.mark.parametrize("name", ["budget", "itinerary"])
def test_std_55_llm_agent_reads_the_file_and_writes_only_the_schema(
    world, scenarios, tmp_path, capsys, server, name
) -> None:
    seen, answer = _case(name, world, scenarios)
    server.replies = [answer.model_dump_json()]
    code, target = _run(tmp_path, name, seen.model_dump_json(indent=2))

    assert code == 0
    assert server.prompts == [render_prompt(f"{name}_propose", seen)]
    assert not (tmp_path / "runs").exists()
    text = target.read_text(encoding="utf-8")
    assert json.loads(text) == answer.model_dump(mode="json")
    assert answer.summary_he in text  # Hebrew, not \u escapes
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []
    summary = capsys.readouterr().out
    thinking = {"budget": "low", "itinerary": "medium"}[name]
    for expected in (name, "model-x", thinking, "logical calls: 1"):
        assert expected in summary


def test_std_55_compliance_needs_no_key_and_makes_no_call(
    world, scenarios, tmp_path, capsys
) -> None:
    seen, _ = _case("compliance", world, scenarios)
    source, target = tmp_path / "in.json", tmp_path / "out.json"
    source.write_text(seen.model_dump_json(), encoding="utf-8")

    argv = ["agent", "--name", "compliance", "--input", str(source), "--output", str(target)]
    assert cli.main(argv) == 0

    report = json.loads(target.read_text(encoding="utf-8"))
    assert (len(report["hard_violations"]), len(report["quality_notes"])) == (5, 12)
    summary = capsys.readouterr().out
    assert "code only" in summary and "logical calls: 0" in summary


@pytest.mark.parametrize("text", ["not json", "{}", '{"extra": 1}'])
@pytest.mark.parametrize("name", ["budget", "itinerary", "compliance"])
def test_std_55_bad_input_is_a_schema_failure_without_a_call(tmp_path, server, name, text) -> None:
    code, target = _run(tmp_path, name, text)
    assert (code, target.exists(), server.prompts) == (1, False, [])


class Busy(Exception):
    status_code = 503


TRUNCATED = TripQuestError(ERR_LLM_OUTPUT_TRUNCATED, "cut off", raw='{"destina')


@pytest.mark.parametrize(
    ("replies", "expected", "raw"),
    [
        (['{"wrong": 1}'], 1, '{"wrong": 1}'),  # one request: no silent schema repair
        (["not json"], 1, "not json"),
        ([TRUNCATED], 2, '{"destina'),
        ([RuntimeError("down")], 2, None),
        ([Busy()] * 3, 2, None),
    ],
)
def test_std_55_failure_keeps_the_old_output_and_the_raw_answer(
    world, scenarios, tmp_path, capsys, server, replies, expected, raw
) -> None:
    (tmp_path / "out.json").write_text("first attempt", encoding="utf-8")
    server.replies = [*replies, "one request too many"]
    code, target = _run(tmp_path, "budget", _case("budget", world, scenarios)[0].model_dump_json())

    assert (code, len(server.prompts)) == (expected, len(replies))
    assert target.read_text(encoding="utf-8") == "first attempt"
    saved = [f.read_text(encoding="utf-8") for f in (tmp_path / "runs").glob("agent/budget_*")]
    assert saved == ([raw] if raw else [])
    printed = capsys.readouterr()
    assert "logical calls: 1" in printed.out and "ERR_LLM" in printed.err


def test_std_55_a_retry_after_a_busy_server_is_visible(
    world, scenarios, tmp_path, capsys, server
) -> None:
    seen, answer = _case("budget", world, scenarios)
    server.replies = [Busy(), answer.model_dump_json()]
    assert _run(tmp_path, "budget", seen.model_dump_json())[0] == 0
    printed = capsys.readouterr().out
    assert "http retries: 1" in printed and "http errors: 503" in printed


def _request_lines(printed: str) -> list[str]:
    return [line for line in printed.splitlines() if line.startswith("- request ")]


def test_std_55_every_request_has_a_line_also_after_a_final_failure(
    world, scenarios, tmp_path, capsys, server
) -> None:
    seen, answer = _case("budget", world, scenarios)
    server.replies = [Busy(), answer.model_dump_json(), *[Busy()] * 3]
    expected = [(0, ["503", "answered"]), (2, ["503"] * 3)]
    for code, outcomes in expected:
        assert _run(tmp_path, "budget", seen.model_dump_json())[0] == code
        lines = _request_lines(capsys.readouterr().out)
        assert len(lines) == len(outcomes)
        for number, (line, outcome) in enumerate(zip(lines, outcomes, strict=True), start=1):
            assert re.fullmatch(rf"- request {number}: \d+\.\d seconds, {outcome}", line)


def test_std_55_missing_key_and_missing_file_are_configuration_errors(
    world, scenarios, tmp_path, capsys
) -> None:
    source = tmp_path / "in.json"
    argv = ["agent", "--name", "budget", "--input", str(source), "--output", str(tmp_path / "o")]
    assert cli.main(argv) == 2
    source.write_text(_case("budget", world, scenarios)[0].model_dump_json(), encoding="utf-8")
    assert cli.main(argv) == 2
    assert "ERR_CONFIG_MISSING_KEY" in capsys.readouterr().err
    assert not (tmp_path / "o").exists()


def test_summary_reports_the_tokens_of_every_answer() -> None:
    from src.llm_client import CallRecord

    client = LLMClient(generate_fn=lambda prompt, **_: "")
    client.call_records.append(CallRecord("m", "low", "STOP", 11, None, 5))
    text = cli.run_summary("budget", client, 1.25)
    assert "STOP" in text and "11 / not reported / 5" in text

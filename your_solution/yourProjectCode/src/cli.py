"""Command line entry point: `python -m src.cli agent ...` and `run ...` (SPEC §4)."""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from src.agents import budget_agent, compliance_agent, itinerary_agent
from src.cache import ResponseCache
from src.config import DEFAULT_MODEL, AppConfig, load_config
from src.errors import (
    ERR_ALTERNATIVES_INSUFFICIENT,
    ERR_DAILY_QUOTA,
    ERR_LLM_API_FATAL,
    ERR_LLM_API_TRANSIENT,
    ERR_LLM_OUTPUT_TRUNCATED,
    ERR_LLM_SCHEMA_VIOLATION,
    ERR_NOT_CONVERGED,
    ERR_OUTPUT_REJECTED,
    ERR_RETRY_LIMIT,
    TripQuestError,
)
from src.llm_client import LLMClient
from src.models import BudgetInput, ComplianceInput, ItineraryInput
from src.orchestrator.runs import output_paths
from src.orchestrator.summary import call_lines, model_lines, scenario_summary
from src.orchestrator.travel_agent import run_scenario
from src.world import WorldRepository, load_scenario

PROJECT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT / ".env"
RUNS_DIR = PROJECT / ".runs"  # git-ignored
DEMO_CACHE = PROJECT / "demo_cache"  # in git: the answers behind the submitted outputs
OUTPUTS_DIR = PROJECT.parent / "outputs"
SCENARIOS_DIR = PROJECT.parents[1] / "instructions_and_data" / "scenarios"
OK, SCHEMA_FAILURE, CONFIG_OR_API_ERROR = 0, 1, 2
# `run` (SPEC §4). Any other error code is CONFIG_OR_API_ERROR.
TO_INVESTIGATE = {
    ERR_OUTPUT_REJECTED,
    ERR_ALTERNATIVES_INSUFFICIENT,
    ERR_NOT_CONVERGED,
    ERR_LLM_OUTPUT_TRUNCATED,
    ERR_LLM_SCHEMA_VIOLATION,
}
# The next scenario would call the same server and fail too.
STOPS_THE_REST = {ERR_LLM_API_TRANSIENT, ERR_RETRY_LIMIT, ERR_DAILY_QUOTA, ERR_LLM_API_FATAL}
INPUTS = {"budget": BudgetInput, "itinerary": ItineraryInput, "compliance": ComplianceInput}
LLM_AGENTS = {"budget": budget_agent.propose, "itinerary": itinerary_agent.propose}


def run_summary(name: str, client: LLMClient | None, seconds: float) -> str:
    """Run details for agent.md. They never go into the output file."""
    lines = [f"agent: {name}", f"date: {date.today().isoformat()}", f"seconds: {seconds:.1f}"]
    if client is None:
        lines += ["model: none, code only", "logical calls: 0"]
    else:
        model, thinking = client.settings_for(name)
        lines += [
            f"model: {model}",
            f"thinking level: {thinking}",
            f"logical calls: {client.logical_calls}",
            f"http retries: {client.http_retries}",
            f"http errors: {', '.join(client.http_errors) or 'none'}",
        ]
        lines += call_lines(client)
    return "\n".join(f"- {line}" for line in lines)


def _write(path: Path, answer: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(answer.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def _save_raw(name: str, raw: str) -> Path:
    path = RUNS_DIR / "agent" / f"{name}_{datetime.now():%Y%m%d_%H%M%S_%f}_raw.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw, encoding="utf-8", newline="\n")
    return path


def _agent(args: argparse.Namespace) -> int:
    try:
        text = args.input.read_text(encoding="utf-8")
        seen = INPUTS[args.name].model_validate_json(text)
    except ValidationError as exc:
        print(f"invalid input for {args.name}: {exc}", file=sys.stderr)
        return SCHEMA_FAILURE
    except (OSError, UnicodeDecodeError) as exc:
        print(f"cannot read the input: {exc}", file=sys.stderr)
        return CONFIG_OR_API_ERROR

    client = None
    began = time.monotonic()
    try:
        if args.name in LLM_AGENTS:
            # An isolated test must show a schema failure, not repair it (SPEC §4).
            client = LLMClient(config=load_config(ENV_FILE, require_api_key=True), schema_retries=0)
            answer = LLM_AGENTS[args.name](client, seen)
        else:
            answer = compliance_agent.review(WorldRepository.load(), seen)
        _write(args.output, answer)
        code = OK
    except TripQuestError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        if exc.raw is not None:
            print(f"raw answer saved: {_save_raw(args.name, exc.raw)}", file=sys.stderr)
        if client is None:
            return CONFIG_OR_API_ERROR
        code = SCHEMA_FAILURE if exc.code == ERR_LLM_SCHEMA_VIOLATION else CONFIG_OR_API_ERROR
    except OSError as exc:
        print(f"cannot write the output: {exc}", file=sys.stderr)
        code = CONFIG_OR_API_ERROR
    print(run_summary(args.name, client, time.monotonic() - began))
    return code


def scenario_files() -> dict[str, Path]:
    """Every scenario that exists, by name."""
    return {path.stem: path for path in sorted(SCENARIOS_DIR.glob("*.json"))}


def _demo_problem(args: argparse.Namespace, out: Path) -> str | None:
    if args.no_cache:
        return "--demo cannot be used with --no-cache"
    if out.resolve().is_relative_to(OUTPUTS_DIR.resolve()):
        return "--demo does not write to the submitted outputs. Choose another --out"
    return None


def _run(args: argparse.Namespace) -> int:
    out = args.out or (RUNS_DIR / "demo" if args.demo else OUTPUTS_DIR)
    if args.demo and (problem := _demo_problem(args, out)):
        print(problem, file=sys.stderr)
        return CONFIG_OR_API_ERROR
    available = scenario_files()
    names = list(dict.fromkeys(args.scenarios or available))
    unknown = [name for name in names if name not in available]
    if unknown or not names:
        print(
            f"unknown scenarios: {', '.join(unknown) or 'none given'}. "
            f"Available: {', '.join(available) or 'none'}",
            file=sys.stderr,
        )
        return CONFIG_OR_API_ERROR
    try:
        world = WorldRepository.load()
        scenarios = [load_scenario(available[name]) for name in names]
        if args.demo:  # the settings that the answers were saved with, and no key
            config = AppConfig(gemini_api_key=None, gemini_model=DEFAULT_MODEL, role_models={})
            for scenario in scenarios:
                for path in output_paths(out, scenario.scenario_id):
                    path.unlink(missing_ok=True)  # a failed demo must not leave older files
        else:
            config = load_config(ENV_FILE, require_api_key=True)
    except TripQuestError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return CONFIG_OR_API_ERROR
    except OSError as exc:
        print(f"cannot remove an older demo file: {exc}", file=sys.stderr)
        return CONFIG_OR_API_ERROR
    except ValueError as exc:
        print(f"a setting in .env is not valid: {exc}", file=sys.stderr)
        return CONFIG_OR_API_ERROR
    cache = DEMO_CACHE if args.demo else RUNS_DIR / "cache"
    client = LLMClient(config=config, cache=ResponseCache(cache, read=not args.no_cache))
    pause = config.inter_scenario_sleep_sec if args.sleep is None else args.sleep
    print("\n".join(f"- {line}" for line in [f"date: {date.today()}", *model_lines(client)]))

    codes = []
    for position, scenario in enumerate(scenarios):
        print(f"\n=== {scenario.scenario_id}", flush=True)
        began = time.monotonic()
        try:
            result = run_scenario(
                client, world, scenario, out, RUNS_DIR,
                force=args.force or args.demo, saved_only=args.demo,
            )
        except OSError as exc:
            print(f"- cannot write a file: {exc}\n- exit code: {CONFIG_OR_API_ERROR}")
            code, stop = CONFIG_OR_API_ERROR, True
        else:
            code = OK
            if result.error_code:
                known = result.error_code in TO_INVESTIGATE
                code = SCHEMA_FAILURE if known else CONFIG_OR_API_ERROR
            if args.demo and result.error_code == ERR_LLM_API_FATAL:
                print(
                    "the saved answers do not match this code. No request was sent",
                    file=sys.stderr,
                )
            seconds = time.monotonic() - began
            print(scenario_summary(world, scenario, result, client, seconds, code), flush=True)
            # A failed narrative still gives an output, but the server is just as unavailable.
            stop = bool({result.error_code, *result.narrative_problems} & STOPS_THE_REST)
        codes.append(code)
        rest = [s.scenario_id for s in scenarios[position + 1 :]]
        if stop and rest:
            print(f"\nnot run: {', '.join(rest)}")
            codes.append(CONFIG_OR_API_ERROR)
            break
        if rest and client.request_records:
            time.sleep(pause)
    return max(codes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    agent = commands.add_parser("agent", help="run one agent alone on a saved input")
    agent.add_argument("--name", required=True, choices=sorted(INPUTS))
    agent.add_argument("--input", required=True, type=Path)
    agent.add_argument("--output", required=True, type=Path)
    run = commands.add_parser("run", help="plan whole scenarios with the full team")
    run.add_argument("--scenarios", nargs="+", metavar="ID", help="default: every scenario file")
    run.add_argument(
        "--out", type=Path, help="default: your_solution/outputs, or .runs/demo with --demo"
    )
    run.add_argument("--sleep", type=float, help="seconds between scenarios (default: 1)")
    run.add_argument("--force", action="store_true", help="also run scenarios already finished")
    run.add_argument(
        "--no-cache",
        action="store_true",
        help="do not read saved answers, but save the new ones over them",
    )
    run.add_argument(
        "--demo",
        action="store_true",
        help="run from the saved answers in demo_cache: no key and no network",
    )
    args = parser.parse_args(argv)
    return _run(args) if args.command == "run" else _agent(args)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # Hebrew in a Windows pipe
    sys.exit(main())

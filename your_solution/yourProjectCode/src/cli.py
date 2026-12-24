"""Command line entry point: `python -m src.cli agent ...` (SPEC §4)."""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from src.agents import budget_agent, compliance_agent, itinerary_agent
from src.config import load_config
from src.errors import ERR_LLM_SCHEMA_VIOLATION, TripQuestError
from src.llm_client import LLMClient
from src.models import BudgetInput, ComplianceInput, ItineraryInput
from src.world import WorldRepository

PROJECT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT / ".env"
RUNS_DIR = PROJECT / ".runs"  # git-ignored
OK, SCHEMA_FAILURE, CONFIG_OR_API_ERROR = 0, 1, 2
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
        for number, record in enumerate(client.call_records, start=1):
            counts = (record.input_tokens, record.thinking_tokens, record.output_tokens)
            tokens = " / ".join("not reported" if n is None else str(n) for n in counts)
            lines.append(
                f"answer {number}: finish_reason {record.finish_reason}, "
                f"tokens in / thinking / out: {tokens}"
            )
        for number, request in enumerate(client.request_records, start=1):
            lines.append(f"request {number}: {request.seconds:.1f} seconds, {request.outcome}")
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    agent = commands.add_parser("agent", help="run one agent alone on a saved input")
    agent.add_argument("--name", required=True, choices=sorted(INPUTS))
    agent.add_argument("--input", required=True, type=Path)
    agent.add_argument("--output", required=True, type=Path)
    return _agent(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())

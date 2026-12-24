"""Shared runner of the LLM agents: prompt file + exact input -> validated answer."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from src.llm_client import LLMClient

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"
PLACEHOLDER = "{input_json}"

Answer = TypeVar("Answer", bound=BaseModel)


def load_prompt(name: str) -> str:
    return (PROMPTS / f"{name}.txt").read_text(encoding="utf-8")


def render_prompt(name: str, agent_input: BaseModel) -> str:
    """The input goes in as compact JSON; test_input.json keeps the readable layout."""
    before, after = load_prompt(name).split(PLACEHOLDER)
    return before + agent_input.model_dump_json() + after


def run_agent(
    client: LLMClient, role: str, prompt: str, agent_input: BaseModel, answer: type[Answer]
) -> Answer:
    return client.generate_structured(render_prompt(prompt, agent_input), answer, role=role)

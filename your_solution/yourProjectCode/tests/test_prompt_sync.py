"""The prompts quoted in the Stage 1 and Stage 4 documents match the files (STD-63)."""

from __future__ import annotations

from src.agents.base import load_prompt
from tests.conftest import REPO_ROOT
from tests.test_stage3_files import END, START

SOLUTION = REPO_ROOT / "your_solution"


def test_std_63_stage_1_document_quotes_the_prompt_file_exactly() -> None:
    text = (SOLUTION / "stage1-single-agent" / "prompt.md").read_text(encoding="utf-8")
    assert text.count("```text\n") == 1 and text.count("```") == 2
    assert text.split("```text\n")[1].split("```")[0] == load_prompt("stage1_single")


def test_std_63_stage_4_document_quotes_the_prompt_file_exactly() -> None:
    text = (SOLUTION / "stage4-travel-agent" / "travel-agent.md").read_text(encoding="utf-8")
    assert text.count(START) == text.count(END) == 1
    assert text.split(START)[1].split(END)[0] == load_prompt("infeasible_narrative")

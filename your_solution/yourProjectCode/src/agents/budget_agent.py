"""Proposes destination, transport, hotels and rooms. Rule checks belong to compliance."""

from __future__ import annotations

from src.agents.base import run_agent
from src.llm_client import LLMClient
from src.models import BudgetInput, LogisticsProposal


def propose(client: LLMClient, seen: BudgetInput) -> LogisticsProposal:
    """First proposal, or a revision when the input carries one."""
    return run_agent(client, "budget", "budget_propose", seen, LogisticsProposal)

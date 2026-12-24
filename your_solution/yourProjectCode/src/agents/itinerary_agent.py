"""Proposes the daily schedule. Rule checks belong to compliance."""

from __future__ import annotations

from src.agents.base import run_agent
from src.llm_client import LLMClient
from src.models import ItineraryInput, ItineraryProposal


def propose(client: LLMClient, seen: ItineraryInput) -> ItineraryProposal:
    """First proposal, or a revision when the input carries one."""
    return run_agent(client, "itinerary", "itinerary_propose", seen, ItineraryProposal)

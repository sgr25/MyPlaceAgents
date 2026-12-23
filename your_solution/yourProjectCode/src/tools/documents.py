"""Entry documents are derived from the destination rules, never from a model."""

from __future__ import annotations

from src.models import DocumentBooking
from src.world import WorldRepository


def build_documents(
    world: WorldRepository, destination: str, traveler_ids: list[str]
) -> list[DocumentBooking]:
    return [
        DocumentBooking(doc_id=doc_id, traveler_ids=list(dict.fromkeys(traveler_ids)))
        for doc_id in world.rules["destinations"][destination]["documents"]
    ]

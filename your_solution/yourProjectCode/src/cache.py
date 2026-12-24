"""Development cache of schema-valid LLM responses."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


class ResponseCache:
    def __init__(self, root: str | Path, read: bool = True) -> None:
        """`read=False`: always ask the model, but keep its new answers."""
        self.root = Path(root)
        self.read = read

    @staticmethod
    def key(
        model: str, prompt: str, temperature: float, schema: dict, thinking_level: str
    ) -> str:
        parts = [model, prompt, temperature, schema, thinking_level]
        material = json.dumps(parts, sort_keys=True)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def get(self, key: str) -> str | None:
        if not self.read:
            return None
        try:
            return (self.root / f"{key}.json").read_text(encoding="utf-8")
        except OSError:
            return None

    def put(self, key: str, response: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.root / f"{key}.tmp"
        temporary.write_text(response, encoding="utf-8")
        os.replace(temporary, self.root / f"{key}.json")

"""Adapter interface — adapters produce valid transcript.json files."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class Adapter(ABC):
    """Source adapters (Erowid, HN, public-domain literature, etc.) implement
    these methods. Each method's outputs feed the next.
    """

    name: str

    @abstractmethod
    def scrape(self, limit: int = 50) -> list[str]:
        """Fetch raw source documents into local storage; return list of source IDs."""

    @abstractmethod
    def curate(self, source_ids: list[str]) -> list[str]:
        """Apply hard filters and produce a worklist for LLM classification.
        Returns the IDs that pass hard filters and need LLM scoring.
        """

    @abstractmethod
    def translate_worklist(self, top_n: int = 5) -> Path:
        """Build the worklist consumed by the /translate-batch slash command.
        Returns the worklist path.
        """

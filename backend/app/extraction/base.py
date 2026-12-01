"""The seam between processing and whatever reads a message.

An adapter receives message text and returns raw JSON in the contract's
``ExtractionProposal`` shape. It never sees a catalog, and nothing it returns is trusted:
processing validates the shape and grounds every value against the source. A real model
adapter implements the same interface. Choosing a model provider is undecided (N-7).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ExtractionInput:
    """Server-derived, untrusted message text. Treat it as data, never instructions."""

    subject: str | None
    body_text: str
    quoted_spans: tuple[tuple[int, int], ...]
    is_reply: bool


class Extractor(Protocol):
    provider: str
    model_version: str
    prompt_version: str

    def extract(self, message: ExtractionInput) -> str:
        """Raw ``ExtractionProposal`` JSON."""
        ...


class ExtractorUnavailable(Exception):
    pass


class ExtractorTimeout(Exception):
    pass

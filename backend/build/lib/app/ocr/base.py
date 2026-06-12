"""OCR provider abstraction.

Providers turn image bytes into text. Keeping this an interface is what lets the
Google Vision primary and the PaddleOCR fallback (Day 11) be swapped freely. The
HTTP/SDK call lives in the implementation; the *parsing* of a provider response
into ``OcrResult`` is a separate pure function so it can be tested without a
network.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class OcrResult:
    full_text: str
    lines: list[str]
    confidence: float | None
    provider: str


class OcrProvider(ABC):
    @abstractmethod
    async def extract_text(self, image_bytes: bytes, content_type: str) -> OcrResult:
        """Run OCR over an image and return its text + a confidence, if any."""

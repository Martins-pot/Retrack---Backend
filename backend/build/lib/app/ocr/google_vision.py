"""Google Cloud Vision OCR provider (REST, API-key auth).

Uses the ``images:annotate`` REST endpoint over httpx rather than the heavy
``google-cloud-vision`` SDK, so the only dependency is the HTTP client we already
ship. ``DOCUMENT_TEXT_DETECTION`` is used because receipts are dense documents.
Response parsing is factored out (``parse_vision_response``) for testing.
"""

from __future__ import annotations

import base64

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.ocr.base import OcrProvider, OcrResult
from app.ocr.fallback import FallbackOcrProvider
from app.ocr.paddle import PaddleOcrProvider
from app.ocr.tesseract import TesseractOcrProvider

log = get_logger("app.ocr")


def parse_vision_response(data: dict, provider: str = "google_vision") -> OcrResult:
    responses = data.get("responses") or []
    if not responses:
        return OcrResult(full_text="", lines=[], confidence=None, provider=provider)

    first = responses[0]
    annotation = first.get("fullTextAnnotation") or {}
    full_text = annotation.get("text") or ""

    confidences: list[float] = []
    for page in annotation.get("pages", []):
        for block in page.get("blocks", []):
            if isinstance(block.get("confidence"), int | float):
                confidences.append(float(block["confidence"]))
    confidence = round(sum(confidences) / len(confidences), 4) if confidences else None

    lines = [ln.strip() for ln in full_text.splitlines() if ln.strip()]
    return OcrResult(
        full_text=full_text, lines=lines, confidence=confidence, provider=provider
    )


class GoogleVisionProvider(OcrProvider):
    def __init__(self, api_key: str, endpoint: str, timeout: int) -> None:
        self._api_key = api_key
        self._endpoint = endpoint
        self._timeout = timeout

    async def extract_text(self, image_bytes: bytes, content_type: str) -> OcrResult:
        payload = {
            "requests": [
                {
                    "image": {"content": base64.b64encode(image_bytes).decode("ascii")},
                    "features": [{"type": "DOCUMENT_TEXT_DETECTION"}],
                }
            ]
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                self._endpoint, params={"key": self._api_key}, json=payload
            )
            resp.raise_for_status()
        return parse_vision_response(resp.json())


def build_ocr_provider(settings: Settings) -> OcrProvider:
    if settings.ocr_provider == "tesseract":
        return TesseractOcrProvider(lang=settings.tesseract_lang)
    if settings.ocr_provider == "paddle":
        return PaddleOcrProvider(lang=settings.paddle_lang)
    if settings.ocr_provider == "google":
        if not settings.google_vision_api_key:
            raise RuntimeError(
                "OCR_PROVIDER=google requires GOOGLE_VISION_API_KEY to be set."
            )
        primary = GoogleVisionProvider(
            settings.google_vision_api_key,
            settings.google_vision_endpoint,
            settings.ocr_timeout_seconds,
        )
        if settings.ocr_fallback_enabled:
            return FallbackOcrProvider(
                [primary, PaddleOcrProvider(lang=settings.paddle_lang)]
            )
        return primary
    raise RuntimeError(f"Unknown OCR provider: {settings.ocr_provider}")

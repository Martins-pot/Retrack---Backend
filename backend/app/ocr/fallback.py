"""Fallback OCR chain.

Tries providers in order. The first to return non-empty text wins (so the
primary's result is preferred). A provider that *raises* is logged and skipped.
If every provider returns empty, the first result is returned (its low
confidence routes the receipt to ``needs_review`` downstream); if every provider
raises, the last error propagates.
"""

from __future__ import annotations

from app.core.logging import get_logger
from app.ocr.base import OcrProvider, OcrResult

log = get_logger("app.ocr.fallback")


class FallbackOcrProvider(OcrProvider):
    def __init__(self, providers: list[OcrProvider]) -> None:
        if not providers:
            raise ValueError("FallbackOcrProvider requires at least one provider.")
        self._providers = providers

    async def extract_text(self, image_bytes: bytes, content_type: str) -> OcrResult:
        first_result: OcrResult | None = None
        last_exc: Exception | None = None
        for provider in self._providers:
            name = type(provider).__name__
            try:
                result = await provider.extract_text(image_bytes, content_type)
            except Exception as exc:  # noqa: BLE001 — try the next provider.
                last_exc = exc
                log.warning("ocr_provider_failed", extra={"provider": name, "error": str(exc)})
                continue
            if first_result is None:
                first_result = result
            if result.full_text.strip():
                return result
            log.info("ocr_provider_empty", extra={"provider": name})
        if first_result is not None:
            return first_result
        raise last_exc or RuntimeError("All OCR providers failed.")

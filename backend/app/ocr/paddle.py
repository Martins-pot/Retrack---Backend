"""PaddleOCR provider (optional, local fallback).

PaddleOCR and its paddlepaddle runtime are heavy and platform-specific, so they
are an *optional* dependency (``pip install -e ".[ocr]"``). All heavy imports are
lazy — done inside the worker thread — so this module is always importable and a
clear ``RuntimeError`` is raised only if the fallback is exercised without the
extra installed. The OCR engine is built once and reused.
"""

from __future__ import annotations

from anyio import to_thread

from app.ocr.base import OcrProvider, OcrResult


class PaddleOcrProvider(OcrProvider):
    def __init__(self, lang: str = "en") -> None:
        self._lang = lang
        self._engine = None

    def _run_sync(self, image_bytes: bytes) -> OcrResult:
        try:
            import io

            import numpy as np
            from paddleocr import PaddleOCR
            from PIL import Image
        except ImportError as exc:
            raise RuntimeError(
                "PaddleOCR is not installed. Install the optional extra: "
                'pip install -e ".[ocr]"'
            ) from exc

        if self._engine is None:
            self._engine = PaddleOCR(use_angle_cls=True, lang=self._lang, show_log=False)

        image = np.array(Image.open(io.BytesIO(image_bytes)).convert("RGB"))
        raw = self._engine.ocr(image, cls=True)
        lines: list[str] = []
        confidences: list[float] = []
        for page in raw or []:
            for entry in page or []:
                text, score = entry[1]
                if text:
                    lines.append(text)
                    confidences.append(float(score))
        confidence = round(sum(confidences) / len(confidences), 4) if confidences else None
        return OcrResult(
            full_text="\n".join(lines),
            lines=lines,
            confidence=confidence,
            provider="paddleocr",
        )

    async def extract_text(self, image_bytes: bytes, content_type: str) -> OcrResult:
        return await to_thread.run_sync(self._run_sync, image_bytes)

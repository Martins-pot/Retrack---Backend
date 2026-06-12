"""Tesseract OCR provider (free, local, no API key).

The default provider. Tesseract is light and self-hosted: a small system binary
(``tesseract-ocr``) plus the ``pytesseract`` wrapper, no network and no model
downloads. Imports are lazy (done in the worker thread) so this module is always
importable and a clear ``RuntimeError`` is raised only if the dependency is
missing at run time. Per-word confidences are averaged into a 0..1 score.
"""

from __future__ import annotations

from anyio import to_thread

from app.ocr.base import OcrProvider, OcrResult


class TesseractOcrProvider(OcrProvider):
    def __init__(self, lang: str = "eng") -> None:
        self._lang = lang

    def _run_sync(self, image_bytes: bytes) -> OcrResult:
        try:
            import io

            import pytesseract
            from PIL import Image
        except ImportError as exc:
            raise RuntimeError(
                "Tesseract OCR is not available. Install the optional extra "
                '(pip install -e ".[ocr]") and the system package tesseract-ocr.'
            ) from exc

        image = Image.open(io.BytesIO(image_bytes))
        text = pytesseract.image_to_string(image, lang=self._lang)
        data = pytesseract.image_to_data(
            image, lang=self._lang, output_type=pytesseract.Output.DICT
        )
        scores = [
            int(c)
            for c in data.get("conf", [])
            if str(c).lstrip("-").isdigit() and int(c) >= 0
        ]
        confidence = round(sum(scores) / len(scores) / 100, 4) if scores else None
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return OcrResult(
            full_text=text, lines=lines, confidence=confidence, provider="tesseract"
        )

    async def extract_text(self, image_bytes: bytes, content_type: str) -> OcrResult:
        return await to_thread.run_sync(self._run_sync, image_bytes)

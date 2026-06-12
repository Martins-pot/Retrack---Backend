"""RapidOCR provider (free, local, no API key).

PaddleOCR's PP-OCR models running on ONNX Runtime — near-Paddle accuracy at a
fraction of the footprint, CPU-friendly, models bundled in the wheel (no runtime
downloads). The heavy import is lazy (worker thread) per the house pattern, so
this module is always importable and raises a clear ``RuntimeError`` only if the
provider is exercised without ``rapidocr-onnxruntime`` installed. The engine is
built once and reused. Response parsing is a pure function for offline tests.
"""

from __future__ import annotations

from anyio import to_thread

from app.ocr.base import OcrProvider, OcrResult


def parse_rapidocr_result(raw: list | None, provider: str = "rapidocr") -> OcrResult:
    """RapidOCR returns ``[[box, text, score], …]`` or ``None`` when nothing read."""
    lines: list[str] = []
    confidences: list[float] = []
    for entry in raw or []:
        text = entry[1] if len(entry) > 1 else None
        score = entry[2] if len(entry) > 2 else None
        if text and str(text).strip():
            lines.append(str(text).strip())
            if isinstance(score, int | float):
                confidences.append(float(score))
    confidence = round(sum(confidences) / len(confidences), 4) if confidences else None
    return OcrResult(
        full_text="\n".join(lines),
        lines=lines,
        confidence=confidence,
        provider=provider,
    )


class RapidOcrProvider(OcrProvider):
    def __init__(self) -> None:
        self._engine = None

    def _run_sync(self, image_bytes: bytes) -> OcrResult:
        try:
            import io

            import numpy as np
            from PIL import Image
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise RuntimeError(
                "RapidOCR is not available. Install rapidocr-onnxruntime "
                "(the Dockerfile does this for the deployed image)."
            ) from exc

        if self._engine is None:
            self._engine = RapidOCR()

        image = np.array(Image.open(io.BytesIO(image_bytes)).convert("RGB"))
        raw, _elapse = self._engine(image)
        return parse_rapidocr_result(raw)

    async def extract_text(self, image_bytes: bytes, content_type: str) -> OcrResult:
        return await to_thread.run_sync(self._run_sync, image_bytes)

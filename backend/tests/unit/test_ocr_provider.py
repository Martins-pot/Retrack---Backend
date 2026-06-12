"""Unit tests for OCR response parsing and provider construction (no network)."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.ocr.google_vision import (
    GoogleVisionProvider,
    build_ocr_provider,
    parse_vision_response,
)
from app.ocr.paddle import PaddleOcrProvider
from app.ocr.tesseract import TesseractOcrProvider

_VISION_JSON = {
    "responses": [
        {
            "fullTextAnnotation": {
                "text": "SHOPRITE LEKKI\n12/05/2026\nTOTAL  N800.00\n",
                "pages": [
                    {"blocks": [{"confidence": 0.9}, {"confidence": 0.8}]},
                ],
            }
        }
    ]
}


def test_parse_vision_response_extracts_text_lines_and_confidence():
    result = parse_vision_response(_VISION_JSON)
    assert "SHOPRITE LEKKI" in result.full_text
    assert result.lines[0] == "SHOPRITE LEKKI"
    assert result.lines[-1] == "TOTAL  N800.00"
    assert result.confidence == pytest.approx(0.85, abs=1e-6)
    assert result.provider == "google_vision"


def test_parse_vision_response_handles_empty():
    result = parse_vision_response({"responses": []})
    assert result.full_text == "" and result.lines == [] and result.confidence is None


def test_build_ocr_provider_requires_api_key():
    with pytest.raises(RuntimeError):
        build_ocr_provider(Settings(ocr_provider="google", google_vision_api_key=""))


def test_build_ocr_provider_returns_google_when_configured():
    provider = build_ocr_provider(
        Settings(ocr_provider="google", google_vision_api_key="key-123")
    )
    assert isinstance(provider, GoogleVisionProvider)


def test_build_ocr_provider_rejects_unknown():
    with pytest.raises(RuntimeError):
        build_ocr_provider(Settings(ocr_provider="mystery"))


def test_build_ocr_provider_defaults_to_tesseract_no_key():
    provider = build_ocr_provider(Settings())
    assert isinstance(provider, TesseractOcrProvider)


def test_build_ocr_provider_returns_paddle_when_selected():
    provider = build_ocr_provider(Settings(ocr_provider="paddle"))
    assert isinstance(provider, PaddleOcrProvider)

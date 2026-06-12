"""Chain builder composition + RapidOCR parsing (all offline)."""

import pytest

from app.core.config import Settings
from app.ocr.fallback import FallbackOcrProvider
from app.ocr.google_vision import GoogleVisionProvider, build_ocr_provider
from app.ocr.rapidocr import RapidOcrProvider, parse_rapidocr_result
from app.ocr.tesseract import TesseractOcrProvider


def test_chain_skips_dormant_google_without_key():
    s = Settings(app_env="local", ocr_provider="chain", google_vision_api_key="")
    provider = build_ocr_provider(s)
    assert isinstance(provider, FallbackOcrProvider)
    kinds = [type(p) for p in provider._providers]
    assert kinds == [RapidOcrProvider, TesseractOcrProvider]


def test_chain_activates_google_when_key_present():
    s = Settings(
        app_env="local", ocr_provider="chain", google_vision_api_key="k-test"
    )
    provider = build_ocr_provider(s)
    kinds = [type(p) for p in provider._providers]
    assert kinds == [GoogleVisionProvider, RapidOcrProvider, TesseractOcrProvider]


def test_chain_with_single_entry_returns_bare_provider():
    s = Settings(app_env="local", ocr_provider="chain", ocr_chain="tesseract")
    assert isinstance(build_ocr_provider(s), TesseractOcrProvider)


def test_chain_rejects_unknown_provider():
    s = Settings(app_env="local", ocr_provider="chain", ocr_chain="google,magic")
    with pytest.raises(RuntimeError, match="magic"):
        build_ocr_provider(s)


def test_parse_rapidocr_result_happy_path():
    raw = [
        [[[0, 0]], "MAMA NKECHI STORES", 0.98],
        [[[0, 1]], "TOTAL ₦4,500.00", 0.96],
        [[[0, 2]], "  ", 0.10],  # blank text is dropped
    ]
    r = parse_rapidocr_result(raw)
    assert r.lines == ["MAMA NKECHI STORES", "TOTAL ₦4,500.00"]
    assert r.full_text == "MAMA NKECHI STORES\nTOTAL ₦4,500.00"
    assert r.confidence == 0.97
    assert r.provider == "rapidocr"


def test_parse_rapidocr_result_none_means_empty():
    r = parse_rapidocr_result(None)
    assert r.full_text == "" and r.lines == [] and r.confidence is None

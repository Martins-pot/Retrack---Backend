"""Unit tests for field extraction, money/date parsing, and the sticky merge."""

from __future__ import annotations

from datetime import UTC, datetime

from app.models.receipt import Receipt
from app.ocr.base import OcrResult
from app.services.extraction_service import (
    ExtractionResult,
    ExtractionService,
    merge_extraction,
    parse_amount_to_minor,
    parse_date,
)


def test_parse_amount_to_minor_handles_separators_and_decimals():
    assert parse_amount_to_minor("₦1,200") == 120000
    assert parse_amount_to_minor("TOTAL 1,234.56") == 123456
    assert parse_amount_to_minor("USD 12.5") == 1250
    assert parse_amount_to_minor("12") == 1200
    assert parse_amount_to_minor("no digits here") is None


def test_parse_date_handles_common_formats():
    assert parse_date("Date: 12/05/2026") == datetime(2026, 5, 12, tzinfo=UTC)
    assert parse_date("2026-05-12") == datetime(2026, 5, 12, tzinfo=UTC)
    assert parse_date("5 Jan 2026") == datetime(2026, 1, 5, tzinfo=UTC)
    assert parse_date("nothing") is None


def _ocr(text: str, confidence: float | None = 0.9) -> OcrResult:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return OcrResult(full_text=text, lines=lines, confidence=confidence, provider="fake")


def test_extraction_finds_all_fields():
    text = (
        "SHOPRITE LEKKI\n"
        "12/05/2026\n"
        "Milk 500\n"
        "Bread 300\n"
        "SUBTOTAL 800\n"
        "TOTAL ₦800.00\n"
    )
    result = ExtractionService().extract(_ocr(text))
    assert result.merchant == "SHOPRITE LEKKI"
    assert result.total_minor == 80000
    assert result.currency == "NGN"
    assert result.purchased_at == datetime(2026, 5, 12, tzinfo=UTC)
    assert 0.0 < result.confidence <= 1.0


def test_extraction_prefers_total_over_subtotal():
    text = "STORE\nSUBTOTAL ₦500.00\nTOTAL ₦650.00\n"
    result = ExtractionService().extract(_ocr(text))
    assert result.total_minor == 65000


def test_extraction_total_falls_back_to_max_money_amount():
    text = "Milk ₦500.00\nBread ₦300.00\n"  # no 'total' line
    result = ExtractionService().extract(_ocr(text))
    assert result.total_minor == 50000


def test_merge_extraction_respects_sticky_fields():
    receipt = Receipt(
        user_id="u1",
        object_key="k",
        user_overridden_fields=["merchant", "total_minor"],
    )
    extraction = ExtractionResult(
        merchant="OCR Merchant",
        total_minor=99999,
        currency="NGN",
        purchased_at=datetime(2026, 5, 12, tzinfo=UTC),
        confidence=0.9,
        raw_text="...",
    )
    changes = merge_extraction(receipt, extraction)
    assert "merchant" not in changes and "total_minor" not in changes
    assert changes["currency"] == "NGN"
    assert changes["purchased_at"] == datetime(2026, 5, 12, tzinfo=UTC)


def test_merge_extraction_skips_none_values():
    receipt = Receipt(user_id="u1", object_key="k")
    extraction = ExtractionResult(
        merchant="Cafe",
        total_minor=None,
        currency=None,
        purchased_at=None,
        confidence=0.5,
        raw_text="...",
    )
    changes = merge_extraction(receipt, extraction)
    assert changes == {"merchant": "Cafe"}

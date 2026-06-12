"""Extraction v2 regressions, pinned to a real receipt.

STARBUCKS_HANOI reproduces the split-row output Apple Vision gave for the
Store-Lan Vien receipt that extracted as "NGN 1.00" (total picked from the
qty column). The lines mirror box-per-line OCR: labels and amounts separated.
"""

from app.ocr.base import OcrResult
from app.services.extraction_service import (
    ExtractionService,
    _find_total_minor,
    parse_date,
)

STARBUCKS_HANOI = [
    "Store-Lan Vien",
    "32 Hang Bai St, Hoan Kiem Dist, Hanoi, Vietnam",
    "Tel:(024) 3936 8407",
    "Date:3/18/2019",
    "Time:07:36",
    "ITEM NAME",
    "QTY",
    "AMOUNT",
    "Mon Nuoc CAFFE MOCHA G",
    "1.00",
    "88,000",
    "Subtotal",
    "80,000",
    "Total tax",
    "8,000",
    "Total",
    "88,000",
    "Cash",
    "500,000",
    "Change back (Cash)",
    "412,000",
    "Thank you!",
    "Free wifi access code:",
    "1577152971",
]


def _extract(lines):
    ocr = OcrResult(
        full_text="\n".join(lines), lines=lines, confidence=0.99, provider="test"
    )
    return ExtractionService().extract(ocr)


def test_split_row_total_is_found_not_the_qty_column():
    # Regression: was 100 (the "1.00" qty cell). Must be 88,000 → 8,800,000 minor.
    assert _find_total_minor(STARBUCKS_HANOI) == 8_800_000


def test_cash_tendered_and_change_are_never_the_total():
    # 500,000 (cash) and 412,000 (change) are larger than the real total and
    # must be excluded from both the labeled pass and the fallback.
    e = _extract(STARBUCKS_HANOI)
    assert e.total_minor == 8_800_000


def test_single_line_total_still_works():
    assert _find_total_minor(["MAMA NKECHI", "TOTAL \u20a64,500.00"]) == 450_000


def test_comma_grouped_amount_counts_as_money():
    assert _find_total_minor(["Total", "88,000"]) == 8_800_000


def test_subtotal_and_total_tax_are_not_the_total():
    lines = ["Subtotal", "80,000", "Total tax", "8,000", "Total", "88,000"]
    assert _find_total_minor(lines) == 8_800_000


def test_single_digit_month_date_parses():
    assert parse_date("Date:3/18/2019") is not None


def test_merchant_first_line_unaffected():
    assert _extract(STARBUCKS_HANOI).merchant == "Store-Lan Vien"


def test_book_cover_still_extracts_no_total():
    # The non-receipt negative case must keep returning None (needs_review).
    lines = [
        "THEBOOK",
        "The book, Research Methodology with Simplified",
        "Step-by-Step Application of SPSS Package in its",
        "second edition is a well thought out textbook on",
        "research methodology.",
    ]
    assert _find_total_minor(lines) is None

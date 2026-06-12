"""Pinned to the LIVE garbled capture b75b4d7c… (Apple Vision, row-grouped):
logo text became a mixed-script first line, and the address row carries the
phone number on the same line."""

from app.ocr.base import OcrResult
from app.services.extraction_service import ExtractionService

GARBLED = [
    "Пllly  1M",
    "Store-Lan Vien",
    "32 Hang Bat St, Hoan Kien Dist, Hanol, Vietnan  Tel:(024) 3936 8407",
    "Date:3/18/2019  Time:07:36",
    "Terminal: 0427101",
    "Partner:  Hiến Anh",
    "Cust. Name:",
    "ITEM NAME  QTY  AMOUNT",
    "Mon Nuoc CAFFE MOCHA G  1.00  88,000",
    "Subtotal  80,000",
    "Total tax  8,000",
    "Total  88,000",
    "Cash  500,000",
    "Change back (Cash)  412,000",
    "Thank you!",
]


def _extract():
    return ExtractionService().extract(
        OcrResult("\n".join(GARBLED), GARBLED, 0.97, "test")
    )


def test_garbage_logo_line_loses_to_real_merchant():
    assert _extract().merchant == "Store-Lan Vien"


def test_address_survives_merged_tel_suffix():
    addr = _extract().merchant_address or ""
    assert addr.startswith("32 Hang Bat St")
    assert "Tel" not in addr and "3936" not in addr


def test_enrichment_unchanged_on_garbled_capture():
    e = _extract()
    assert e.total_minor == 8_800_000
    assert e.tax_minor == 800_000
    assert e.reference == "0427101"
    assert len(e.line_items) == 1
    assert e.line_items[0]["name"] == "Mon Nuoc CAFFE MOCHA G"


def test_clean_first_line_receipts_unaffected():
    lines = ["MAMA NKECHI STORES", "12 Allen Avenue, Ikeja", "TOTAL \u20a64,500.00"]
    assert ExtractionService().extract(
        OcrResult("\n".join(lines), lines, 0.9, "test")
    ).merchant == "MAMA NKECHI STORES"

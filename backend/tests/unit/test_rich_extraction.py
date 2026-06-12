"""Day 12 enrichment regressions — pinned to the real Store-Lan Vien receipt."""

from app.ocr.base import OcrResult
from app.services.extraction_service import ExtractionService

GROUPED = [  # what row-grouped on-device OCR sends
    "Store-Lan Vien",
    "32 Hang Bai St, Hoan Kiem Dist, Hanoi, Vietnam",
    "Tel:(024) 3936 8407",
    "Date:3/18/2019  Time:07:36",
    "Terminal: 0427101",
    "ITEM NAME  QTY  AMOUNT",
    "Mon Nuoc CAFFE MOCHA G  1.00  88,000",
    "Subtotal  80,000",
    "Total tax  8,000",
    "Total  88,000",
    "Cash  500,000",
    "Change back (Cash)  412,000",
    "Thank you!",
]

SPLIT = [  # what box-per-line server OCR (rapidocr) sends
    "Store-Lan Vien",
    "32 Hang Bai St, Hoan Kiem Dist, Hanoi, Vietnam",
    "Tel:(024) 3936 8407",
    "Date:3/18/2019",
    "Terminal: 0427101",
    "ITEM NAME", "QTY", "AMOUNT",
    "Mon Nuoc CAFFE MOCHA G", "1.00", "88,000",
    "Subtotal", "80,000",
    "Total tax", "8,000",
    "Total", "88,000",
    "Cash", "500,000",
]


def _extract(lines):
    return ExtractionService().extract(
        OcrResult("\n".join(lines), lines, 0.99, "test")
    )


def test_grouped_rows_full_enrichment():
    e = _extract(GROUPED)
    assert e.total_minor == 8_800_000
    assert e.tax_minor == 800_000
    assert e.reference == "0427101"
    assert "32 Hang Bai St" in (e.merchant_address or "")
    assert len(e.line_items) == 1
    item = e.line_items[0]
    assert item["name"] == "Mon Nuoc CAFFE MOCHA G"
    assert item["qty"] == 1.0
    assert item["amount_minor"] == 8_800_000


def test_split_rows_still_find_item_and_tax():
    e = _extract(SPLIT)
    assert e.total_minor == 8_800_000
    assert e.tax_minor == 800_000
    assert e.reference == "0427101"
    items = e.line_items
    assert len(items) == 1 and items[0]["name"] == "Mon Nuoc CAFFE MOCHA G"
    assert items[0]["amount_minor"] == 8_800_000


def test_payment_lines_are_not_items():
    e = _extract(GROUPED)
    names = [i["name"].lower() for i in e.line_items]
    assert all("cash" not in n and "change" not in n for n in names)


def test_book_cover_yields_no_enrichment():
    lines = ["THEBOOK", "The book, Research Methodology with Simplified",
             "second edition is a well thought out textbook"]
    e = _extract(lines)
    assert e.tax_minor is None and e.line_items == [] and e.reference is None

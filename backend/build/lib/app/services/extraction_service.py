"""Field extraction — turn raw OCR text into structured receipt candidates.

Pure, deterministic, and offline-testable. Produces best-effort guesses for
merchant, total (in integer minor units), currency, and purchase date, plus a
rough confidence. ``merge_extraction`` applies candidates to a receipt while
honouring the sticky-fields rule: a field the user has hand-edited is never
overwritten by OCR.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.models.receipt import Receipt
from app.ocr.base import OcrResult

CURRENCY_SYMBOLS = {"₦": "NGN", "$": "USD", "€": "EUR", "£": "GBP"}
CURRENCY_CODES = {"NGN", "USD", "EUR", "GBP", "GHS", "KES", "ZAR"}

_AMOUNT_RE = re.compile(r"\d[\d,]*(?:\.\d{1,2})?")
_MONEY_LINE_RE = re.compile(r"[₦$€£]|\d\.\d{2}\b")
_DATE_PATTERNS: list[tuple[str, list[str]]] = [
    (r"\d{4}-\d{2}-\d{2}", ["%Y-%m-%d"]),
    (r"\d{2}/\d{2}/\d{4}", ["%d/%m/%Y", "%m/%d/%Y"]),
    (r"\d{2}-\d{2}-\d{4}", ["%d-%m-%Y"]),
    (r"\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}", ["%d %b %Y", "%d %B %Y"]),
    (r"[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}", ["%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y"]),
]
_EXTRACTABLE_FIELDS = ("merchant", "total_minor", "currency", "purchased_at")


@dataclass
class ExtractionResult:
    merchant: str | None
    total_minor: int | None
    currency: str | None
    purchased_at: datetime | None
    confidence: float
    raw_text: str


def parse_amount_to_minor(text: str) -> int | None:
    match = _AMOUNT_RE.search(text)
    if not match:
        return None
    try:
        value = Decimal(match.group(0).replace(",", ""))
    except InvalidOperation:
        return None
    return int((value * 100).to_integral_value(rounding=ROUND_HALF_UP))


def parse_date(text: str) -> datetime | None:
    for pattern, formats in _DATE_PATTERNS:
        match = re.search(pattern, text)
        if not match:
            continue
        for fmt in formats:
            try:
                return datetime.strptime(match.group(0), fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
    return None


def _find_currency(text: str) -> str | None:
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in text:
            return code
    for code in CURRENCY_CODES:
        if re.search(rf"\b{code}\b", text):
            return code
    return None


def _find_total_minor(lines: list[str]) -> int | None:
    total_lines = [
        ln for ln in lines if "total" in ln.lower() and "subtotal" not in ln.lower()
    ]
    for line in reversed(total_lines):  # grand total tends to be last
        amount = parse_amount_to_minor(line)
        if amount is not None:
            return amount
    # Fall back to the largest money-shaped amount (ignores dates/quantities).
    amounts = [
        a
        for a in (parse_amount_to_minor(ln) for ln in lines if _MONEY_LINE_RE.search(ln))
        if a is not None
    ]
    return max(amounts) if amounts else None


def _find_merchant(lines: list[str]) -> str | None:
    for line in lines:
        s = line.strip()
        if not s or parse_date(s):
            continue
        alpha = sum(c.isalpha() for c in s)
        if alpha >= 3 and not re.fullmatch(r"[\d\s.,₦$€£-]+", s):
            return s
    return lines[0] if lines else None


class ExtractionService:
    def extract(self, ocr: OcrResult) -> ExtractionResult:
        merchant = _find_merchant(ocr.lines)
        total_minor = _find_total_minor(ocr.lines)
        currency = _find_currency(ocr.full_text)
        purchased_at = parse_date(ocr.full_text)

        found = sum(
            x is not None for x in (merchant, total_minor, currency, purchased_at)
        )
        ocr_conf = ocr.confidence if ocr.confidence is not None else 0.8
        confidence = round((ocr_conf + found / 4) / 2, 3)

        return ExtractionResult(
            merchant=merchant,
            total_minor=total_minor,
            currency=currency,
            purchased_at=purchased_at,
            confidence=confidence,
            raw_text=ocr.full_text,
        )


def should_review(confidence: float, total_minor: int | None, threshold: float) -> bool:
    """A receipt needs human review if OCR confidence is low or no total was found."""
    return confidence < threshold or total_minor is None


def merge_extraction(receipt: Receipt, extraction: ExtractionResult) -> dict:
    """Changes to apply to a receipt, skipping user-overridden (sticky) fields.

    OCR fills only the fields it found and the user has not hand-edited; values
    written here are *not* marked sticky, so a later re-run can refine them.
    """
    candidates = {
        "merchant": extraction.merchant,
        "total_minor": extraction.total_minor,
        "currency": extraction.currency,
        "purchased_at": extraction.purchased_at,
    }
    overridden = set(receipt.user_overridden_fields)
    return {
        field: value
        for field, value in candidates.items()
        if field in _EXTRACTABLE_FIELDS
        and value is not None
        and field not in overridden
    }

"""Field extraction — turn raw OCR text into structured receipt candidates.

Pure, deterministic, and offline-testable. Produces best-effort guesses for
merchant, total (in integer minor units), currency, and purchase date, plus a
rough confidence. ``merge_extraction`` applies candidates to a receipt while
honouring the sticky-fields rule: a field the user has hand-edited is never
overwritten by OCR.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.models.receipt import Receipt
from app.ocr.base import OcrResult

CURRENCY_SYMBOLS = {"₦": "NGN", "$": "USD", "€": "EUR", "£": "GBP", "₫": "VND"}
CURRENCY_CODES = {"NGN", "USD", "EUR", "GBP", "GHS", "KES", "ZAR", "VND"}

_AMOUNT_RE = re.compile(r"\d[\d,]*(?:\.\d{1,2})?")
# Money-shaped: a currency symbol, a decimal amount, OR a comma-grouped amount
# ("88,000" — VND/NGN receipts often carry no decimals and no symbol).
_MONEY_LINE_RE = re.compile(r"[₦$€£₫]|\d\.\d{2}\b|\d{1,3}(?:,\d{3})+\b")
# Total labels vs lines that merely *mention* totals or carry payment amounts.
_TOTAL_LABEL_RE = re.compile(r"\b(total|amount\s+due|balance\s+due|grand\s+total)\b", re.I)
_TOTAL_EXCLUDE_RE = re.compile(r"sub\s*total|total\s+tax|tax\s+total|item|qty", re.I)
# Tendered cash / change / card lines: real amounts, but never the bill total.
_PAYMENT_LINE_RE = re.compile(r"\bcash\b|\bchange\b|tender|paid|payment|\bcard\b|visa|master", re.I)
_DATE_PATTERNS: list[tuple[str, list[str]]] = [
    (r"\d{4}-\d{2}-\d{2}", ["%Y-%m-%d"]),
    (r"\d{1,2}/\d{1,2}/\d{4}", ["%d/%m/%Y", "%m/%d/%Y"]),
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
    # Enrichment (Day 12): best-effort, None/empty when not found.
    tax_minor: int | None = None
    line_items: list[dict] = field(default_factory=list)
    reference: str | None = None
    merchant_address: str | None = None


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
    """Find the bill total, tolerating box-based OCR that splits label/amount.

    1. Labeled pass: lines matching a total label (excluding subtotal/tax/qty
       headers). If the amount isn't on the same line — Apple Vision and
       RapidOCR emit one line per text box, so "Total" and "88,000" arrive
       separately — look at the next two lines, then the previous one.
    2. Fallback: the largest money-shaped amount, EXCLUDING payment lines
       (cash tendered / change / card), which are real amounts but never the
       bill total.
    """
    def _amount_near(i: int) -> int | None:
        line = lines[i]
        amount = parse_amount_to_minor(line) if _MONEY_LINE_RE.search(line) else None
        if amount is not None:
            return amount
        for j in (i + 1, i + 2, i - 1):
            if 0 <= j < len(lines):
                neighbour = lines[j]
                if (
                    _MONEY_LINE_RE.search(neighbour)
                    and not _PAYMENT_LINE_RE.search(neighbour)
                    and not _TOTAL_EXCLUDE_RE.search(neighbour)
                ):
                    amount = parse_amount_to_minor(neighbour)
                    if amount is not None:
                        return amount
        return None

    candidates = [
        amount
        for i, ln in enumerate(lines)
        if _TOTAL_LABEL_RE.search(ln)
        and not _TOTAL_EXCLUDE_RE.search(ln)
        and not _PAYMENT_LINE_RE.search(ln)
        and (amount := _amount_near(i)) is not None
    ]
    if candidates:
        return candidates[-1]  # grand total tends to be last

    amounts = [
        a
        for ln in lines
        if _MONEY_LINE_RE.search(ln) and not _PAYMENT_LINE_RE.search(ln)
        for a in (parse_amount_to_minor(ln),)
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


_TAX_LABEL_RE = re.compile(r"\b(vat|tax)\b", re.I)
_REFERENCE_RE = re.compile(
    r"\b(?:receipt|ref|invoice|terminal|trans(?:action)?)\b\s*(?:no|num)?\s*[:#.]*\s*([A-Za-z0-9][A-Za-z0-9-]{3,})",
    re.I,
)
_ITEM_STOP_RE = re.compile(r"sub\s*total|\btotal\b|\bcash\b|\bchange\b|tender|thank", re.I)
_ITEM_HEADER_RE = re.compile(
    r"item\s*name|description|\bqty\b.*\bamount\b|^\W*qty\W*$|^\W*amount\W*$",
    re.I,
)
_TEL_RE = re.compile(r"\btel\b|\bphone\b|\bwifi\b", re.I)


def _money_tokens_minor(line: str) -> list[int]:
    """All money-shaped amounts on a line (decimals or comma-grouped), in minor."""
    tokens: list[int] = []
    for m in re.finditer(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+\.\d{1,2}", line):
        amount = parse_amount_to_minor(m.group(0))
        if amount is not None:
            tokens.append(amount)
    return tokens


def _prefer_clean_merchant(lines: list[str], current: str | None) -> str | None:
    """OCR sometimes reads decorative logo text as a garbage first line
    (mixed-script, e.g. 'Пllly  1M' from a coffee-chain siren logo). Prefer
    the first of the top lines whose letters are plain ASCII and plentiful;
    fall back to the original pick when nothing qualifies."""
    for ln in (x.strip() for x in lines[:3] if x.strip()):
        if _TEL_RE.search(ln) or parse_date(ln) or _money_tokens_minor(ln):
            continue
        ascii_alpha = sum(1 for c in ln if c.isalpha() and ord(c) < 128)
        exotic_alpha = sum(1 for c in ln if c.isalpha() and ord(c) >= 128)
        if ascii_alpha >= 4 and exotic_alpha == 0:
            return ln
    return current


def _find_tax_minor(lines: list[str]) -> int | None:
    for i, ln in enumerate(lines):
        if not _TAX_LABEL_RE.search(ln):
            continue
        tokens = _money_tokens_minor(ln)
        if tokens:
            return tokens[-1]
        # split-row OCR: amount in the adjacent box
        for j in (i + 1, i - 1):
            if 0 <= j < len(lines) and not _TAX_LABEL_RE.search(lines[j]):
                neighbour = _money_tokens_minor(lines[j])
                if neighbour and not _PAYMENT_LINE_RE.search(lines[j]):
                    return neighbour[-1]
    return None


def _find_reference(lines: list[str]) -> str | None:
    for ln in lines:
        m = _REFERENCE_RE.search(ln)
        if m and not parse_date(m.group(1)):
            return m.group(1)
    return None


def _find_merchant_address(lines: list[str], merchant: str | None) -> str | None:
    """The line(s) right under the merchant that look like a street address.
    Tolerates OCR merging address + phone into one row by stripping the
    Tel/Phone suffix, and anchors after wherever the merchant line sits."""
    if not lines:
        return None
    start = 0
    if merchant:
        for i, ln in enumerate(lines[:3]):
            if ln.strip() == merchant:
                start = i + 1
                break
    collected: list[str] = []
    for ln in lines[start : start + 4]:
        s_ = re.split(r"\btel\b|\bphone\b", ln, flags=re.IGNORECASE)[0].strip(" ,;-")
        if not s_ or parse_date(s_) or _money_tokens_minor(s_):
            if collected:
                break
            continue
        has_digit = any(c.isdigit() for c in s_)
        alpha = sum(c.isalpha() for c in s_)
        if has_digit and alpha >= 3 and s_ != merchant:
            collected.append(s_)
            if len(collected) == 2:
                break
        elif collected:
            break
    return ", ".join(collected)[:160] or None


def _find_line_items(lines: list[str]) -> list[dict]:
    """Purchased items: lines (or split-row groups) carrying a trailing amount,
    scanned until the totals/payment region. Best-effort; capped at 25."""
    items: list[dict] = []
    i = 0
    while i < len(lines) and len(items) < 25:
        ln = lines[i].strip()
        if _ITEM_STOP_RE.search(ln):
            break
        if (
            not ln
            or _ITEM_HEADER_RE.search(ln)
            or _TEL_RE.search(ln)
            or parse_date(ln)
            or _TAX_LABEL_RE.search(ln)
        ):
            i += 1
            continue
        alpha = sum(c.isalpha() for c in ln)
        tokens = _money_tokens_minor(ln)
        if alpha >= 3 and tokens:
            # name = text before the first money token on the line
            first = re.search(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+\.\d{1,2}", ln)
            name = ln[: first.start()].strip(" -.:\t") if first else ln
            qty = None
            if len(tokens) >= 2 and 0 < tokens[0] <= 999_900:  # qty like 1.00 → 100
                qty = tokens[0] / 100
            if len(name) >= 3:
                items.append({"name": name[:120], "qty": qty, "amount_minor": tokens[-1]})
            i += 1
            continue
        # split-row OCR: alpha-only name box, amounts in the following boxes
        if alpha >= 3 and not tokens and not any(c.isdigit() for c in ln):
            follow: list[int] = []
            j = i + 1
            while j < len(lines) and j <= i + 2:
                nxt = lines[j].strip()
                nxt_tokens = _money_tokens_minor(nxt)
                if nxt_tokens and sum(c.isalpha() for c in nxt) == 0:
                    follow.extend(nxt_tokens)
                    j += 1
                else:
                    break
            if follow:
                qty = follow[0] / 100 if len(follow) >= 2 and 0 < follow[0] <= 999_900 else None
                items.append({"name": ln[:120], "qty": qty, "amount_minor": follow[-1]})
                i = j
                continue
        i += 1
    return items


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

        merchant = _prefer_clean_merchant(ocr.lines, merchant)
        return ExtractionResult(
            merchant=merchant,
            total_minor=total_minor,
            currency=currency,
            purchased_at=purchased_at,
            confidence=confidence,
            raw_text=ocr.full_text,
            tax_minor=_find_tax_minor(ocr.lines),
            line_items=_find_line_items(ocr.lines),
            reference=_find_reference(ocr.lines),
            merchant_address=_find_merchant_address(ocr.lines, merchant),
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

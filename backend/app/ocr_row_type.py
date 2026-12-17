from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal


RowType = Literal["sale", "return", "exchange", "unknown"]


def classify_row_type(
    *,
    combined_text: str,
    fields: Mapping[str, Any] | None,
    raw_texts: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Classify sale/return/exchange without forcing an uncertain label.

    Negative quantity is treated as a return signal. Explicit exchange wording
    is required for exchange. Conflicting signals stay unknown and reviewable.
    """
    texts = [combined_text, *(raw_texts or [])]
    blob = " ".join(str(text) for text in texts if text).casefold()
    compact = "".join(blob.split())

    quantity_value = None
    if isinstance(fields, Mapping):
        quantity = fields.get("quantity")
        if isinstance(quantity, Mapping):
            quantity_value = quantity.get("value")

    has_exchange = "교환" in compact
    has_return_word = "반품" in compact or "반품소계" in compact
    negative_quantity = isinstance(quantity_value, int) and quantity_value < 0
    positive_quantity = isinstance(quantity_value, int) and quantity_value > 0

    reasons: list[str] = []
    if has_exchange and (has_return_word or negative_quantity):
        reasons.append("exchange_and_return_signals_conflict")
        return {
            "row_type": "unknown",
            "row_type_confidence": "uncertain",
            "review_required": True,
            "reasons": reasons,
        }

    if has_exchange:
        reasons.append("exchange_keyword_detected")
        return {
            "row_type": "exchange",
            "row_type_confidence": "likely",
            "review_required": False,
            "reasons": reasons,
        }

    if has_return_word or negative_quantity:
        if has_return_word:
            reasons.append("return_keyword_detected")
        if negative_quantity:
            reasons.append("negative_quantity_detected")
        confidence = "likely" if (has_return_word or negative_quantity) else "uncertain"
        return {
            "row_type": "return",
            "row_type_confidence": confidence,
            "review_required": False,
            "reasons": reasons,
        }

    if positive_quantity:
        reasons.append("positive_quantity_without_return_or_exchange_marker")
        return {
            "row_type": "sale",
            "row_type_confidence": "likely",
            "review_required": False,
            "reasons": reasons,
        }

    # Printed product lines with price but no return/exchange wording are sales.
    # Quantity may still be missing for review; do not force unknown.
    has_price = bool(re.search(r"\d{1,3}(?:,\d{3})+", combined_text or ""))
    has_product_option = "/" in (combined_text or "")
    if has_price and has_product_option and not has_exchange and not has_return_word:
        reasons.append("priced_product_line_without_return_or_exchange_marker")
        return {
            "row_type": "sale",
            "row_type_confidence": "likely",
            "review_required": False,
            "reasons": reasons,
        }

    reasons.append("row_type_signals_insufficient")
    return {
        "row_type": "unknown",
        "row_type_confidence": "uncertain",
        "review_required": True,
        "reasons": reasons,
    }

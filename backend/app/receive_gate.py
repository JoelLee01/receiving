"""Pre-receive validation gate: block absurd OCR qty from auto stock-in.

Parser may attempt recovery; this layer refuses auto-confirm when checks fail
so operators review instead of silently writing bad received_qty.
"""

from __future__ import annotations

from typing import Any

from .ocr_product_parser import _money_amount


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _extract_money_amounts(ocr: dict[str, Any] | None) -> list[int]:
    """Unit/total candidates from OCR raw/combined text (repaired)."""
    if not ocr:
        return []
    texts: list[str] = []
    for item in ocr.get("raw_texts") or []:
        texts.append(str(item))
    combined = str(ocr.get("combined_text") or "")
    if combined:
        texts.append(combined)
    amounts: list[int] = []
    seen: set[int] = set()
    for text in texts:
        # Prefer whole-cell money; also scan comma-grouped tokens in a line.
        direct = _money_amount(text)
        if direct is not None and abs(direct) >= 100 and direct not in seen:
            seen.add(direct)
            amounts.append(direct)
            continue
        for token in str(text).replace(",", ",").split():
            amount = _money_amount(token)
            if amount is not None and abs(amount) >= 100 and amount not in seen:
                seen.add(amount)
                amounts.append(amount)
    return amounts


def _qty_implied_by_money(amounts: list[int]) -> int | None:
    """If unit×qty=total is clear, return implied qty (1..99)."""
    if len(amounts) < 2:
        return None
    unit, total = amounts[0], amounts[-1]
    if unit == 0:
        return None
    if unit == total:
        return 1 if unit > 0 else None
    if total % unit == 0:
        inferred = total // unit
        if 1 <= abs(inferred) <= 99:
            return int(inferred)
    # Truncated total vs full unit (20,0p0→2000 vs 20000): pad total*10/100/1000.
    for scale in (10, 100, 1000):
        padded_total = abs(total) * scale
        if padded_total % abs(unit) == 0:
            inferred = padded_total // abs(unit)
            if 1 <= inferred <= 99:
                return inferred if total > 0 else -inferred
    return None


def receive_qty_ceiling(order_row: dict[str, Any] | None) -> int:
    """Max auto-receive = 발주수량 + 기존미송 (음수 없음)."""
    order_row = order_row or {}
    order_qty = _as_int(order_row.get("order_qty")) or 0
    missing_qty = _as_int(order_row.get("missing_qty")) or 0
    return max(order_qty, 0) + max(missing_qty, 0)


def validate_receive_line(
    *,
    ocr: dict[str, Any] | None,
    order_row: dict[str, Any] | None,
    proposed_qty: int | None,
) -> dict[str, Any]:
    """Validate a proposed auto-receive quantity.

    Returns:
      ok: bool — True if auto stock-in may proceed with proposed_qty
      reasons: list[str]
      ceiling: int
      money_implied_qty: int | None
    """
    reasons: list[str] = []
    ceiling = receive_qty_ceiling(order_row)
    qty = _as_int(proposed_qty)

    if qty is None:
        return {
            "ok": False,
            "reasons": ["receive_gate_qty_missing"],
            "ceiling": ceiling,
            "money_implied_qty": None,
        }

    abs_qty = abs(qty)
    money_implied = _qty_implied_by_money(_extract_money_amounts(ocr))

    # 발주+미송 상한: OCR 연결 1건이 발주를 크게 넘으면 자동 입고 금지.
    if abs_qty > ceiling:
        reasons.append("receive_gate_qty_exceeds_order_plus_misong")
        reasons.append(f"receive_gate_proposed_{abs_qty}_ceiling_{ceiling}")

    # 단가×수량≈총액: 금액이 다른 수량을 가리키면 자동 확정 거부.
    if money_implied is not None and abs(money_implied) != abs_qty:
        reasons.append("receive_gate_qty_conflicts_unit_times_total")
        reasons.append(
            f"receive_gate_ocr_qty_{abs_qty}_money_implies_{abs(money_implied)}"
        )

    ok = not reasons
    if ok:
        reasons.append("receive_gate_passed")
    return {
        "ok": ok,
        "reasons": reasons,
        "ceiling": ceiling,
        "money_implied_qty": money_implied,
    }

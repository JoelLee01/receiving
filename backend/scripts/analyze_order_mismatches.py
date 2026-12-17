"""Classify unmatched order rows vs OCR without changing match thresholds."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.main import OriginalsPath, _pdf_info
from app.ocr_review import merge_review_view
from app.order_excel import get_order_workbook
from app.order_match import (
    _norm,
    _norm_color,
    _option_key,
    _split_option,
    collect_confirmed_ocr_products,
    product_name_score,
)
from app.supplier_alias import load_alias_store, normalize_supplier_name, suppliers_equivalent


REPORT_IN = ROOT / "storage" / "results" / "full-supplier-integration.json"
REPORT_OUT = ROOT / "storage" / "results" / "order-mismatch-analysis.json"
REPORT_MD = ROOT / "storage" / "results" / "order-mismatch-analysis.md"

CAUSE_NO_JANGGI = "거래처 장끼 없음"
CAUSE_ALIAS = "거래처 별칭 미등록"
CAUSE_NO_PRODUCT = "PDF는 있으나 해당 상품 없음"
CAUSE_NAME_DIFF = "상품명 표기 차이"
CAUSE_OPTION = "색상·사이즈 불일치"
CAUSE_CODE = "상품 코드 또는 바코드 연결 문제"
CAUSE_MULTI = "여러 후보가 있어 자동 매칭 보류"
CAUSE_OTHER = "기타 원인"
CAUSE_MATCHED = "자동 매칭 성공"


def _stem_set(filenames: list[str]) -> set[str]:
    return {Path(name).stem for name in filenames}


def _best_name_among(order_name: str, products: list[dict]) -> tuple[float, dict | None]:
    best = 0.0
    best_item = None
    for item in products:
        score = product_name_score(item.get("product_name"), order_name)
        if score > best:
            best = score
            best_item = item
    return best, best_item


def classify_row(
    *,
    order_row: dict,
    usable_ocr: list[dict],
    all_ocr: list[dict],
    pdf_stems: set[str],
    alias_store: dict,
) -> dict:
    supplier = order_row.get("supplier")
    product_name = order_row.get("product_name")
    option = order_row.get("option")
    color, size = _split_option(option)
    barcode = order_row.get("barcode")

    supplier_pdfs = [
        stem
        for stem in pdf_stems
        if suppliers_equivalent(stem, supplier, alias_store)
        or _norm(stem) == _norm(supplier)
    ]

    same_supplier_all = [
        item
        for item in all_ocr
        if suppliers_equivalent(item.get("supplier"), supplier, alias_store)
    ]
    same_supplier_usable = [
        item
        for item in usable_ocr
        if suppliers_equivalent(item.get("supplier"), supplier, alias_store)
    ]

    # Soft supplier hits: OCR supplier text near order supplier but not aliased.
    soft_supplier_ocr = []
    if not same_supplier_all:
        for item in all_ocr:
            ocr_sup = str(item.get("supplier") or "")
            if not ocr_sup:
                continue
            if _norm(ocr_sup) and _norm(supplier) and (
                _norm(ocr_sup) in _norm(supplier)
                or _norm(supplier) in _norm(ocr_sup)
                or product_name_score(ocr_sup, supplier) >= 0.85
            ):
                soft_supplier_ocr.append(item)

    detail = {
        "barcode": barcode,
        "supplier": supplier,
        "product_name": product_name,
        "option": option,
        "order_qty": order_row.get("order_qty"),
    }

    # 1) No janggi PDF for this supplier at all.
    if not supplier_pdfs and not same_supplier_all and not soft_supplier_ocr:
        # Check if a similarly named PDF exists without alias.
        near_pdf = [
            stem
            for stem in pdf_stems
            if product_name_score(stem, supplier) >= 0.75
            or (_norm(stem) and _norm(supplier) and (_norm(stem) in _norm(supplier) or _norm(supplier) in _norm(stem)))
        ]
        if near_pdf:
            return {
                **detail,
                "cause": CAUSE_ALIAS,
                "evidence": {
                    "near_pdf_stems": near_pdf,
                    "note": "유사 파일명 PDF는 있으나 별칭/정규화로 연결되지 않음",
                },
            }
        return {
            **detail,
            "cause": CAUSE_NO_JANGGI,
            "evidence": {"pdf_stems_sample": sorted(pdf_stems)[:10]},
        }

    # Alias gap: soft OCR supplier exists but suppliers_equivalent is false.
    if not same_supplier_all and soft_supplier_ocr:
        return {
            **detail,
            "cause": CAUSE_ALIAS,
            "evidence": {
                "soft_ocr_suppliers": sorted(
                    {str(item.get("supplier")) for item in soft_supplier_ocr}
                ),
            },
        }

    if not same_supplier_all and supplier_pdfs:
        # PDF uploaded but no OCR product rows for that supplier (rare).
        return {
            **detail,
            "cause": CAUSE_NO_PRODUCT,
            "evidence": {"supplier_pdfs": supplier_pdfs, "note": "PDF는 있으나 OCR 상품 행 없음"},
        }

    # From here, supplier has OCR rows.
    pool = same_supplier_usable or same_supplier_all
    best_score, best = _best_name_among(str(product_name or ""), pool)
    best_all_score, best_all = _best_name_among(str(product_name or ""), same_supplier_all)

    # Code/barcode style order names (mostly digits/codes) vs OCR descriptive names.
    name_compact = _norm(product_name)
    looks_like_code = bool(re.fullmatch(r"[a-z]*\d+[a-z0-9\-]*", name_compact or "")) or (
        bool(name_compact) and name_compact.isdigit()
    )

    # Score candidates with same rules as matcher (read-only recreation).
    scored_ok = []
    scored_option_mismatch = []
    for ocr in same_supplier_usable:
        score = product_name_score(ocr.get("product_name"), product_name)
        if score < 0.75:
            continue
        option_ocr = _option_key(ocr.get("color"), ocr.get("size"))
        option_order = _option_key(color, size)
        if option_order and option_ocr and option_ocr != option_order:
            if score >= 0.92:
                scored_option_mismatch.append((score, ocr))
            continue
        scored_ok.append((score, ocr))

    exact = [item for item in scored_ok if item[0] >= 0.92]
    if len(exact) > 1:
        return {
            **detail,
            "cause": CAUSE_MULTI,
            "evidence": {
                "candidates": [
                    {
                        "product_name": item[1].get("product_name"),
                        "color": item[1].get("color"),
                        "size": item[1].get("size"),
                        "score": round(item[0], 4),
                    }
                    for item in exact[:5]
                ]
            },
        }

    if scored_option_mismatch and not scored_ok:
        top = max(scored_option_mismatch, key=lambda item: item[0])
        return {
            **detail,
            "cause": CAUSE_OPTION,
            "evidence": {
                "order_option": option,
                "ocr_product": top[1].get("product_name"),
                "ocr_color": top[1].get("color"),
                "ocr_size": top[1].get("size"),
                "name_score": round(top[0], 4),
            },
        }

    if scored_ok:
        # Would match under current rules unless already used — treat as other/ambiguous partial.
        top = scored_ok[0]
        if len(scored_ok) > 1 and top[0] < 0.92:
            return {
                **detail,
                "cause": CAUSE_MULTI,
                "evidence": {
                    "candidates": [
                        {
                            "product_name": item[1].get("product_name"),
                            "score": round(item[0], 4),
                        }
                        for item in scored_ok[:5]
                    ]
                },
            }

    # Usable OCR missing but pending OCR has similar name.
    if not same_supplier_usable and same_supplier_all:
        if best_all_score >= 0.75:
            return {
                **detail,
                "cause": CAUSE_OTHER,
                "evidence": {
                    "note": "OCR 상품은 있으나 자동확정/수량 미비로 usable 아님",
                    "best_ocr_product": (best_all or {}).get("product_name"),
                    "best_score": round(best_all_score, 4),
                    "auto_confirmable": (best_all or {}).get("auto_confirmable"),
                    "quantity": (best_all or {}).get("quantity"),
                    "review_required": (best_all or {}).get("review_required"),
                },
            }

    if looks_like_code and best_all_score < 0.75:
        return {
            **detail,
            "cause": CAUSE_CODE,
            "evidence": {
                "order_product": product_name,
                "best_ocr_product": (best_all or {}).get("product_name"),
                "best_score": round(best_all_score, 4),
                "note": "발주 상품이 코드형이고 OCR 상품명과 직접 연결되지 않음",
            },
        }

    if 0.40 <= best_all_score < 0.75:
        return {
            **detail,
            "cause": CAUSE_NAME_DIFF,
            "evidence": {
                "order_product": product_name,
                "best_ocr_product": (best_all or {}).get("product_name"),
                "best_score": round(best_all_score, 4),
                "ocr_color": (best_all or {}).get("color"),
                "ocr_size": (best_all or {}).get("size"),
            },
        }

    if best_all_score < 0.40:
        return {
            **detail,
            "cause": CAUSE_NO_PRODUCT,
            "evidence": {
                "order_product": product_name,
                "supplier_ocr_products": [
                    item.get("product_name") for item in same_supplier_all[:12]
                ],
                "best_score": round(best_all_score, 4),
            },
        }

    return {
        **detail,
        "cause": CAUSE_OTHER,
        "evidence": {
            "best_score": round(best_all_score, 4),
            "best_ocr_product": (best_all or {}).get("product_name"),
            "usable_count": len(same_supplier_usable),
            "all_count": len(same_supplier_all),
        },
    }


def main() -> None:
    integration = json.loads(REPORT_IN.read_text(encoding="utf-8"))
    order_id = integration["order"]["order_id"]
    order = get_order_workbook(order_id)

    filename_by_id = {}
    document_ids = []
    for path in sorted(OriginalsPath.glob("*__*.pdf")):
        info = _pdf_info(path)
        if str(info.filename).startswith("공급"):
            continue
        filename_by_id[info.id] = info.filename
        document_ids.append(info.id)

    pdf_stems = _stem_set(list(filename_by_id.values()))
    alias_store = load_alias_store()
    all_ocr = collect_confirmed_ocr_products(
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )
    usable_ocr = [
        item
        for item in all_ocr
        if item.get("supplier_status") == "confirmed"
        and item.get("product_name")
        and item.get("quantity") is not None
        and item.get("row_type") in {"sale", "return", "exchange"}
        and (
            item.get("confirmed")
            or item.get("auto_confirmable")
            or item.get("auto_accepted")
            or item.get("decision") == "auto_confirmable"
        )
        and not item.get("review_required")
    ]

    # Recompute match statuses lightly for report consistency.
    from app.order_match import match_order_to_ocr

    match = match_order_to_ocr(
        order_id=order_id,
        document_ids=document_ids,
        filename_by_id=filename_by_id,
    )

    rows_out = []
    cause_counts: Counter[str] = Counter()
    by_supplier: dict[str, Counter[str]] = defaultdict(Counter)

    # Reference table stays order-row oriented; runtime matching is janggi→order.
    linked_by_excel: dict[int, dict] = {}
    for item in match.get("matches") or []:
        order_row = item.get("order_row") or {}
        excel_row = order_row.get("excel_row")
        if excel_row is None:
            continue
        linked_by_excel[int(excel_row)] = item

    for order_row in order.get("rows") or []:
        excel_row = order_row.get("excel_row")
        item = linked_by_excel.get(int(excel_row)) if excel_row is not None else None
        status = (item or {}).get("status") or "unmatched"
        if item and status == "matched":
            cause = CAUSE_MATCHED
            row = {
                "barcode": order_row.get("barcode"),
                "supplier": order_row.get("supplier"),
                "product_name": order_row.get("product_name"),
                "option": order_row.get("option"),
                "order_qty": order_row.get("order_qty"),
                "cause": cause,
                "match_status": status,
                "match_reasons": (item or {}).get("reasons"),
                "match_score": (item or {}).get("match_score"),
                "note": "janggi_linked",
            }
        elif item and status == "review_required" and "multiple_exact_option_matches" in (
            (item or {}).get("reasons") or []
        ):
            row = {
                "barcode": order_row.get("barcode"),
                "supplier": order_row.get("supplier"),
                "product_name": order_row.get("product_name"),
                "option": order_row.get("option"),
                "order_qty": order_row.get("order_qty"),
                "cause": CAUSE_MULTI,
                "match_status": status,
                "match_reasons": item.get("reasons"),
                "note": "janggi_link_review",
            }
            cause = CAUSE_MULTI
        else:
            classified = classify_row(
                order_row=order_row,
                usable_ocr=usable_ocr,
                all_ocr=all_ocr,
                pdf_stems=pdf_stems,
                alias_store=alias_store,
            )
            # No janggi for this order option is expected and not an auto-error.
            if classified["cause"] == CAUSE_NO_JANGGI:
                classified = {
                    **classified,
                    "note": "order_only_not_auto_error",
                }
            row = {
                **classified,
                "match_status": status,
                "match_reasons": (item or {}).get("reasons"),
                "note": classified.get("note") or "order_row_reference",
            }
            cause = classified["cause"]

        rows_out.append(row)
        cause_counts[cause] += 1
        by_supplier[str(row.get("supplier") or "?")][cause] += 1

    unmatched_rows = [row for row in rows_out if row["cause"] != CAUSE_MATCHED]
    priority = [
        {"cause": CAUSE_ALIAS, "count": cause_counts[CAUSE_ALIAS], "why": "별칭만 등록하면 즉시 후보 진입"},
        {"cause": CAUSE_NAME_DIFF, "count": cause_counts[CAUSE_NAME_DIFF], "why": "상품명 정규화/동의어 사전으로 개선 가능"},
        {"cause": CAUSE_CODE, "count": cause_counts[CAUSE_CODE], "why": "바코드·사입코드 매핑 테이블 필요"},
        {"cause": CAUSE_OPTION, "count": cause_counts[CAUSE_OPTION], "why": "색상 별칭 확장(검/블랙 등) — 자동확정은 옵션 일치 시에만"},
        {"cause": CAUSE_NO_PRODUCT, "count": cause_counts[CAUSE_NO_PRODUCT], "why": "OCR 예외 검수 또는 장끼 누락 확인"},
        {"cause": CAUSE_NO_JANGGI, "count": cause_counts[CAUSE_NO_JANGGI], "why": "해당 거래처 PDF 수집 필요"},
        {"cause": CAUSE_MULTI, "count": cause_counts[CAUSE_MULTI], "why": "UI 수동 선택 — 임계값 완화 금지"},
        {"cause": CAUSE_OTHER, "count": cause_counts[CAUSE_OTHER], "why": "개별 사례 확인"},
    ]
    priority = [item for item in priority if item["count"] > 0]

    payload = {
        "order_id": order_id,
        "order_filename": integration["order"]["filename"],
        "order_rows": len(order.get("rows") or []),
        "matched": cause_counts[CAUSE_MATCHED],
        "unmatched_or_review": len(unmatched_rows),
        "cause_counts": dict(cause_counts),
        "improvement_priority": priority,
        "by_supplier": {
            supplier: dict(counter) for supplier, counter in sorted(by_supplier.items())
        },
        "rows": rows_out,
        "notes": [
            "장끼 중심: 발주 행이 장끼에 없다고 자동 오류/미송으로 보지 않음",
            "성능 지표는 발주 전체 매칭률이 아니라 장끼 추출·연결·자동입고·예외검수를 본다",
            "자동 매칭 임계값/옵션 충돌 규칙은 변경하지 않음",
            "분석 전용 스크립트이며 발주 원본·OCR 원본을 수정하지 않음",
        ],
        "janggi_centric_summary": {
            "janggi_usable_rows": (match.get("summary") or {}).get("janggi_usable_rows")
            or (match.get("summary") or {}).get("usable_ocr"),
            "janggi_linked_to_order": (match.get("summary") or {}).get("janggi_linked_to_order")
            or (match.get("summary") or {}).get("matched"),
            "janggi_order_link_rate": (match.get("summary") or {}).get("janggi_order_link_rate"),
            "janggi_unlinked": (match.get("summary") or {}).get("janggi_unlinked"),
            "order_rows_not_in_janggi": (match.get("summary") or {}).get("order_rows_not_in_janggi"),
        },
    }
    REPORT_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    janggi = payload["janggi_centric_summary"]
    lines = [
        "# 장끼 중심 연결 분석 (발주 행 원인 분류 참고)",
        "",
        f"- 발주 파일: `{integration['order']['filename']}`",
        f"- 장끼 사용 가능 행: **{janggi.get('janggi_usable_rows')}**",
        f"- 장끼→발주 연결: **{janggi.get('janggi_linked_to_order')}** (연결률 {janggi.get('janggi_order_link_rate')})",
        f"- 장끼 미연결: **{janggi.get('janggi_unlinked')}**",
        f"- 발주에만 있는 행(오류 아님): **{janggi.get('order_rows_not_in_janggi')}**",
        f"- 참고용 발주 행: {payload['order_rows']} / 연결됨 {payload['matched']} / 발주측 미연결·보류 {payload['unmatched_or_review']}",
        "",
        "## 발주 행 기준 원인별 건수 (참고 — 자동 오류 아님)",
        "",
        "| 원인 | 건수 |",
        "|---|---:|",
    ]
    for cause, count in cause_counts.most_common():
        if cause == CAUSE_MATCHED:
            continue
        lines.append(f"| {cause} | {count} |")
    lines.extend(["", "## 다음 개선 우선순위", ""])
    for index, item in enumerate(priority, start=1):
        lines.append(f"{index}. **{item['cause']}** ({item['count']}건) — {item['why']}")
    lines.extend(["", "## 거래처별 요약", ""])
    for supplier, counter in sorted(by_supplier.items()):
        parts = ", ".join(f"{cause} {count}" for cause, count in counter.most_common() if cause != CAUSE_MATCHED)
        matched = counter.get(CAUSE_MATCHED, 0)
        if parts:
            lines.append(f"- **{supplier}**: 매칭 {matched} / {parts}")
    REPORT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({
        "order_rows": payload["order_rows"],
        "matched": payload["matched"],
        "unmatched_or_review": payload["unmatched_or_review"],
        "cause_counts": payload["cause_counts"],
        "report_json": str(REPORT_OUT),
        "report_md": str(REPORT_MD),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

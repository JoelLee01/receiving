"""Compare backup parser vs current option_text_repair on live janggi OCR.

Read-only: does not write PDFs/OCR/reviews/learning/orders. Writes a report only.
Does not add parsing rules.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import time
from collections import Counter
from copy import deepcopy
from pathlib import Path
from types import ModuleType
from typing import Any

BackendPath = Path(__file__).resolve().parents[1]
RepoPath = BackendPath.parent
sys.path.insert(0, str(BackendPath))

from app.color_aliases import resolve_color
from app.ocr_batch import get_document_status
from app.ocr_product_rows import generate_product_row_candidates
from app.ocr_product_validation import validate_product_row
from app.ocr_review import load_review, merge_review_view
from app.ocr import get_ocr_page
from app.ocr_batch import find_latest_successful_run
from app.option_match_memory import suggest_order_option_candidates
from app.order_excel import list_order_workbooks, get_order_workbook
from app.supplier_alias import suppliers_equivalent
from app.ocr_structure import _order_rows_for_supplier
from app import ocr_product_parser as new_parser

STATUS_DIR = BackendPath / "storage" / "results" / "ocr-status"
REPORT_DIR = BackendPath / "storage" / "results"
BACKUP_PARSER = (
    RepoPath / "backups" / "option-glue-fix-20261216-141851" / "ocr_product_parser.py"
)

COLOR_WORDS = (
    "다크브라운|다크베이지|연베이지|연핑크|카키베이지|블랙크림|"
    "블랙|화이트|베이지|핑크|네이비|그레이|브라운|아이보리|크림|"
    "블루|레드|그린|카키|오트밀|차콜|모카|라벤더|소라|검정|먹색|밤색|곤색"
)
SIZE_RE = re.compile(
    r"(FREE|ONE\s*SIZE|OS|F|XS|S|M|L|XL|[2-9]XL|44|55|66|77|88)$", re.I
)


def load_old_parser() -> ModuleType:
    src = BACKUP_PARSER.read_text(encoding="utf-8")
    # Backup uses relative imports; rewrite for standalone exec under app package.
    src = src.replace("from .color_aliases import resolve_color", "from app.color_aliases import resolve_color")
    module = ModuleType("app._old_ocr_product_parser_verify")
    module.__file__ = str(BACKUP_PARSER)
    exec(compile(src, str(BACKUP_PARSER), "exec"), module.__dict__)
    return module


def field_value(fields: dict[str, Any] | None, name: str) -> Any:
    if not fields:
        return None
    item = fields.get(name) or {}
    return item.get("value")


def classify_raw(raw_texts: list[str], combined: str) -> list[str]:
    texts = list(raw_texts or [])
    blob = " ".join(texts) if texts else (combined or "")
    tags: list[str] = []
    if "／" in blob:
        tags.append("fullwidth_slash")
    for text in texts + ([combined] if combined else []):
        t = (text or "").replace("／", "/")
        compact = t.replace(" ", "")
        if re.search(rf"[가-힣A-Za-z0-9)\]]({COLOR_WORDS})(/|$)", compact) and not re.search(
            rf"/({COLOR_WORDS})", compact
        ):
            # nameCOLOR or nameCOLOR/size without slash before color
            if re.search(rf"[가-힣A-Za-z0-9)\]]({COLOR_WORDS})", compact):
                if "/" not in compact or re.search(rf"[가-힣A-Za-z0-9)\]]({COLOR_WORDS})/", compact):
                    tags.append("name_color_glued")
        compact_ns = compact.replace(" ", "")
        if re.search(rf"({COLOR_WORDS})(FREE|F|XS|S|M|L|XL|[2-9]XL)", compact_ns, re.I) and not re.search(
            rf"({COLOR_WORDS})/(FREE|F|XS|S|M|L|XL|[2-9]XL)", compact_ns, re.I
        ):
            tags.append("color_size_glued")
        if re.search(r"(?i)(?:^|/)([A-Za-z]{0,6}-?\d{2,6}(?:-\d+)?)(X?)(BK|BLACK|WH|BE|BL|NV)(/|$)", compact):
            if re.search(r"(?i)\d(?:X)?(?:BK|BLACK|WH|BE|BL|NV)(?:/|$)", compact):
                tags.append("style_color_code_glued")
        if re.search(r"(카키베이지|다크브라운|다크베이지|블랙크림|연베이지|연핑크)", compact):
            tags.append("compound_color")
        if "/" not in t.replace("／", "/") and re.search(r"[가-힣A-Za-z]", t) and not re.fullmatch(
            r"-?\d{1,3}(?:,\d{3})+", t.strip()
        ):
            # product-ish text without slash — mark only once at row level below
            pass
    # row-level slash absence on primary product text
    productish = [t for t in texts if re.search(r"[A-Za-z가-힣]", t or "") and not re.fullmatch(r"-?\d{1,3}(?:,\d{3})+.*", (t or "").strip())]
    if productish and all("/" not in (t or "").replace("／", "/") for t in productish):
        tags.append("no_slash")
    if not tags:
        tags.append("normal_or_already_split")
    return list(dict.fromkeys(tags))


def top_order_match(
    *,
    order_id: str | None,
    supplier: str | None,
    product_name: Any,
    color: Any,
    size: Any,
) -> dict[str, Any] | None:
    if not order_id or not supplier:
        return None
    try:
        payload = suggest_order_option_candidates(
            order_id=order_id,
            supplier=supplier,
            product_name=None if product_name is None else str(product_name),
            color=None if color is None else str(color),
            size=None if size is None else str(size),
            limit=3,
            browse_all=False,
            search=None,
        )
    except Exception:
        return None
    cands = payload.get("candidates") or []
    if not cands:
        return None
    top = cands[0]
    return {
        "score": top.get("score"),
        "product_name": top.get("product_name"),
        "option": top.get("option"),
        "excel_row": top.get("excel_row"),
        "linked_likely": float(top.get("score") or 0) >= 0.80,
        "strong_candidate": float(top.get("score") or 0) >= 0.70,
    }


def preferred_order_id() -> str | None:
    books = list_order_workbooks()
    if not books:
        return None
    preferred = next((b for b in books if re.search(r"완료|발주", str(b.get("filename") or ""))), None)
    return str((preferred or books[-1]).get("order_id"))


def safety_flags(old: dict[str, Any], new: dict[str, Any], raw: list[str]) -> list[str]:
    flags: list[str] = []
    old_n, new_n = old.get("product_name"), new.get("product_name")
    old_c, new_c = old.get("color"), new.get("color")
    old_s, new_s = old.get("size"), new.get("size")
    blob = " ".join(raw or [])

    # Product name wrongly shortened to leave a color that appears mid-name as substring only
    if old_n and new_n and old_n != new_n and new_c:
        # If new color string still appears inside remaining product name → suspicious
        if str(new_c) in str(new_n).replace(" ", ""):
            flags.append("color_still_inside_product_name")
        # Aggressive chop: new name much shorter and color not in original as trailing glue
        if len(str(new_n)) < max(2, len(str(old_n)) // 2):
            flags.append("aggressive_name_shorten")

    # dark brown / brown
    if old_c and "다크브라운" in str(old_c) and new_c == "브라운":
        flags.append("darkbrown_collapsed_to_brown")
    if new_c == "브라운" and "다크브라운" in blob.replace(" ", "") and "다크브라운" not in str(old_c or ""):
        # only flag if raw had 다크브라운 but result is plain brown
        if "다크브라운" in blob.replace(" ", "") or "다크브라문" in blob.replace(" ", ""):
            if new_c == "브라운":
                flags.append("darkbrown_collapsed_to_brown")

    # cream / white
    if resolve_color(old_c) == "크림" and new_c == "화이트":
        flags.append("cream_collapsed_to_white")
    if "크림" in blob and new_c == "화이트" and "화이트" not in blob and "흰" not in blob:
        flags.append("cream_collapsed_to_white")

    # BL → B + L
    if any(re.search(r"(?i)(?:^|/)BL(?:/|$)", (t or "").replace("／", "/")) for t in raw):
        if new_c in {"B", "b"} or (new_s in {"L", "l"} and old_s is None and old_c and "BL" in str(old_c).upper()):
            flags.append("bl_split_to_b_and_l")
        if new_c == "B" and new_s == "L":
            flags.append("bl_split_to_b_and_l")

    # Invented option not from OCR surfaces
    if new_c and str(new_c) not in blob.replace(" ", "") and resolve_color(new_c):
        # canonical may differ from OCR alias (검정→블랙) — allowed if alias of something in blob
        surfaces = re.findall(COLOR_WORDS, blob.replace(" ", ""))
        ok = False
        for surface in surfaces:
            if resolve_color(surface) == resolve_color(new_c) or surface == str(new_c):
                ok = True
                break
        # also style codes BK etc.
        if re.search(r"(?i)\b(?:BK|BLACK|WH|BE|BL|NV|GR|BR)\b", blob):
            if resolve_color(re.search(r"(?i)BK|BLACK|WH|BE|BL|NV|GR|BR", blob).group(0)) == resolve_color(new_c):
                ok = True
        if not ok and new.get("option_split", {}).get("method") == "order_option_unique":
            # order-assisted may map to order spelling — record separately, not invent
            flags.append("color_from_order_option")
        elif not ok and str(new_c) not in {"블랙", "화이트", "베이지", "블루", "네이비", "그레이", "브라운", "아이보리", "크림", "핑크", "오트밀", "차콜", "모카", "카키", "카키베이지", "먹색", "다크브라운", "다크베이지"}:
            flags.append("possible_invented_color")

    return list(dict.fromkeys(flags))


def decision_for(fields: dict[str, Any], supplier_confirmed: bool) -> dict[str, Any]:
    validation = validate_product_row(
        fields=fields,
        row_candidate_status="candidate",
        is_product_row_candidate=True,
        supplier_confirmed=supplier_confirmed,
        source_verified=False,
        size_not_applicable=True,
        existing_review_reasons=[],
    )
    return {
        "decision": validation.get("decision"),
        "auto_confirmable": bool(validation.get("auto_confirmable")),
        "review_required": bool(validation.get("review_required")),
    }


def main() -> None:
    assert BACKUP_PARSER.is_file(), f"missing backup parser: {BACKUP_PARSER}"
    old_mod = load_old_parser()
    order_id = preferred_order_id()
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    rows_out: list[dict[str, Any]] = []
    type_counter: Counter[str] = Counter()
    safety_counter: Counter[str] = Counter()

    confirmed_overlay_ok = 0
    confirmed_overlay_conflict = 0
    confirmed_checked = 0

    for status_path in sorted(STATUS_DIR.glob("*.json")):
        status = json.loads(status_path.read_text(encoding="utf-8"))
        if status.get("status") != "success":
            continue
        document_id = str(status.get("document_id") or status_path.stem)
        filename = status.get("filename")
        run = find_latest_successful_run(document_id, dpi=200, source="rendered")
        if not run:
            continue
        run_id = run.get("run_id") or run.get("id")
        if not run_id:
            # find_latest may return path-like dict
            run_id = status.get("run_id")
        try:
            page = get_ocr_page(str(run_id), document_id, 200, "rendered", 1)
        except Exception:
            # fallback: status may store run_id
            run_id = status.get("latest_run_id") or status.get("run_id")
            if not run_id:
                continue
            try:
                page = get_ocr_page(str(run_id), document_id, 200, "rendered", 1)
            except Exception:
                continue
        page_data = page.get("result")
        if not isinstance(page_data, dict):
            continue

        view = merge_review_view(
            document_id=document_id,
            filename=filename,
            dpi=200,
            source="rendered",
            page_number=1,
        )
        supplier = view.get("supplier_display_name")
        supplier_confirmed = view.get("supplier_status") == "confirmed"
        order_rows = _order_rows_for_supplier(supplier)
        review = load_review(document_id) or {}
        review_rows = review.get("rows") or {}

        candidates = generate_product_row_candidates(page_data)
        view_by_id = {
            row.get("row_id"): row
            for row in (view.get("rows") or [])
            if row.get("row_candidate_status") == "candidate"
        }

        for candidate in candidates:
            if candidate.get("is_product_row_candidate") is not True:
                continue
            row_id = candidate.get("row_id")
            raw_texts = list(candidate.get("raw_texts") or [])
            combined = str(candidate.get("combined_text") or "")
            tags = classify_raw(raw_texts, combined)
            for tag in tags:
                type_counter[tag] += 1

            old_parsed = old_mod.parse_product_row_candidate(deepcopy(candidate))
            new_parsed = new_parser.parse_product_row_candidate(
                deepcopy(candidate),
                order_option_rows=order_rows,
            )
            old_fields = old_parsed.get("fields") or {}
            new_fields = new_parsed.get("fields") or {}
            old_vals = {
                "product_name": field_value(old_fields, "product_name"),
                "color": field_value(old_fields, "color"),
                "size": field_value(old_fields, "size"),
            }
            new_vals = {
                "product_name": field_value(new_fields, "product_name"),
                "color": field_value(new_fields, "color"),
                "size": field_value(new_fields, "size"),
            }
            split = new_parsed.get("option_split") or {}
            changed = old_vals != new_vals
            repaired = bool(split.get("repaired"))

            old_decision = decision_for(old_fields, supplier_confirmed)
            new_decision = decision_for(new_fields, supplier_confirmed)
            old_match = top_order_match(
                order_id=order_id,
                supplier=supplier,
                product_name=old_vals["product_name"],
                color=old_vals["color"],
                size=old_vals["size"],
            )
            new_match = top_order_match(
                order_id=order_id,
                supplier=supplier,
                product_name=new_vals["product_name"],
                color=new_vals["color"],
                size=new_vals["size"],
            )

            flags = safety_flags(
                {**old_vals, "option_split": {}},
                {**new_vals, "option_split": split},
                raw_texts,
            )
            for flag in flags:
                safety_counter[flag] += 1

            # Confirmed overlay must win in merge_review_view
            overlay = review_rows.get(row_id) or {}
            if overlay.get("user_status") == "confirmed":
                confirmed_checked += 1
                merged_row = view_by_id.get(row_id) or {}
                merged_fields = merged_row.get("fields") or {}
                conflict = False
                for key in ("product_name", "color", "size", "quantity"):
                    ov = ((overlay.get("fields") or {}).get(key) or {}).get("value")
                    mv = ((merged_fields.get(key) or {}).get("value") if isinstance(merged_fields.get(key), dict) else None)
                    if ov not in (None, "") and mv != ov:
                        conflict = True
                if conflict:
                    confirmed_overlay_conflict += 1
                else:
                    confirmed_overlay_ok += 1

            # Heuristic error buckets for changed rows (needs human spot-check list)
            name_error = False
            color_error = False
            size_error = False
            if repaired or changed:
                if "aggressive_name_shorten" in flags or "color_still_inside_product_name" in flags:
                    name_error = True
                if any(
                    f in flags
                    for f in (
                        "darkbrown_collapsed_to_brown",
                        "cream_collapsed_to_white",
                        "bl_split_to_b_and_l",
                        "possible_invented_color",
                    )
                ):
                    color_error = True
                # size error: BL split or size appeared from nowhere when old had color containing size wrongly fixed is OK
                if "bl_split_to_b_and_l" in flags:
                    size_error = True

            rows_out.append(
                {
                    "document_id": document_id,
                    "filename": filename,
                    "supplier": supplier,
                    "row_id": row_id,
                    "raw_texts": raw_texts,
                    "combined_text": combined,
                    "types": tags,
                    "old": {**old_vals, **old_decision, "order_match": old_match},
                    "new": {
                        **new_vals,
                        **new_decision,
                        "order_match": new_match,
                        "option_split": {
                            "confidence": split.get("confidence"),
                            "method": split.get("method"),
                            "repaired": repaired,
                            "reasons": split.get("reasons") or [],
                            "candidates": (split.get("candidates") or [])[:5],
                        },
                    },
                    "changed": changed,
                    "boundary_restored": repaired and changed,
                    "safety_flags": flags,
                    "suspected_name_error": name_error,
                    "suspected_color_error": color_error,
                    "suspected_size_error": size_error,
                    "user_status": overlay.get("user_status") or "unreviewed",
                }
            )

    total = len(rows_out)
    restored = sum(1 for r in rows_out if r["boundary_restored"])
    changed = sum(1 for r in rows_out if r["changed"])
    name_err = sum(1 for r in rows_out if r["suspected_name_error"])
    color_err = sum(1 for r in rows_out if r["suspected_color_error"])
    size_err = sum(1 for r in rows_out if r["suspected_size_error"])
    old_auto = sum(1 for r in rows_out if r["old"]["auto_confirmable"])
    new_auto = sum(1 for r in rows_out if r["new"]["auto_confirmable"])
    old_review = sum(1 for r in rows_out if r["old"]["review_required"])
    new_review = sum(1 for r in rows_out if r["new"]["review_required"])
    old_link = sum(1 for r in rows_out if (r["old"].get("order_match") or {}).get("linked_likely"))
    new_link = sum(1 for r in rows_out if (r["new"].get("order_match") or {}).get("linked_likely"))
    link_gained = sum(
        1
        for r in rows_out
        if (r["new"].get("order_match") or {}).get("linked_likely")
        and not (r["old"].get("order_match") or {}).get("linked_likely")
    )
    link_lost = sum(
        1
        for r in rows_out
        if (r["old"].get("order_match") or {}).get("linked_likely")
        and not (r["new"].get("order_match") or {}).get("linked_likely")
    )
    strong_gained = sum(
        1
        for r in rows_out
        if (r["new"].get("order_match") or {}).get("strong_candidate")
        and not (r["old"].get("order_match") or {}).get("strong_candidate")
    )
    score_deltas = []
    for r in rows_out:
        if not r["boundary_restored"]:
            continue
        o = (r["old"].get("order_match") or {}).get("score")
        n = (r["new"].get("order_match") or {}).get("score")
        if isinstance(o, (int, float)) and isinstance(n, (int, float)):
            score_deltas.append(round(float(n) - float(o), 4))
    unresolved_glue = [
        r
        for r in rows_out
        if any(t in r["types"] for t in ("name_color_glued", "color_size_glued", "style_color_code_glued"))
        and not r["boundary_restored"]
        and (
            r["old"]["color"] in (None, "")
            or any(
                re.search(rf"[가-힣A-Za-z0-9)\]]({COLOR_WORDS})$", str(r["old"]["product_name"] or "").replace(" ", ""))
                for _ in [0]
            )
        )
    ]

    # Regression: previously complete triple that changed to worse/missing
    regressions = []
    for r in rows_out:
        o, n = r["old"], r["new"]
        if not r["changed"]:
            continue
        if "normal_or_already_split" not in r["types"] and not r["boundary_restored"]:
            continue
        old_complete = o["product_name"] not in (None, "") and o["color"] not in (None, "")
        new_worse = (
            (o["product_name"] not in (None, "") and n["product_name"] in (None, ""))
            or (o["color"] not in (None, "") and n["color"] in (None, "") and o["color"] != n["color"])
            or (o["size"] not in (None, "") and n["size"] in (None, "") and o["size"] != n["size"])
        )
        # normal rows that changed unexpectedly
        if "normal_or_already_split" in r["types"] and r["changed"] and not r["new"]["option_split"]["repaired"]:
            # ignore canonical-only changes (오트→오트밀 already in old)
            if (o["product_name"], o["color"], o["size"]) != (n["product_name"], n["color"], n["size"]):
                # if only color canonicalization identical resolve — skip
                if resolve_color(o["color"]) == resolve_color(n["color"]) and o["product_name"] == n["product_name"] and o["size"] == n["size"]:
                    continue
                regressions.append(r)
        elif old_complete and new_worse:
            regressions.append(r)

    summary = {
        "generated_at": now,
        "backup_parser": str(BACKUP_PARSER),
        "order_id": order_id,
        "metrics": {
            "product_rows_processed": total,
            "boundary_restore_success": restored,
            "rows_changed": changed,
            "suspected_product_name_errors": name_err,
            "suspected_color_errors": color_err,
            "suspected_size_errors": size_err,
            "order_link_score_ge_0_80_old": old_link,
            "order_link_score_ge_0_80_new": new_link,
            "order_link_score_ge_0_80_gained": link_gained,
            "order_link_score_ge_0_80_lost": link_lost,
            "order_link_score_ge_0_70_gained": strong_gained,
            "restored_rows_mean_score_delta": (
                round(sum(score_deltas) / len(score_deltas), 4) if score_deltas else None
            ),
            "auto_confirmable_old": old_auto,
            "auto_confirmable_new": new_auto,
            "review_required_old": old_review,
            "review_required_new": new_review,
            "confirmed_overlays_checked": confirmed_checked,
            "confirmed_overlays_preserved": confirmed_overlay_ok,
            "confirmed_overlay_conflicts": confirmed_overlay_conflict,
            "normal_row_regressions": len(regressions),
            "unresolved_glue_rows": len(unresolved_glue),
        },
        "type_counts": dict(type_counter),
        "safety_flag_counts": dict(safety_counter),
        "notes": [
            "Old baseline = backups/option-glue-fix-20261216-141851/ocr_product_parser.py",
            "New = current app.ocr_product_parser + option_text_repair (no OCR raw mutation)",
            "Error counts are heuristic safety flags for spot-check; not human-labeled ground truth",
            "order_link_likely uses suggest_order_option_candidates score >= 0.80",
            "Confirmed user overlays checked via merge_review_view vs review sidecar",
        ],
    }

    report = {
        "summary": summary,
        "restored_rows": [r for r in rows_out if r["boundary_restored"]],
        "changed_rows": [r for r in rows_out if r["changed"]],
        "unresolved_glue_rows": [
            {
                "supplier": r["supplier"],
                "raw_texts": r["raw_texts"],
                "old": r["old"],
                "new": r["new"],
                "types": r["types"],
            }
            for r in unresolved_glue
        ],
        "safety_flagged_rows": [r for r in rows_out if r["safety_flags"]],
        "regression_rows": [
            {
                "supplier": r["supplier"],
                "raw_texts": r["raw_texts"],
                "old": r["old"],
                "new": r["new"],
                "types": r["types"],
            }
            for r in regressions
        ],
        "all_rows": rows_out,
    }

    stamp = time.strftime("%Y%m%d-%H%M%S")
    json_path = REPORT_DIR / f"option-text-repair-verify-{stamp}.json"
    md_path = REPORT_DIR / f"option-text-repair-verify-{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md = []
    md.append("# option_text_repair live verification")
    md.append("")
    md.append(f"- generated_at: `{now}`")
    md.append(f"- backup_parser: `{BACKUP_PARSER}`")
    md.append(f"- order_id: `{order_id}`")
    md.append("")
    md.append("## Metrics")
    md.append("")
    for key, value in summary["metrics"].items():
        md.append(f"- **{key}**: {value}")
    md.append("")
    md.append("## Type classification counts")
    md.append("")
    for key, value in sorted(type_counter.items(), key=lambda x: (-x[1], x[0])):
        md.append(f"- {key}: {value}")
    md.append("")
    md.append("## Safety flags")
    md.append("")
    if safety_counter:
        for key, value in sorted(safety_counter.items(), key=lambda x: (-x[1], x[0])):
            md.append(f"- {key}: {value}")
    else:
        md.append("- none")
    md.append("")
    md.append("## Boundary restored samples")
    md.append("")
    for r in report["restored_rows"][:40]:
        md.append(
            f"- `{r['supplier']}` raw={r['raw_texts']!r}  \n"
            f"  old: {r['old']['product_name']} | {r['old']['color']} | {r['old']['size']}  \n"
            f"  new: {r['new']['product_name']} | {r['new']['color']} | {r['new']['size']}  "
            f"({r['new']['option_split']['method']}, {r['new']['option_split']['confidence']})"
        )
    md.append("")
    md.append("## Regression candidates")
    md.append("")
    if regressions:
        for r in regressions[:30]:
            md.append(
                f"- `{r['supplier']}` raw={r['raw_texts']!r}  \n"
                f"  old: {r['old']['product_name']} | {r['old']['color']} | {r['old']['size']}  \n"
                f"  new: {r['new']['product_name']} | {r['new']['color']} | {r['new']['size']}"
            )
    else:
        md.append("- none detected by heuristic")
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"REPORT_JSON={json_path}")
    print(f"REPORT_MD={md_path}")


if __name__ == "__main__":
    main()

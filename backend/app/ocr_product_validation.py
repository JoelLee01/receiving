from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any, Literal


Decision = Literal["auto_confirmable", "review_required", "blocked"]
# Auto-path required fields. Missing size alone → review (옵션 불확실), not blocked.
AUTO_REQUIRED_FIELDS = ("product_name", "color", "quantity")
OPTION_FIELDS = ("size",)
BLOCKING_FIELD_STATUSES = frozenset({"missing", "uncertain"})


def validate_product_row(
    *,
    fields: Mapping[str, Any] | None,
    row_candidate_status: str,
    is_product_row_candidate: bool | None,
    supplier_confirmed: bool = False,
    source_verified: bool = False,
    size_not_applicable: bool = False,
    existing_review_reasons: Sequence[str] = (),
) -> dict[str, Any]:
    """Classify a product-row candidate for automatic receiving.

    A. auto_confirmable — required fields extracted, supplier identified, usable without
       per-row operator confirmation.
    B. review_required — partial/ambiguous data; exception queue only.
    C. blocked — not a product row / unusable.

    `source_verified` is retained for compatibility but is no longer required for
    auto confirmation. Field extraction status is the quality gate instead.
    """
    reasons = [
        reason
        for reason in existing_review_reasons
        if reason
        not in {
            "product_row_semantics_unconfirmed",
            "field_values_not_verified_against_source",
            "sale_return_context_unconfirmed",
        }
    ]
    # Drop legacy reasons that forced every row into manual review.
    reasons = list(dict.fromkeys(reasons))
    field_issues: list[dict[str, str]] = []

    if row_candidate_status == "non_product" or is_product_row_candidate is False:
        reasons.append("row_not_classified_as_product_candidate")
        return _result(
            decision="blocked",
            fields=fields,
            field_issues=field_issues,
            reasons=reasons,
        )

    if row_candidate_status == "uncertain" or is_product_row_candidate is None:
        reasons.append("product_row_boundary_uncertain")
        return _result(
            decision="review_required",
            fields=fields,
            field_issues=field_issues,
            reasons=reasons,
        )

    if not isinstance(fields, Mapping) or not fields:
        reasons.append("required_fields_not_parsed")
        return _result(
            decision="review_required",
            fields=fields,
            field_issues=field_issues,
            reasons=reasons,
        )

    for field_name in AUTO_REQUIRED_FIELDS:
        field = fields.get(field_name)
        issue = _required_field_issue(
            field_name=field_name,
            field=field if isinstance(field, Mapping) else None,
            size_not_applicable=False,
        )
        if issue is not None:
            field_issues.append(issue)
            reasons.append(issue["reason"])

    # Size is optional for auto path unless caller disables size_not_applicable.
    if not size_not_applicable:
        size_field = fields.get("size")
        size_issue = _required_field_issue(
            field_name="size",
            field=size_field if isinstance(size_field, Mapping) else None,
            size_not_applicable=False,
        )
        if size_issue is not None:
            field_issues.append(size_issue)
            reasons.append(size_issue["reason"])
            reasons.append("option_uncertain")

    if not supplier_confirmed:
        reasons.append("supplier_not_confirmed")

    reasons = list(dict.fromkeys(reasons))

    hard_missing = [issue for issue in field_issues if issue["field"] in AUTO_REQUIRED_FIELDS]
    if hard_missing:
        if any(issue["field"] == "quantity" for issue in hard_missing):
            reasons.append("quantity_not_available_for_receive")
        return _result(
            decision="review_required",
            fields=fields,
            field_issues=field_issues,
            reasons=reasons,
        )

    if not supplier_confirmed:
        return _result(
            decision="review_required",
            fields=fields,
            field_issues=field_issues,
            reasons=reasons,
        )

    if any(issue["field"] == "size" for issue in field_issues):
        return _result(
            decision="review_required",
            fields=fields,
            field_issues=field_issues,
            reasons=reasons,
        )

    return _result(
        decision="auto_confirmable",
        fields=fields,
        field_issues=field_issues,
        reasons=reasons,
    )


def _required_field_issue(
    *,
    field_name: str,
    field: Mapping[str, Any] | None,
    size_not_applicable: bool,
) -> dict[str, str] | None:
    if field_name == "size" and size_not_applicable:
        return None
    if field is None:
        return {
            "field": field_name,
            "status": "missing",
            "reason": f"{field_name}_required_field_missing",
        }

    status = field.get("status")
    value = field.get("value")
    if status in BLOCKING_FIELD_STATUSES:
        return {
            "field": field_name,
            "status": str(status),
            "reason": f"{field_name}_required_field_{status}",
        }
    if status != "extracted" or value is None or value == "":
        return {
            "field": field_name,
            "status": str(status or "missing"),
            "reason": f"{field_name}_required_field_incomplete",
        }
    if field_name == "quantity" and not isinstance(value, int):
        return {
            "field": field_name,
            "status": str(status),
            "reason": "quantity_required_field_not_integer",
        }
    return None


def _result(
    *,
    decision: Decision,
    fields: Mapping[str, Any] | None,
    field_issues: list[dict[str, str]],
    reasons: list[str],
) -> dict[str, Any]:
    return {
        "decision": decision,
        "auto_confirmable": decision == "auto_confirmable",
        "required_field_issues": deepcopy(field_issues),
        "review_required": decision != "auto_confirmable",
        "review_reasons": list(reasons),
        "fields": deepcopy(fields) if isinstance(fields, Mapping) else None,
    }

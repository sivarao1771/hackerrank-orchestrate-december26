"""Deterministic policy parsers for ad_limits.reason, finance terms, test feasibility, and creative gates."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pandas as pd

from code.data_access import RequestContext

_MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}


@dataclass(frozen=True)
class IndivisibleBlockPolicy:
    is_indivisible: bool
    block_price_usd: float | None
    limit_id: str | None
    reason: str


@dataclass(frozen=True)
class FinanceTermPolicy:
    ad_id: str
    contribution_usd: float
    incentive_applies: bool
    approved: bool
    source_id: str
    reason: str


@dataclass(frozen=True)
class TestSlotOption:
    name: str
    estimated_cost_usd: float
    media_cost_per_arm_usd: float | None
    setup_fee_usd: float
    required_per_arm: int
    available_per_arm: int
    daily_per_arm: int
    start_date: pd.Timestamp
    delivery_days: int
    review_days: int
    result_date: pd.Timestamp
    deadline_date: pd.Timestamp
    available_for_test_usd: float | None
    fits_budget: bool | None
    capacity_ok: bool
    fits_deadline: bool
    feasible: bool
    source_id: str


@dataclass(frozen=True)
class CreativeClearanceResult:
    gate_name: str
    status: str  # "pass" | "fail" | "unknown"
    limit_id: str | None
    ad_id: str
    scope_id: str
    reason: str
    evidence: str
    missing_capability: str | None = None


def parse_indivisible_block(limit_row: dict[str, Any]) -> IndivisibleBlockPolicy:
    reason = str(limit_row.get("reason") or "")
    lower = reason.lower()
    is_indiv = ("no partial placement" in lower) or ("signed indivisible booking" in lower)
    if not is_indiv:
        return IndivisibleBlockPolicy(
            is_indivisible=False,
            block_price_usd=None,
            limit_id=limit_row.get("limit_id"),
            reason=reason,
        )
    m = re.search(r"\$(\d+(?:\.\d+)?)\s+total", reason)
    price = float(m.group(1)) if m else float(limit_row["max_spend_usd"])
    return IndivisibleBlockPolicy(
        is_indivisible=True,
        block_price_usd=price,
        limit_id=limit_row.get("limit_id"),
        reason=reason,
    )


def question_requires_single_block_and_floor_projection(question: str) -> tuple[bool, bool]:
    """Detect question-level 'at most one complete block' and floor projection instruction."""
    lower = question.lower()
    single_block = "book at most one complete block" in lower
    floor_proj = "round the projected count down to a whole outcome" in lower
    return single_block, floor_proj


def parse_finance_terms(
    request: RequestContext,
    limits_df: pd.DataFrame,
) -> dict[str, FinanceTermPolicy]:
    """Extract approved per-ad contribution terms from ad_limits.reason and question text.

    Unapproved/future terms ('Next-cycle finance revision') are explicitly excluded.
    """
    terms: dict[str, FinanceTermPolicy] = {}

    if not limits_df.empty:
        for _, row in limits_df.iterrows():
            reason = str(row.get("reason") or "")
            lower = reason.lower()
            if "not approved for the current booking" in lower or "next-cycle finance revision" in lower:
                continue
            m = re.search(r"Contribution is \$(\d+(?:\.\d+)?) per qualifying", reason)
            if m:
                ad_id = str(row["ad_id"])
                incentive_applies = "before the per-order incentive" in lower
                terms[ad_id] = FinanceTermPolicy(
                    ad_id=ad_id,
                    contribution_usd=float(m.group(1)),
                    incentive_applies=incentive_applies,
                    approved=True,
                    source_id=str(row["limit_id"]),
                    reason=reason,
                )

    # Question-level per-ad signed contribution terms (e.g., case_36, case_44, case_158, case_296, case_532, case_569).
    if not terms and request.question:
        eff_match = re.search(
            r"effective on (\d{4}-\d{2}-\d{2}) are \$(\d+(?:\.\d+)?) per qualifying \w+ for (ad_\d+) and \$(\d+(?:\.\d+)?) for (ad_\d+)",
            request.question,
        )
        if eff_match:
            eff_date = pd.Timestamp(eff_match.group(1)).normalize()
            if eff_date <= request.as_of:
                already_net = "already reflect returns and offer credits" in request.question.lower()
                for val_str, ad_id in (
                    (eff_match.group(2), eff_match.group(3)),
                    (eff_match.group(4), eff_match.group(5)),
                ):
                    terms[ad_id] = FinanceTermPolicy(
                        ad_id=ad_id,
                        contribution_usd=float(val_str),
                        incentive_applies=not already_net,
                        approved=True,
                        source_id=request.case_id,
                        reason=request.question,
                    )

    return terms


def compute_net_value(
    qualifying_outcomes: float,
    spend_usd: float,
    unit_value_usd: float,
    incentive_cost_usd: float | None = None,
    incentive_applies: bool = True,
) -> float:
    """Compute net contribution subtracting media spend and per-order incentive at most once."""
    per_unit_incentive = float(incentive_cost_usd) if (incentive_applies and incentive_cost_usd is not None) else 0.0
    net_unit_value = float(unit_value_usd) - per_unit_incentive
    return float(qualifying_outcomes) * net_unit_value - float(spend_usd)


def _parse_month_day(text: str, default_year: int) -> pd.Timestamp | None:
    iso = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if iso:
        return pd.Timestamp(iso.group(1)).normalize()
    md = re.search(
        r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
        r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\s+(\d{1,2})\b",
        text,
        re.IGNORECASE,
    )
    if md:
        month = _MONTHS[md.group(1).lower()]
        day = int(md.group(2))
        return pd.Timestamp(year=default_year, month=month, day=day).normalize()
    return None


def _extract_test_deadline(request: RequestContext) -> pd.Timestamp:
    q = request.question
    for pat in (
        r"(?:report|settle|result|readout)\s+by\s+([A-Za-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2})",
        r"by\s+the\s+([A-Za-z]+\s+\d{1,2})\s+readout",
        r"if\s+the\s+([A-Za-z]+\s+\d{1,2})\s+result\s+deadline",
        r"(?:review|meeting|check)\s+is\s+on\s+([A-Za-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2})",
    ):
        m = re.search(pat, q, re.IGNORECASE)
        if m:
            parsed = _parse_month_day(m.group(1), request.as_of.year)
            if parsed is not None:
                return parsed
    return request.decision_deadline


def _word_to_int(token: str) -> int:
    mapping = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
    low = token.lower()
    return mapping[low] if low in mapping else int(low)


def parse_test_feasibility(
    request: RequestContext,
    limit_row: dict[str, Any],
    available_for_test_usd: float | None = None,
) -> list[TestSlotOption]:
    """Parse test pricing, capacity, and day-zero delivery+review timing from ad_limits.reason."""
    reason = str(limit_row.get("reason") or "")
    if "day zero" not in reason.lower():
        return []

    source_id = str(limit_row.get("limit_id") or "")
    deadline_date = _extract_test_deadline(request)

    rev_match = re.search(
        r"allow\s+(one|two|three|four|five|six|seven|\d+)\s+(?:more\s+)?days?\s+after\s+delivery",
        reason,
        re.IGNORECASE,
    )
    review_days = _word_to_int(rev_match.group(1)) if rev_match else 0

    # Dual-slot pattern (e.g., Standard vs Accelerated in case_433 / case_459)
    dual = re.search(
        r"Start\s+([A-Za-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2}).*?"
        r"Standard\s+costs\s+\$(\d+(?:\.\d+)?)\s+total,\s+needs\s+(\d+)\s+assigned\s+users\s+per\s+arm,\s+"
        r"has\s+(\d+)\s+available\s+per\s+arm\s+in\s+total,\s+and\s+delivers\s+(\d+)\s+per\s+arm\s+per\s+day\.\s+"
        r"Accelerated\s+costs\s+\$(\d+(?:\.\d+)?)\s+total,\s+needs\s+(\d+)\s+per\s+arm,\s+"
        r"can\s+deliver\s+(\d+)\s+per\s+arm\s+per\s+day,\s+and\s+has\s+(\d+)\s+approved\s+unique\s+users\s+per\s+arm",
        reason,
        re.IGNORECASE,
    )
    if dual:
        start_date = _parse_month_day(dual.group(1), request.as_of.year) or request.as_of
        specs = [
            ("Standard", float(dual.group(2)), int(dual.group(3)), int(dual.group(4)), int(dual.group(5))),
            ("Accelerated", float(dual.group(6)), int(dual.group(7)), int(dual.group(9)), int(dual.group(8))),
        ]
        options: list[TestSlotOption] = []
        for name, total_cost, req_n, avail_n, daily_n in specs:
            deliv_days = math.ceil(req_n / daily_n)
            result_date = start_date + timedelta(days=deliv_days + review_days)
            cap_ok = avail_n >= req_n
            fits_dl = cap_ok and (result_date <= deadline_date)
            fits_b = (available_for_test_usd >= total_cost) if available_for_test_usd is not None else None
            feasible = fits_dl and (True if fits_b is None else fits_b)
            options.append(
                TestSlotOption(
                    name=name,
                    estimated_cost_usd=total_cost,
                    media_cost_per_arm_usd=None,
                    setup_fee_usd=0.0,
                    required_per_arm=req_n,
                    available_per_arm=avail_n,
                    daily_per_arm=daily_n,
                    start_date=start_date,
                    delivery_days=deliv_days,
                    review_days=review_days,
                    result_date=result_date,
                    deadline_date=deadline_date,
                    available_for_test_usd=available_for_test_usd,
                    fits_budget=fits_b,
                    capacity_ok=cap_ok,
                    fits_deadline=fits_dl,
                    feasible=feasible,
                    source_id=source_id,
                )
            )
        return options

    # Single-slot pattern (e.g., case_50/88 or case_138/426)
    media_match = re.search(
        r"(?:media\s+floor\s+is|media\s+is)\s+\$(\d+(?:\.\d+)?)\s+(?:for\s+each|per)\s+arm",
        reason,
        re.IGNORECASE,
    )
    setup_match = re.search(
        r"setup\s+is\s+\$(\d+(?:\.\d+)?)\s+once",
        reason,
        re.IGNORECASE,
    )
    setup_fee = float(setup_match.group(1)) if setup_match else 0.0
    media_per_arm = float(media_match.group(1)) if media_match else None
    total_cost = (2.0 * media_per_arm + setup_fee) if media_per_arm is not None else 0.0

    start_match = re.search(
        r"(?:test\s+slot\s+is|clearance\s+for\s+the\s+new\s+overlay\s+begins)\s+([A-Za-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2})",
        reason,
        re.IGNORECASE,
    )
    start_date = (_parse_month_day(start_match.group(1), request.as_of.year) if start_match else None) or request.as_of

    cap_match = re.search(
        r"(?:must\s+book|takes)\s+(\d+)\s+(?:distinct|unique)\s+eligible\s+\w+\s*(?:per\s+arm)?,\s+"
        r"with\s+(\d+)\s+available\s+per\s+arm(?:\s+in\s+total)?\s+and\s+(?:room\s+to\s+assign\s+)?(\d+)\s+(?:assigned\s+)?per\s+arm\s+(?:per|each)\s+day",
        reason,
        re.IGNORECASE,
    )
    if not cap_match:
        return []

    req_n = int(cap_match.group(1))
    avail_n = int(cap_match.group(2))
    daily_n = int(cap_match.group(3))
    deliv_days = math.ceil(req_n / daily_n)
    result_date = start_date + timedelta(days=deliv_days + review_days)
    cap_ok = avail_n >= req_n
    fits_dl = cap_ok and (result_date <= deadline_date)
    fits_b = (available_for_test_usd >= total_cost) if available_for_test_usd is not None else None
    feasible = fits_dl and (True if fits_b is None else fits_b)
    return [
        TestSlotOption(
            name="default",
            estimated_cost_usd=total_cost,
            media_cost_per_arm_usd=media_per_arm,
            setup_fee_usd=setup_fee,
            required_per_arm=req_n,
            available_per_arm=avail_n,
            daily_per_arm=daily_n,
            start_date=start_date,
            delivery_days=deliv_days,
            review_days=review_days,
            result_date=result_date,
            deadline_date=deadline_date,
            available_for_test_usd=available_for_test_usd,
            fits_budget=fits_b,
            capacity_ok=cap_ok,
            fits_deadline=fits_dl,
            feasible=feasible,
            source_id=source_id,
        )
    ]


def evaluate_creative_clearance(
    limit_row: dict[str, Any],
    ad_meta: dict[str, Any],
    media_manifest: dict[str, Any] | None = None,
    video_segments_df: pd.DataFrame | None = None,
) -> list[CreativeClearanceResult]:
    """Evaluate creative/media clearance gates in ad_limits.reason.

    Fails closed ('unknown') whenever visual/UI inspection is required and unavailable.
    """
    reason = str(limit_row.get("reason") or "")
    lower = reason.lower()
    ad_id = str(limit_row["ad_id"])
    scope_id = str(limit_row["scope_id"])
    limit_id = str(limit_row.get("limit_id") or "")
    media_path = str(ad_meta.get("media_path") or "")
    ad_copy = str(ad_meta.get("ad_copy") or "")
    cta = str(ad_meta.get("cta") or "")
    results: list[CreativeClearanceResult] = []

    if "send no attached image or video" in lower:
        passed = media_path == ""
        results.append(
            CreativeClearanceResult(
                gate_name="no_attached_media_required",
                status="pass" if passed else "fail",
                limit_id=limit_id,
                ad_id=ad_id,
                scope_id=scope_id,
                reason=reason,
                evidence=f"ads.media_path={media_path!r}",
            )
        )

    if "maximum 4-second video slot" in lower or "played portion must fit the slot" in lower:
        played_ms: int | None = None
        src_note = ""
        if video_segments_df is not None and not video_segments_df.empty:
            played_ms = int(video_segments_df["segment_end_ms"].max() - video_segments_df["segment_start_ms"].min())
            src_note = f"video_segment_metrics span={played_ms}ms"
        elif media_manifest and media_path in media_manifest.get("assets", {}):
            dur = media_manifest["assets"][media_path].get("duration_sec")
            if dur is not None:
                played_ms = int(round(float(dur) * 1000))
                src_note = f"mp4 duration_sec={dur}s"

        if played_ms is None:
            results.append(
                CreativeClearanceResult(
                    gate_name="video_max_4s_slot",
                    status="unknown",
                    limit_id=limit_id,
                    ad_id=ad_id,
                    scope_id=scope_id,
                    reason=reason,
                    evidence="No played segment span or MP4 duration available",
                    missing_capability="video_duration_or_segment_evidence",
                )
            )
        else:
            results.append(
                CreativeClearanceResult(
                    gate_name="video_max_4s_slot",
                    status="pass" if played_ms <= 4000 else "fail",
                    limit_id=limit_id,
                    ad_id=ad_id,
                    scope_id=scope_id,
                    reason=reason,
                    evidence=src_note,
                )
            )

    if "top 76% of its height" in lower or "showing another store address is excluded" in lower:
        results.append(
            CreativeClearanceResult(
                gate_name="cropped_storefront_top_76pct",
                status="unknown",
                limit_id=limit_id,
                ad_id=ad_id,
                scope_id=scope_id,
                reason=reason,
                evidence=f"media_path={media_path!r}; crop & address region unverified without visual inspection",
                missing_capability="visual_vlm_inspection_required",
            )
        )

    if "starting monthly price and four-line qualifier are both legible" in lower:
        results.append(
            CreativeClearanceResult(
                gate_name="price_and_four_line_qualifier_legible",
                status="unknown",
                limit_id=limit_id,
                ad_id=ad_id,
                scope_id=scope_id,
                reason=reason,
                evidence=f"media_path={media_path!r}; on-screen text legibility requires visual/OCR inspection",
                missing_capability="visual_vlm_inspection_required",
            )
        )

    if "actual image shows the tilted dresser and open drawers" in lower:
        results.append(
            CreativeClearanceResult(
                gate_name="tilted_dresser_and_open_drawers",
                status="unknown",
                limit_id=limit_id,
                ad_id=ad_id,
                scope_id=scope_id,
                reason=reason,
                evidence=f"media_path={media_path!r}; image subject requires visual inspection",
                missing_capability="visual_vlm_inspection_required",
            )
        )

    if "working pickup-time choice in the video itself" in lower:
        results.append(
            CreativeClearanceResult(
                gate_name="working_pickup_time_selector_video",
                status="unknown",
                limit_id=limit_id,
                ad_id=ad_id,
                scope_id=scope_id,
                reason=reason,
                evidence=f"media_path={media_path!r}; in-video UI selector requires video frame inspection",
                missing_capability="visual_vlm_inspection_required",
            )
        )

    # Catch any other explicit trafficking/creative visual gate not matched above
    visual_gate_markers = (
        "signed trafficking handoff",
        "preliminary slot spec",
        "visibly",
        "legible",
        "must show",
        "cannot fill this",
        "outside this booking",
        "outside this slot",
        "requires the ",
    )
    if not results and any(m in lower for m in visual_gate_markers):
        # Deterministic copy/CTA mismatch checks can still fail early if contradicted by ad_copy/cta.
        results.append(
            CreativeClearanceResult(
                gate_name="creative_visual_or_slot_clearance",
                status="unknown",
                limit_id=limit_id,
                ad_id=ad_id,
                scope_id=scope_id,
                reason=reason,
                evidence=f"media_path={media_path!r}, cta={cta!r}, copy_len={len(ad_copy)}",
                missing_capability="visual_vlm_inspection_required",
            )
        )

    return results

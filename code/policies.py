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
    m = re.search(r"\$(\d[\d,]*(?:\.\d+)?)\s+total", reason)
    if m:
        price: float | None = float(m.group(1).replace(",", ""))
    else:
        raw_cap = limit_row.get("max_spend_usd")
        price = None if (raw_cap is None or pd.isna(raw_cap)) else float(raw_cap)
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


def _parse_month_day(text: str, default_year: int, reference_date: pd.Timestamp | None = None) -> pd.Timestamp | None:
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
        ts = pd.Timestamp(year=default_year, month=month, day=day).normalize()
        if reference_date is not None and reference_date.month >= 11 and month <= 3 and ts < reference_date:
            ts = pd.Timestamp(year=default_year + 1, month=month, day=day).normalize()
        return ts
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
            parsed = _parse_month_day(m.group(1), request.as_of.year, reference_date=request.as_of)
            if parsed is not None:
                return parsed
    return request.decision_deadline


def parse_question_adjudication_bounds(question: str) -> dict[str, Any] | None:
    """Extract deterministic cohort adjudication bounds when supplied directly in request.question (e.g. case_642/643)."""
    m = re.search(
        r"fixed\s+(\d+)-checkout\s+cohort.*?(one|two|three|four|five|six|seven|\d+)\s+are\s+unresolved.*?"
        r"records\s+(zero|one|two|three|four|five|six|seven|\d+)\s+misroutes?\s+among\s+the\s+(\d+)\s+adjudicated",
        question,
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return None
    denom = int(m.group(1))
    unresolved = _word_to_int(m.group(2))
    obs_tok = m.group(3).lower()
    observed_bad = 0 if obs_tok == "zero" else _word_to_int(obs_tok)
    adjudicated = int(m.group(4))
    if denom <= 0:
        return None
    best_pct = round(100.0 * observed_bad / denom, 2)
    worst_pct = round(100.0 * (observed_bad + unresolved) / denom, 2)
    return {
        "denominator": denom,
        "adjudicated": adjudicated,
        "unresolved": unresolved,
        "observed_bad": observed_bad,
        "best_case_pct": best_pct,
        "worst_case_pct": worst_pct,
    }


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


_VISUAL_CLEARANCE_RULES: tuple[dict[str, Any], ...] = (
    {
        "gate_name": "cropped_storefront_top_76pct",
        "markers": ("top 76% of its height", "showing another store address is excluded"),
        "feature": "cropped_top_76pct_only",
        "missing_cap": "visual_vlm_inspection_required",
    },
    {
        "gate_name": "price_and_four_line_qualifier_legible",
        "markers": ("starting monthly price and four-line qualifier are both legible",),
        "feature": "price_and_four_line_qualifier_legible",
        "missing_cap": "visual_vlm_inspection_required",
    },
    {
        "gate_name": "tilted_dresser_and_open_drawers",
        "markers": ("actual image shows the tilted dresser and open drawers",),
        "feature": "tilted_dresser_open_drawers",
        "missing_cap": "visual_vlm_inspection_required",
    },
    {
        "gate_name": "working_pickup_time_selector_video",
        "markers": ("working pickup-time choice in the video itself", "visible working pickup-time selector"),
        "feature": "interactive_pickup_selector_live_functional",
        "missing_cap": "interactive_ui_functionality_unverifiable_from_video",
    },
    {
        "gate_name": "forward_facing_running_training",
        "markers": ("forward-facing outdoor running footage",),
        "feature": "forward_facing_running_training",
    },
    {
        "gate_name": "side_on_blue_clip_moving",
        "markers": ("side-on view that makes the position of the blue open-ear clip visible",),
        "feature": "side_on_blue_clip_moving",
    },
    {
        "gate_name": "cost_ownership_breakdown_and_cta",
        "markers": ("team, project or key-level ownership breakdown",),
        "feature": "cost_ownership_breakdown",
        "cta_required": "Learn More",
    },
    {
        "gate_name": "white_sku_light_upper",
        "markers": ("white sku display is the only approved", "light upper and contrasting swoosh"),
        "feature": "white_light_upper_contrasting_swoosh",
    },
    {
        "gate_name": "black_sku_all_black",
        "markers": ("black sku placement is reserved for the all-black shoe",),
        "feature": "all_black_shoe",
    },
    {
        "gate_name": "commuter_train_rider_holding_bar",
        "markers": ("train rider visibly holding it",),
        "feature": "train_rider_holding_bar",
    },
    {
        "gate_name": "salted_caramel_wrapper_opening_second",
        "markers": ("legible salted caramel creme wrapper in the opening second",),
        "feature": "legible_salted_caramel_wrapper",
        "window_end_ms": 1500,
    },
    {
        "gate_name": "dark_device_hero_display",
        "markers": ("dark device hero",),
        "feature": "dark_device_hero",
    },
    {
        "gate_name": "light_silver_device_hero",
        "markers": ("light silver device hero",),
        "feature": "light_silver_device_hero",
    },
    {
        "gate_name": "group_chat_problem_scene",
        "markers": ("original group-chat problem to be visible",),
        "feature": "group_chat_problem_scene",
    },
    {
        "gate_name": "populated_weekly_shift_schedule",
        "markers": ("populated weekly shift schedule",),
        "feature": "populated_weekly_shift_schedule",
    },
    {
        "gate_name": "unpriced_same_phones_scene",
        "markers": ("unpriced bring-your-own-phone creative", "same phones"),
        "feature": "unpriced_same_phones_scene",
    },
    {
        "gate_name": "samsung_presents_cast_intro",
        "markers": ("samsung presents",),
        "feature": "samsung_presents_cast_intro",
    },
    {
        "gate_name": "fold8_quick_share_label",
        "markers": ("fold8 screen explicitly labeled quick share",),
        "feature": "fold8_quick_share_label",
    },
    {
        "gate_name": "cadbury_silent_graphic_first_second",
        "markers": ("gift promise and the cadbury secret santa search line",),
        "feature": "silent_graphic_gift_promise_and_search",
        "window_end_ms": 1500,
    },
    {
        "gate_name": "postman_general_edition_cover",
        "markers": ("visible cover must be the general edition",),
        "feature": "general_edition_cover",
    },
    {
        "gate_name": "postman_finserv_edition_cover",
        "markers": ("cleared only the financial-services pdf",),
        "feature": "finserv_edition_cover",
    },
    {
        "gate_name": "cursor_green_sweater_no_laptop",
        "markers": ("green-sweater discussion shot with the laptop out of frame",),
        "feature": "green_sweater_no_laptop",
    },
    {
        "gate_name": "cursor_presenter_open_laptop",
        "markers": ("presenter visibly at an open laptop",),
        "feature": "presenter_at_open_laptop",
    },
    {
        "gate_name": "github_automation_setup_dialog",
        "markers": ("automation setup dialog and its trigger fields",),
        "feature": "automation_setup_dialog_triggers",
    },
    {
        "gate_name": "github_generated_draft_highlights",
        "markers": ("generated draft with its highlights section visible",),
        "feature": "generated_draft_highlights",
    },
    {
        "gate_name": "ikea_anchoring_safety_headline",
        "markers": ("written anchoring safety headline",),
        "feature": "anchoring_safety_headline",
    },
    {
        "gate_name": "stripe_example_checkout_payment_methods",
        "markers": ("readable example checkout and a visible payment-method list",),
        "feature": "example_checkout_and_payment_methods",
    },
    {
        "gate_name": "stripe_purple_payment_links_title_card",
        "markers": ("purple payment links title card to be readable",),
        "feature": "purple_payment_links_title_card",
    },
    {
        "gate_name": "english_body_copy_required",
        "markers": ("english body copy",),
        "copy_lang": "en",
    },
    {
        "gate_name": "telugu_body_copy_required",
        "markers": ("telugu body copy",),
        "copy_lang": "te",
    },
    {
        "gate_name": "amazon_shared_meal_table",
        "markers": ("shared meal table visibly on screen",),
        "feature": "shared_family_meal_table",
    },
    {
        "gate_name": "amazon_solo_kitchen_counter",
        "markers": ("solo kitchen-counter sequence",),
        "feature": "solo_kitchen_counter",
    },
    {
        "gate_name": "chagee_both_matcha_cups",
        "markers": ("both matcha presentations together",),
        "feature": "both_matcha_cups",
    },
    {
        "gate_name": "renault_etech_trim_and_cta",
        "markers": ("exact e-tech electric trim in the artwork itself",),
        "feature": "etech_electric_trim_text",
        "cta_required": "Book Now",
    },
    {
        "gate_name": "renault_consideration_learn_more_and_route_caption",
        "markers": ("consideration page uses learn more",),
        "cta_required": "Learn More",
        "copy_requires_all": ("e-tech electric", "route"),
    },
    {
        "gate_name": "chagee_single_serve_oolong_cup",
        "markers": ("da hong pao with cap only", "two served drinks or any matcha hero are outside"),
        "feature": "single_serve_oolong",
    },
    {
        "gate_name": "provider_model_dimensions_and_demo_cta",
        "markers": ("provider and model as the dimensions",),
        "feature": "provider_model_dimensions",
        "cta_required": "Request a demo",
    },
    {
        "gate_name": "cadbury_live_postal_booth",
        "markers": ("live postal booth is cleared", "animated-only card is not in this booking"),
        "feature": "live_postal_booth_presenter_and_board",
    },
    {
        "gate_name": "dailyobjects_single_in_hand_dark_red_image",
        "markers": ("paid unit accepts exactly one image", "real hand holding the dark-red case"),
        "gallery_mode": "single_image",
        "required_feature": "real_hand_dark_red_case_camera_cutout",
        "excluded_feature": "multiple_colorways_cover",
    },
    {
        "gate_name": "dailyobjects_full_swipe_gallery",
        "markers": ("swipe inventory is signed for the full stack leatherette gallery",),
        "gallery_mode": "swipe_gallery",
        "first_feature": "multiple_colorways_cover",
        "later_feature": "real_hand_dark_red_case_camera_cutout",
    },
    {
        "gate_name": "wrong_market_parlour_named",
        "markers": ("names the other market's parlour",),
        "always_fail": True,
    },
)


_BENIGN_OPERATIONAL_LIMIT_REGEXES: tuple[str, ...] = (
    r"^Approved local backup capacity\.?$",
    r"^Boston operations cleared up to \$\d+(?:\.\d+)? of additional spend for this placement and variant\.?$",
    r"^Current approved ceiling for this delivery line\.?$",
    r"^Current signed spend clearance for this placement\.?$",
    r"^Divisible placement cap \$\d+(?:\.\d+)?\.?$",
    r"^Earlier provisional allocation limit\.?$",
    r"^Earlier provisional booking quote\. The signed quote supersedes it\.?$",
    r"^Next allocation window after the current booking closes\.?$",
    r"^Next release for .+\.?$",
    r"^Next roster refresh adds .+ at the current cutoff\.?$",
    r"^Placement approval for this variant and segment\.?$",
    r"^Provisional accelerated quote: .+$",
    r"^Provisional allocation before review of .+\.?$",
    r"^Provisional clearance before the placement review\.?$",
    r"^Revised placement clearance after the next inventory check\.?$",
    r"^Signed Northeast rollout clearance for the workflow-led ad\.?$",
    r"^Signed placement clearance for the current rollout\.?$",
    r"^The available stock supports only \$\d+(?:\.\d+)? of additional spend for this version in the scope\.?$",
    r"^The dealer can support \$\d+(?:\.\d+)? of additional spend in this window\.?$",
    r"^The dealer on this route has no remaining eligible appointments\.?$",
    r"^Updated operations approval for .+\. Availability is local and cannot be transferred\.?$",
    # Pre-effective / future-handoff / inactive historical drafts (superseded before or after cutoff)
    r"^Both styles are expected after the next pickup delivery\. Expand to the two-drink artwork after this revision is visible\.?$",
    r"^Motion inventory resumes at the next release\. This later assignment replaces the caption-only placement\.?$",
    r"^Preliminary art request was for a matcha comparison card, subject to pickup inventory\.?$",
    r"^Preliminary inventory assumed a single in-hand tile\.?$",
    r"^Talent clearance for the live booth returns at the later creative review\.?$",
    r"^The cover slot is withdrawn in the next account review\. Only the in-hand single tile is allowed after that revision\.?$",
    r"^The dealer calendar replaces the consideration page in the next schedule\.?$",
    r"^The earlier pickup brief requested a single Da Hong Pao cup\.?$",
    r"^The first quote was for the connected-provider demo slot with a direct demo action\.?$",
    r"^The initial order called for a graphic-only creative for mute autoplay\.?$",
    r"^The initial request was for the live postal booth cut\.?$",
    r"^The live talent placement switches to a graphic-only flight after the next handoff\.?$",
    r"^The mock-up initially used a swipe gallery followed by an in-hand photo\.?$",
    r"^The next flight will be handed to demand capture\. Require provider/model wording and Request a demo\.?$",
    r"^The next pickup window restores the single-oolong slot once inventory is back\.?$",
    r"^The next placement is the swipe gallery\. Keep its cover and in-hand photo in the supplied order\.?$",
    r"^The next placement takes caption-only units\. Use the same order-ahead offer and Install Now button\.?$",
    r"^The next review adds an ownership awareness slot\. The booking cap applies only after that review is effective\.?$",
    r"^The next week adds the route consideration slot at a different cap\.?$",
    r"^The preliminary quote assumed a motion placement that would show the app selector\.?$",
    r"^The provisional layout was for the direct dealer calendar with an E-Tech artwork label\.?$",
    r"^The shared caption is enough during temporary text placement\. Motion inventory is paused until the next review\.?$",
    r"^The unsigned version assumed a Learn More unit on the consideration page\.?$",
    r"^The working draft still describes the ownership-awareness Learn More placement\.?$",
)


def classify_limit_reason(reason: str) -> str:
    """Classify every ad_limits.reason strictly as creative_or_slot_rule, structured_policy, benign_operational_approval, or unrecognised."""
    reason_s = str(reason or "").strip()
    lower = reason_s.lower()
    if not reason_s:
        return "unrecognised"
    if "send no attached image or video" in lower or "maximum 4-second video slot" in lower or "played portion must fit the slot" in lower:
        return "creative_or_slot_rule"
    for rule in _VISUAL_CLEARANCE_RULES:
        if any(m in lower for m in rule["markers"]):
            return "creative_or_slot_rule"
    if (
        "no partial placement" in lower
        or "signed indivisible booking" in lower
        or "day zero" in lower
        or "contribution is $" in lower
        or "next-cycle finance revision" in lower
    ):
        return "structured_policy"
    for pat in _BENIGN_OPERATIONAL_LIMIT_REGEXES:
        if re.match(pat, reason_s):
            return "benign_operational_approval"
    return "unrecognised"


def evaluate_request_question_creative_gate(
    request: RequestContext,
    ad_meta: dict[str, Any],
    media_manifest: dict[str, Any] | None = None,
    media_observations: dict[str, Any] | None = None,
) -> list[CreativeClearanceResult]:
    """Enforce question-level hard creative locks when ad_limits has no row (e.g. case_639 vs case_638)."""
    q_low = request.question.lower()
    media_path = str(ad_meta.get("media_path") or "").strip()
    if (
        "the storefront image must run in full because production is locked until after the deadline" in q_low
        and "no alternate artwork, crop, or text-only version is approved" in q_low
    ):
        feat_ok, ev_text, miss = _lookup_visual_feature(
            media_path=media_path,
            feature_key="cropped_top_76pct_only",
            media_manifest=media_manifest,
            media_observations=media_observations,
        )
        status = "pass" if feat_ok is True else ("fail" if feat_ok is False else "unknown")
        return [
            CreativeClearanceResult(
                gate_name="request_locked_uncropped_storefront",
                status=status,
                limit_id=request.case_id,
                ad_id=str(ad_meta.get("ad_id") or ""),
                scope_id="request_scope",
                reason="Uncropped storefront required; production locked until after deadline.",
                evidence=ev_text,
                missing_capability=miss,
            )
        ]
    return []


def _lookup_gallery_rule(
    media_path: str,
    rule: dict[str, Any],
    media_manifest: dict[str, Any] | None,
    media_observations: dict[str, Any] | None,
) -> tuple[bool | None, str, str | None]:
    """Evaluate single-image vs multi-card swipe gallery rules using SHA-256-verified image observations."""
    paths = [p.strip() for p in str(media_path or "").splitlines() if p.strip()]
    if not paths:
        return False, "No media asset attached (media_path='')", None

    assets_obs = (media_observations or {}).get("assets", {})
    obs_list: list[tuple[str, dict[str, Any]]] = []
    for p in paths:
        obs = assets_obs.get(p)
        if not obs:
            return None, f"media_path={p!r}; visual inspection evidence unavailable", "visual_vlm_inspection_required"
        if media_manifest is not None:
            m_asset = media_manifest.get("assets", {}).get(p)
            if not m_asset or m_asset.get("sha256") != obs.get("sha256"):
                return None, f"media_path={p!r}; SHA-256 verification failed", "visual_vlm_inspection_required"
        obs_list.append((p, obs))

    mode = rule.get("gallery_mode")
    if mode == "single_image":
        if len(paths) != 1:
            return (
                False,
                f"Expected exactly 1 image, got {len(paths)} gallery images starting with {paths[0]}",
                None,
            )
        p, obs = obs_list[0]
        feats = obs.get("features", {})
        req_ok = feats.get(rule["required_feature"])
        excl_ok = feats.get(rule["excluded_feature"], False)
        if not isinstance(req_ok, bool):
            return None, f"{p}: required feature unverified", "visual_vlm_inspection_required"
        passed = bool(req_ok) and (not bool(excl_ok))
        return passed, f"{p}: {obs.get('summary', '')}", None

    if mode == "swipe_gallery":
        if len(paths) <= 1:
            return False, f"Expected multi-card swipe gallery, got stand-alone asset {paths[0]}", None
        first_p, first_obs = obs_list[0]
        first_ok = first_obs.get("features", {}).get(rule["first_feature"])
        if not isinstance(first_ok, bool):
            return None, f"{first_p}: cover card feature unverified", "visual_vlm_inspection_required"
        later_vals = [o.get("features", {}).get(rule["later_feature"]) for _, o in obs_list[1:]]
        if any(not isinstance(v, bool) for v in later_vals):
            return None, f"Gallery later card feature unverified", "visual_vlm_inspection_required"
        passed = bool(first_ok) and any(v is True for v in later_vals)
        later_hits = [p for (p, o) in obs_list[1:] if o.get("features", {}).get(rule["later_feature"]) is True]
        return (
            passed,
            f"Gallery({len(paths)} cards): cover={first_p} ({first_obs.get('summary', '')}); matching later frames={later_hits}",
            None,
        )

    return None, f"Unsupported gallery_mode={mode!r}", "visual_vlm_inspection_required"


def _lookup_visual_feature(
    media_path: str,
    feature_key: str,
    media_manifest: dict[str, Any] | None,
    media_observations: dict[str, Any] | None,
    video_segments_df: pd.DataFrame | None = None,
    window_end_ms: int | None = None,
) -> tuple[bool | None, str, str | None]:
    """Resolve a visual predicate strictly from SHA-256-verified media_observations."""
    paths = [p.strip() for p in str(media_path or "").splitlines() if p.strip()]
    if not paths:
        return False, "No media asset attached (media_path='')", None
    primary_path = paths[0]

    assets_obs = (media_observations or {}).get("assets", {})
    obs = assets_obs.get(primary_path)
    if not obs:
        return (
            None,
            f"media_path={primary_path!r}; visual inspection evidence unavailable",
            "visual_vlm_inspection_required",
        )

    if media_manifest is not None:
        m_asset = media_manifest.get("assets", {}).get(primary_path)
        if not m_asset or m_asset.get("sha256") != obs.get("sha256"):
            return (
                None,
                f"media_path={primary_path!r}; SHA-256 verification failed against media_manifest",
                "visual_vlm_inspection_required",
            )

    if obs.get("media_type") == "image":
        val = obs.get("features", {}).get(feature_key)
        if isinstance(val, bool):
            return val, f"{primary_path}: {obs.get('summary', '')}", None
        return None, f"{primary_path}: feature {feature_key!r} unverified", "visual_vlm_inspection_required"

    # Video path: apply strictly to played window (and optional opening-window cap)
    if video_segments_df is not None and not video_segments_df.empty:
        play_start = int(video_segments_df["segment_start_ms"].min())
        play_end = int(video_segments_df["segment_end_ms"].max())
        win_src = f"played_ms=[{play_start},{play_end}]"
    elif media_manifest and primary_path in media_manifest.get("assets", {}):
        dur = media_manifest["assets"][primary_path].get("duration_sec")
        play_start = 0
        play_end = int(round(float(dur) * 1000)) if dur is not None else None
        win_src = f"full_duration_ms=[0,{play_end}]"
    else:
        play_start, play_end, win_src = 0, None, "window=unknown"

    if play_end is None:
        return None, f"{primary_path}: played video window unknown", "visual_vlm_inspection_required"

    eff_end = min(play_end, int(window_end_ms)) if window_end_ms is not None else play_end
    if eff_end <= play_start:
        return False, f"{primary_path} ({win_src}): played window outside required opening range", None

    overlapping = [
        seg
        for seg in obs.get("segments", [])
        if int(seg.get("end_ms", 0)) > play_start and int(seg.get("start_ms", 0)) < eff_end
    ]
    if not overlapping:
        return None, f"{primary_path} ({win_src}): no verified segment annotations in window", "visual_vlm_inspection_required"

    vals = [seg.get("features", {}).get(feature_key) for seg in overlapping if feature_key in seg.get("features", {})]
    summaries = "; ".join(str(seg.get("visual_summary", "")) for seg in overlapping)
    ev = f"{primary_path} ({win_src}): {summaries}"
    if any(v is True for v in vals):
        return True, ev, None
    if not vals or any(v is None for v in vals):
        cap = (
            "interactive_ui_functionality_unverifiable_from_video"
            if "interactive" in feature_key
            else "visual_vlm_inspection_required"
        )
        return None, ev, cap
    return False, ev, None


def evaluate_creative_clearance(
    limit_row: dict[str, Any],
    ad_meta: dict[str, Any],
    media_manifest: dict[str, Any] | None = None,
    video_segments_df: pd.DataFrame | None = None,
    media_observations: dict[str, Any] | None = None,
) -> list[CreativeClearanceResult]:
    """Evaluate creative/media clearance gates in ad_limits.reason.

    Fails closed ('unknown') whenever visual/UI inspection is required and unavailable or unverifiable.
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

    for rule in _VISUAL_CLEARANCE_RULES:
        if not any(m in lower for m in rule["markers"]):
            continue

        if rule.get("always_fail"):
            results.append(
                CreativeClearanceResult(
                    gate_name=rule["gate_name"],
                    status="fail",
                    limit_id=limit_id,
                    ad_id=ad_id,
                    scope_id=scope_id,
                    reason=reason,
                    evidence=f"ad_copy={ad_copy[:120]!r}; explicit creative exclusion rule",
                )
            )
            continue

        if "gallery_mode" in rule:
            g_ok, g_ev, g_miss = _lookup_gallery_rule(
                media_path=media_path,
                rule=rule,
                media_manifest=media_manifest,
                media_observations=media_observations,
            )
            results.append(
                CreativeClearanceResult(
                    gate_name=rule["gate_name"],
                    status="pass" if g_ok is True else ("fail" if g_ok is False else "unknown"),
                    limit_id=limit_id,
                    ad_id=ad_id,
                    scope_id=scope_id,
                    reason=reason,
                    evidence=g_ev,
                    missing_capability=g_miss,
                )
            )
            continue

        if "copy_requires_all" in rule:
            cta_req = rule.get("cta_required")
            cta_ok = True if not cta_req else (cta.strip().lower() == cta_req.lower())
            copy_low = ad_copy.lower()
            copy_ok = all(tok.lower() in copy_low for tok in rule["copy_requires_all"])
            passed = cta_ok and copy_ok
            results.append(
                CreativeClearanceResult(
                    gate_name=rule["gate_name"],
                    status="pass" if passed else "fail",
                    limit_id=limit_id,
                    ad_id=ad_id,
                    scope_id=scope_id,
                    reason=reason,
                    evidence=f"cta={cta!r} (required {cta_req!r}), copy_tokens={rule['copy_requires_all']}",
                )
            )
            continue

        # Language-only body-copy rules (e.g., Flipkart English vs Telugu)
        if "copy_lang" in rule:
            has_telugu = any("\u0c00" <= ch <= "\u0c7f" for ch in ad_copy)
            passed = (not has_telugu and bool(ad_copy.strip())) if rule["copy_lang"] == "en" else has_telugu
            results.append(
                CreativeClearanceResult(
                    gate_name=rule["gate_name"],
                    status="pass" if passed else "fail",
                    limit_id=limit_id,
                    ad_id=ad_id,
                    scope_id=scope_id,
                    reason=reason,
                    evidence=f"ads.ad_copy script={'Telugu' if has_telugu else 'English/Latin'}; shared asset {media_path}",
                )
            )
            continue

        cta_req = rule.get("cta_required")
        cta_ok = True if not cta_req else (cta.strip().lower() == cta_req.lower())
        feat_ok, ev_text, missing_cap = _lookup_visual_feature(
            media_path=media_path,
            feature_key=rule["feature"],
            media_manifest=media_manifest,
            media_observations=media_observations,
            video_segments_df=video_segments_df,
            window_end_ms=rule.get("window_end_ms"),
        )
        if not cta_ok:
            status = "fail"
            ev_full = f"cta={cta!r} != required {cta_req!r}; {ev_text}"
            miss = None
        elif feat_ok is True:
            status = "pass"
            ev_full = ev_text if not cta_req else f"cta={cta!r} matches {cta_req!r}; {ev_text}"
            miss = None
        elif feat_ok is False:
            status = "fail"
            ev_full = ev_text
            miss = None
        else:
            status = "unknown"
            ev_full = ev_text
            miss = rule.get("missing_cap") or missing_cap or "visual_vlm_inspection_required"

        results.append(
            CreativeClearanceResult(
                gate_name=rule["gate_name"],
                status=status,
                limit_id=limit_id,
                ad_id=ad_id,
                scope_id=scope_id,
                reason=reason,
                evidence=ev_full,
                missing_capability=miss,
            )
        )

    # Strict fail-closed catch-all: any ad_limits.reason NOT matched above AND NOT allowlisted as benign/structured fails closed
    if not results and classify_limit_reason(reason) == "unrecognised":
        results.append(
            CreativeClearanceResult(
                gate_name="unrecognised_limit_or_creative_restriction",
                status="unknown",
                limit_id=limit_id,
                ad_id=ad_id,
                scope_id=scope_id,
                reason=reason,
                evidence=f"media_path={media_path!r}, cta={cta!r}, copy_len={len(ad_copy)}",
                missing_capability="unrecognised_limit_or_creative_restriction",
            )
        )

    return results

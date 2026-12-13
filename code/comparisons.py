"""Deterministic A/B comparison validity and peer benchmark comparability assessment."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pandas as pd

from code.data_access import ChallengeData, RequestContext
from code.evidence import meets_limit, ratio_metric, settlement_status

_CONTAMINATION_PATTERNS = (
    "repeat shopper",
    "repeat shoppers",
    "unlinked roster",
    "retry invitation",
    "already exposed",
    "overlapping",
    "not been deduplicated",
    "still open at the booking cutoff",
    "automatic audience expansion",
    "audience expansion",
    "replenished",
    "never used the",
    "paced to",
)

_NEGATABLE_CONTAMINATION_PATTERNS = {
    "repeat shopper",
    "repeat shoppers",
    "already exposed",
    "overlapping",
    "audience expansion",
    "automatic audience expansion",
    "replenished",
}

_RANDOMIZED_EXCLUSIVE_PATTERNS = (
    "mutually exclusive",
    "independent post-flight roster reconciliation",
    "drew its control group at random",
    "received a randomized share",
    "passed deduplication",
    "no replacements joined",
)

_CONFOUNDING_PATTERNS = (
    "changed in both ",
    "differ in both ",
    "varied both ",
    "multiple ",
    "also changed",
    "cta difference",
    "cta changed",
    "edition and destination",
    "two elements",
)


@dataclass(frozen=True)
class ArmMetrics:
    arm_id: str
    delivery_ids: tuple[str, ...]
    scope_ids: tuple[str, ...]
    ad_ids: tuple[str, ...]
    spend_usd: float
    qualifying_outcomes: int | None
    outcome_status: str
    cost_per_outcome: float | None
    secondary_value_pct: float | None
    secondary_status: str
    meets_secondary_limit: bool | None


@dataclass(frozen=True)
class ABComparisonAssessment:
    comparison_id: str
    status: str  # "analyzed" | "inconclusive"
    causal_validity: str  # "valid_isolated" | "valid_full_variant_confounded" | "invalid_contaminated" | "inconclusive_unverified_assignment" | "pending_settlement"
    assignment_verified: bool
    can_claim_isolated_lift: bool
    can_pool_arms: bool
    has_ineligible_arm_delivery: bool
    varied: tuple[str, ...]
    held_fixed: tuple[str, ...]
    caveats: tuple[str, ...]
    arms: tuple[ArmMetrics, ...]


@dataclass(frozen=True)
class PeerBenchmarkAssessment:
    ad_id: str
    delivery_id: str
    brand: str
    comparability: str  # "comparable" | "qualified" | "not_comparable"
    dimension_checks: dict[str, str]  # objective, audience, measurement_window, attribution, incentive -> match|mismatch|unknown|bounded_difference
    reasons: tuple[str, ...]
    spend_usd: float
    outcome_event: str | None
    outcome_count: int | None
    outcome_status: str
    secondary_metric: str | None
    secondary_value_pct: float | None
    secondary_status: str


def _has_affirmative_pattern(text: str, pat: str) -> bool:
    """Detect pat in text unless immediately negated (e.g. 'no overlapping households')."""
    if pat not in _NEGATABLE_CONTAMINATION_PATTERNS:
        return pat in text
    for m in re.finditer(re.escape(pat), text):
        prefix = text[max(0, m.start() - 28) : m.start()]
        if re.search(r"\b(?:no|not|without|zero|free\s+of|neither)\s+(?:any\s+|further\s+|shared\s+)?$", prefix):
            continue
        return True
    return False


def _detect_copy_language(text: str) -> str:
    if any("\u0900" <= ch <= "\u097f" for ch in text):
        return "devanagari"
    if any("\u0c00" <= ch <= "\u0c7f" for ch in text):
        return "telugu"
    low = text.lower()
    if any(tok in low for tok in ("prueba ", "modo de prueba", "tu enlace", "clientes")):
        return "spanish"
    return "english"


def _concise_summary_list(items: list[str]) -> tuple[str, ...]:
    """Deduplicate and condense repetitive arm-level descriptions cleanly (M12)."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in items:
        s = re.sub(r"\s+", " ", str(raw or "")).strip()
        if not s:
            continue
        # Strip boilerplate prefixes like "This is the Brand control in City."
        s = re.sub(r"^This is the .+?(?:control|treatment) in .+?\.\s*", "", s)
        s = re.sub(r"^The planned comparison changed the presentation\.\s*", "", s)
        s = re.sub(r"\s*Use the (?:served )?ad catalog.+?\.\s*$", ".", s).strip()
        if s and s not in seen:
            seen.add(s)
            cleaned.append(s)
    return tuple(cleaned) if cleaned else tuple(sorted({str(x).strip() for x in items if str(x).strip()}))


def _detect_confounding(changed_texts: list[str]) -> tuple[bool, list[str]]:
    joined = " ".join(changed_texts).lower()
    reasons: list[str] = []
    if any(p in joined for p in _CONFOUNDING_PATTERNS):
        reasons.append("multiple_elements_changed_simultaneously")
    if "added an opening line" in joined and "cta changed" in joined:
        reasons.append("copy_opening_and_cta_changed_together")
    if "in both " in joined or "both flavor" in joined or ("flavor" in joined and "composition" in joined):
        reasons.append("flavor_and_composition_confounded")
    if "changed from" in joined and ("and " in joined.split("changed from", 1)[-1][:80]):
        if "and the " in joined or "and cta" in joined or "and offer" in joined or "and image" in joined:
            reasons.append("multi_element_change_detected")
    return len(reasons) > 0, sorted(set(reasons))


def evaluate_ab_comparisons_for_request(
    data: ChallengeData,
    request: RequestContext,
) -> list[ABComparisonAssessment]:
    """Evaluate all A/B comparisons visible by request.as_of; fail closed when assignment integrity is uncertain."""
    ab_elig = data.ab_tests_for(request, eligible_only=True)
    if ab_elig.empty:
        return []

    outs = data.authoritative_outcomes_for(request, eligible_only=True)
    secs = data.latest_secondary_for(request, eligible_only=True)
    out_by_deliv = outs.set_index("delivery_id") if not outs.empty else pd.DataFrame()
    sec_by_deliv = secs.set_index("delivery_id") if not secs.empty else pd.DataFrame()
    ab_all = data.ab_tests_for(request, eligible_only=False)

    assessments: list[ABComparisonAssessment] = []
    for comp_id, grp in ab_elig.groupby("comparison_id", sort=True):
        comp_all = ab_all.loc[ab_all["comparison_id"] == comp_id]
        has_ineligible = bool(grp["has_ineligible_arm_delivery"].any())
        caveats: list[str] = []
        if has_ineligible:
            caveats.append("ineligible_scope_delivery_excluded_from_arm_pooling")

        assignment_texts = comp_all["assignment_method"].astype(str).tolist()
        joined_assign = " ".join(assignment_texts).lower()
        contaminated = False
        for pat in _CONTAMINATION_PATTERNS:
            if _has_affirmative_pattern(joined_assign, pat):
                contaminated = True
                caveats.append(f"assignment_caveat:{pat}")

        assignment_verified = (
            any(p in joined_assign for p in _RANDOMIZED_EXCLUSIVE_PATTERNS)
            and not contaminated
        )
        if not contaminated and not assignment_verified:
            caveats.append("unverified_assignment_integrity")

        changed_texts = grp["changed_element"].astype(str).tolist()
        confounded, conf_reasons = _detect_confounding(changed_texts)
        caveats.extend(conf_reasons)

        # Structural CTA check + scope language vs ad copy language check across eligible deliveries
        scopes_lang_map = (
            data.scopes_for(request, eligible_only=False)
            .set_index("scope_id")["language"]
            .to_dict()
        )
        arm_ctas: set[str] = set()
        arm_scope_langs: set[str] = set()
        arm_copy_langs: set[str] = set()
        for _, drow in grp.iterrows():
            ad_meta = data.ad_metadata(str(drow["ad_id"]))
            arm_ctas.add(str(ad_meta.get("cta") or "").strip())
            sc_lang = str(scopes_lang_map.get(str(drow.get("scope_id") or ""), "") or "").strip()
            arm_scope_langs.add(sc_lang)
            arm_copy_langs.add(_detect_copy_language(str(ad_meta.get("ad_copy") or "")))
        if len(arm_ctas) > 1:
            confounded = True
            caveats.append(f"cta_changed_between_arms:{sorted(arm_ctas)}")
        if len(arm_scope_langs) > 1:
            confounded = True
            caveats.append(f"scope_language_mismatch_across_arms:{sorted(arm_scope_langs)}")
        if len(arm_copy_langs) > 1:
            scope_lang_str = ", ".join(sorted(l for l in arm_scope_langs if l)) or "unspecified"
            caveats.append(
                f"copy_language_varied_between_arms:{sorted(arm_copy_langs)}_in_scope_language({scope_lang_str})"
            )

        arm_metrics: list[ArmMetrics] = []
        all_settled = True
        for arm_id, arm_grp in grp.groupby("arm_id", sort=True):
            dids = tuple(arm_grp["delivery_id"].astype(str).tolist())
            sids = tuple(sorted(set(arm_grp["scope_id"].astype(str).tolist())))
            aids = tuple(sorted(set(arm_grp["ad_id"].astype(str).tolist())))
            spend = float(arm_grp["spend_usd"].sum())

            if len(sids) > 1:
                caveats.append(f"{arm_id}_spans_multiple_scopes")

            arm_out_counts: list[int] = []
            arm_out_statuses: list[str] = []
            for did in dids:
                if not out_by_deliv.empty and did in out_by_deliv.index:
                    row = out_by_deliv.loc[did].to_dict()
                    st = settlement_status(row, request.as_of)
                    arm_out_statuses.append(st)
                    if st == "confirmed" and pd.notna(row.get("count")):
                        arm_out_counts.append(int(row["count"]))
                else:
                    arm_out_statuses.append("unavailable")

            if arm_out_statuses and all(s == "confirmed" for s in arm_out_statuses):
                out_total: int | None = sum(arm_out_counts)
                out_st = "confirmed"
            elif "pending" in arm_out_statuses:
                out_total = None
                out_st = "pending"
                all_settled = False
            else:
                out_total = None
                out_st = "unavailable"
                all_settled = False

            cpo = round(spend / out_total, 2) if (out_total is not None and out_total > 0) else None

            sec_num = 0.0
            sec_den = 0.0
            sec_statuses: list[str] = []
            for did in dids:
                if not sec_by_deliv.empty and did in sec_by_deliv.index:
                    srow = sec_by_deliv.loc[did].to_dict()
                    st = settlement_status(srow, request.as_of)
                    sec_statuses.append(st)
                    if st == "confirmed" and pd.notna(srow.get("numerator")) and pd.notna(srow.get("denominator")):
                        sec_num += float(srow["numerator"])
                        sec_den += float(srow["denominator"])
                else:
                    sec_statuses.append("unavailable")

            if sec_statuses and all(s == "confirmed" for s in sec_statuses) and sec_den > 0:
                r = ratio_metric(sec_num, sec_den)
                sec_val = round(float(r["value"]), 2)
                sec_st = "confirmed"
                sec_pass = meets_limit(r["value"], request.secondary_operator, request.secondary_limit_pct)
            elif "pending" in sec_statuses:
                sec_val = None
                sec_st = "pending"
                sec_pass = None
                all_settled = False
            else:
                sec_val = None
                sec_st = "unavailable"
                sec_pass = None
                all_settled = False

            arm_metrics.append(
                ArmMetrics(
                    arm_id=str(arm_id),
                    delivery_ids=dids,
                    scope_ids=sids,
                    ad_ids=aids,
                    spend_usd=round(spend, 2),
                    qualifying_outcomes=out_total,
                    outcome_status=out_st,
                    cost_per_outcome=cpo,
                    secondary_value_pct=sec_val,
                    secondary_status=sec_st,
                    meets_secondary_limit=sec_pass,
                )
            )

        # Strict fail-closed validity decision tree: valid_isolated requires >=2 comparable arms and verified assignment integrity.
        if contaminated:
            validity = "invalid_contaminated"
            status = "inconclusive"
            can_isolate = False
            can_pool = False
        elif len(arm_metrics) < 2:
            validity = "inconclusive_insufficient_arms"
            status = "inconclusive"
            can_isolate = False
            can_pool = False
            caveats.append("fewer_than_two_eligible_arms")
        elif not assignment_verified:
            validity = "inconclusive_unverified_assignment"
            status = "inconclusive"
            can_isolate = False
            can_pool = False
        elif not all_settled:
            validity = "pending_settlement"
            status = "analyzed"
            can_isolate = False
            can_pool = not has_ineligible
        elif confounded:
            validity = "valid_full_variant_confounded"
            status = "analyzed"
            can_isolate = False
            can_pool = not has_ineligible
        else:
            validity = "valid_isolated"
            status = "analyzed"
            can_isolate = True
            can_pool = not has_ineligible

        assessments.append(
            ABComparisonAssessment(
                comparison_id=str(comp_id),
                status=status,
                causal_validity=validity,
                assignment_verified=assignment_verified,
                can_claim_isolated_lift=can_isolate,
                can_pool_arms=can_pool,
                has_ineligible_arm_delivery=has_ineligible,
                varied=_concise_summary_list(changed_texts),
                held_fixed=_concise_summary_list(grp["held_fixed"].astype(str).tolist()),
                caveats=tuple(sorted(set(caveats))),
                arms=tuple(arm_metrics),
            )
        )

    return assessments


def evaluate_peer_comparability(
    data: ChallengeData,
    request: RequestContext,
) -> list[PeerBenchmarkAssessment]:
    """Evaluate peer ads separately across objective, audience, measurement window, attribution, and incentives."""
    peer_delivs = data.peer_deliveries_for(request)
    if peer_delivs.empty:
        return []

    peer_outs = data.peer_authoritative_outcomes_for(request)
    peer_secs = data.peer_latest_secondary_for(request)
    out_by_deliv = peer_outs.set_index("delivery_id") if not peer_outs.empty else pd.DataFrame()
    sec_by_deliv = peer_secs.set_index("delivery_id") if not peer_secs.empty else pd.DataFrame()

    client_scopes = data.scopes_for(request, eligible_only=True)
    client_secs = data.latest_secondary_for(request, eligible_only=True)
    client_windows = set(client_secs["window_days"].dropna().astype(int).tolist()) if not client_secs.empty else set()

    client_countries = set(client_scopes["country"].dropna().astype(str))
    client_regions = set(client_scopes["region"].dropna().astype(str))
    client_platforms = set(client_scopes["platform"].dropna().astype(str))
    client_channels = set(client_scopes["channel"].dropna().astype(str))
    client_audiences = set(client_scopes["audience"].dropna().astype(str).str.lower())

    assessments: list[PeerBenchmarkAssessment] = []
    for _, pd_row in peer_delivs.iterrows():
        did = str(pd_row["delivery_id"])
        ad_id = str(pd_row["ad_id"])
        brand = str(pd_row.get("brand") or "")
        ad_copy = str(pd_row.get("ad_copy") or "").lower()
        reasons: list[str] = []

        # 1. Attribution & settlement check
        out_event: str | None = None
        out_cnt: int | None = None
        out_st = "unavailable"
        out_def = ""
        if not out_by_deliv.empty and did in out_by_deliv.index:
            orow = out_by_deliv.loc[did]
            if isinstance(orow, pd.DataFrame):
                orow = orow.iloc[0]
            orow_dict = orow.to_dict()
            out_event = str(orow_dict.get("event") or "")
            out_def = str(orow_dict.get("measurement_definition") or "")
            out_st = settlement_status(orow_dict, request.as_of)
            if pd.notna(orow_dict.get("count")):
                out_cnt = int(orow_dict["count"])

        sec_metric: str | None = None
        sec_val: float | None = None
        sec_st = "unavailable"
        peer_window: int | None = None
        if not sec_by_deliv.empty and did in sec_by_deliv.index:
            srow = sec_by_deliv.loc[did]
            if isinstance(srow, pd.DataFrame):
                srow = srow.iloc[0]
            srow_dict = srow.to_dict()
            sec_metric = str(srow_dict.get("metric") or "")
            if pd.notna(srow_dict.get("window_days")):
                peer_window = int(srow_dict["window_days"])
            sec_st = settlement_status(srow_dict, request.as_of)
            r = ratio_metric(
                srow_dict.get("numerator"),
                srow_dict.get("denominator"),
                settles_on=srow_dict.get("settles_on"),
                request_as_of=request.as_of,
            )
            if r["value"] is not None:
                sec_val = round(float(r["value"]), 2)

        # Attribution dimension
        if out_event is None or out_st != "confirmed":
            attribution_state = "unknown" if out_event is None else "mismatch"
            reasons.append("missing_or_unconfirmed_peer_outcome")
        elif out_event != request.success_event:
            attribution_state = "mismatch"
            reasons.append(f"outcome_event_mismatch:{out_event}!={request.success_event}")
        elif sec_metric is None:
            attribution_state = "unknown"
            reasons.append("missing_peer_secondary_metric")
        elif sec_metric != request.secondary_metric:
            attribution_state = "mismatch"
            reasons.append(f"secondary_metric_mismatch:{sec_metric}!={request.secondary_metric}")
        else:
            attribution_state = "match"

        # 2. Objective dimension
        if request.objective == "net_value":
            # Peer deliveries do not expose client unit margin / net_value terms.
            objective_state = "unknown"
            reasons.append("peer_unit_margin_unknown_for_net_value")
        elif out_event is None:
            objective_state = "unknown"
        elif out_event != request.success_event:
            objective_state = "mismatch"
            reasons.append("objective_outcome_unit_mismatch")
        else:
            objective_state = "match"

        # 3. Measurement window dimension
        if peer_window is None or not client_windows:
            window_state = "unknown"
            reasons.append("measurement_window_unknown")
        elif peer_window not in client_windows:
            window_state = "mismatch"
            reasons.append(f"measurement_window_mismatch:{peer_window}d_vs_{sorted(client_windows)}d")
        else:
            window_state = "match"

        # 4. Audience dimension (country, region, platform, channel, audience label)
        peer_country = str(pd_row.get("country") or "")
        peer_region = str(pd_row.get("region") or "")
        peer_platform = str(pd_row.get("platform") or "")
        peer_channel = str(pd_row.get("channel") or "")
        peer_audience = str(pd_row.get("audience") or "").lower()

        if not peer_country or not peer_audience:
            audience_state = "unknown"
            reasons.append("peer_audience_metadata_missing")
        elif client_countries and peer_country not in client_countries:
            audience_state = "mismatch"
            reasons.append(f"country_mismatch:{peer_country}")
        elif client_platforms and peer_platform and peer_platform not in client_platforms:
            audience_state = "mismatch"
            reasons.append(f"platform_mismatch:{peer_platform}")
        elif client_channels and peer_channel and peer_channel not in client_channels:
            audience_state = "mismatch"
            reasons.append(f"channel_mismatch:{peer_channel}")
        elif (client_regions and peer_region and peer_region not in client_regions) or (
            client_audiences and peer_audience not in client_audiences
        ):
            audience_state = "bounded_difference"
            reasons.append(f"audience_or_region_difference:{peer_region}")
        else:
            audience_state = "match"

        # 5. Incentive / bundled-offer treatment dimension
        has_bundled_offer = bool(
            re.search(
                r"(\d+%\s*off|discount|cashback|free\s+delivery.*first\s+order|extra\s+₹|save\s+₹|\$\d+\s*off|\bdeal\b)",
                ad_copy,
            )
        )
        question_flags_incentive = (
            "cannot set a fair benchmark" in request.question.lower()
            or "several incentives" in request.question.lower()
            or "bundled" in request.question.lower()
        )
        if has_bundled_offer or question_flags_incentive or request.incentive_cost_usd is not None:
            incentive_state = "mismatch"
            reasons.append("incentive_or_bundled_offer_mismatch")
        elif not ad_copy.strip():
            incentive_state = "unknown"
            reasons.append("peer_copy_missing_for_incentive_check")
        else:
            incentive_state = "match"

        dimension_checks = {
            "objective": objective_state,
            "audience": audience_state,
            "measurement_window": window_state,
            "attribution": attribution_state,
            "incentive": incentive_state,
        }

        if any(
            v == "mismatch"
            for k, v in dimension_checks.items()
        ) or any(
            dimension_checks[k] == "unknown"
            for k in ("objective", "attribution", "measurement_window", "incentive")
        ):
            comparability = "not_comparable"
        elif any(v in ("bounded_difference", "unknown") for v in dimension_checks.values()):
            comparability = "qualified"
        else:
            comparability = "comparable"

        assessments.append(
            PeerBenchmarkAssessment(
                ad_id=ad_id,
                delivery_id=did,
                brand=brand,
                comparability=comparability,
                dimension_checks=dimension_checks,
                reasons=tuple(sorted(set(reasons))),
                spend_usd=float(pd_row["spend_usd"]),
                outcome_event=out_event,
                outcome_count=out_cnt,
                outcome_status=out_st,
                secondary_metric=sec_metric,
                secondary_value_pct=sec_val,
                secondary_status=sec_st,
            )
        )

    return assessments

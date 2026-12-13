"""Deterministic, evidence-grounded budget allocation engine."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import pandas as pd

from code.comparisons import (
    ABComparisonAssessment,
    PeerBenchmarkAssessment,
    _detect_copy_language,
    evaluate_ab_comparisons_for_request,
    evaluate_peer_comparability,
)
from code.data_access import ChallengeData, RequestContext
from code.evidence import meets_limit, ratio_metric, settlement_status
from code.policies import (
    CreativeClearanceResult,
    TestSlotOption,
    compute_net_value,
    evaluate_creative_clearance,
    evaluate_request_question_creative_gate,
    parse_finance_terms,
    parse_indivisible_block,
    parse_question_adjudication_bounds,
    parse_test_feasibility,
    question_requires_single_block_and_floor_projection,
)


def _clean_amount(value: float) -> int | float:
    rounded = round(float(value), 2)
    if abs(rounded - round(rounded)) < 1e-9:
        return int(round(rounded))
    return rounded


def _derive_effective_ad_cap(
    ad_cap_usd: float | None,
    remaining_capacity: int | None,
    spend_usd: float,
    qualifying_outcomes: int | None,
    outcome_status: str,
) -> tuple[float | None, float | None]:
    """Combine max_spend_usd and remaining_capacity into an effective spend ceiling."""
    capacity_spend_cap_usd: float | None = None
    if remaining_capacity is not None:
        if remaining_capacity <= 0:
            capacity_spend_cap_usd = 0.0
        elif outcome_status == "confirmed" and qualifying_outcomes is not None and qualifying_outcomes > 0 and spend_usd > 0:
            unit_cost = spend_usd / float(qualifying_outcomes)
            capacity_spend_cap_usd = round(float(remaining_capacity) * unit_cost, 2)

    caps = [c for c in (ad_cap_usd, capacity_spend_cap_usd) if c is not None]
    effective_ad_cap_usd = min(caps) if caps else None
    return capacity_spend_cap_usd, effective_ad_cap_usd


@dataclass(frozen=True)
class CandidateEvaluation:
    scope_id: str
    ad_id: str
    delivery_ids: tuple[str, ...]
    spend_usd: float
    qualifying_outcomes: int | None
    primary_metric: dict[str, Any]
    secondary_metric: dict[str, Any]
    scope_cap_usd: float | None
    ad_cap_usd: float | None
    remaining_capacity: int | None
    capacity_spend_cap_usd: float | None
    effective_ad_cap_usd: float | None
    is_indivisible: bool
    block_price_usd: float | None
    creative_clearances: tuple[CreativeClearanceResult, ...]
    eligible_for_funding: bool
    exclusion_reasons: tuple[str, ...]
    efficiency_sort_key: tuple[float, ...]


@dataclass(frozen=True)
class AllocationPlanResult:
    case_id: str
    allocations: list[dict[str, Any]]
    unallocated_budget_usd: int | float
    decision_metrics: list[dict[str, Any]]
    candidates: list[CandidateEvaluation]
    ab_comparisons: list[ABComparisonAssessment]
    peer_benchmarks: list[PeerBenchmarkAssessment]
    test_feasibility: list[TestSlotOption]
    ineligible_audit_deliveries: list[dict[str, Any]]


def _secondary_safety_margin(
    sec_val: float | None,
    sec_status: str,
    sec_pass: bool | None,
    operator: str,
    limit_pct: float,
) -> float:
    """Return safety margin inside secondary limit only for comparable, settled, passing metrics."""
    if sec_status != "confirmed" or sec_pass is not True or sec_val is None:
        return 0.0
    if operator in ("<=", "<"):
        return round(float(limit_pct) - float(sec_val), 4)
    if operator in (">=", ">"):
        return round(float(sec_val) - float(limit_pct), 4)
    return 0.0


def _isolated_ab_preferred_ads(
    ab_assessments: list[ABComparisonAssessment],
    objective: str,
) -> set[str]:
    """Identify ad_ids in verified valid_isolated winning arms strictly outperforming peer arms."""
    winners: set[str] = set()
    for ab in ab_assessments:
        if ab.causal_validity != "valid_isolated" or len(ab.arms) < 2:
            continue
        eligible_arms = [
            a for a in ab.arms if a.outcome_status == "confirmed" and a.meets_secondary_limit is True
        ]
        if len(eligible_arms) < 2:
            continue
        if objective == "cost_per_outcome":
            scored = [a for a in eligible_arms if a.cost_per_outcome is not None]
            if len(scored) >= 2:
                best = min(scored, key=lambda a: (float(a.cost_per_outcome), -(a.qualifying_outcomes or 0)))
                others = [float(a.cost_per_outcome) for a in scored if a.arm_id != best.arm_id]
                if others and float(best.cost_per_outcome) < min(others):
                    winners.update(best.ad_ids)
        else:
            scored = [a for a in eligible_arms if a.qualifying_outcomes is not None]
            if len(scored) >= 2:
                best = max(scored, key=lambda a: int(a.qualifying_outcomes or 0))
                others = [int(a.qualifying_outcomes or 0) for a in scored if a.arm_id != best.arm_id]
                if others and int(best.qualifying_outcomes or 0) > max(others):
                    winners.update(best.ad_ids)
    return winners


def _scope_language_alignment_rank(scope_lang: str, ad_copy: str) -> int:
    lang = str(scope_lang or "").lower()
    detected = _detect_copy_language(ad_copy)
    if lang.startswith("mr") or lang.startswith("hi"):
        return 0 if detected == "devanagari" else 1
    if lang.startswith("te"):
        return 0 if detected == "telugu" else 1
    if lang.startswith("es"):
        return 0 if detected == "spanish" else 1
    return 0


def evaluate_candidates(
    data: ChallengeData,
    request: RequestContext,
    media_manifest: dict[str, Any] | None = None,
    media_observations: dict[str, Any] | None = None,
) -> list[CandidateEvaluation]:
    """Aggregate eligible deliveries per (scope_id, ad_id) and enforce all evidence/policy gates."""
    scopes_df = data.scopes_for(request, eligible_only=True)
    if scopes_df.empty:
        return []
    scopes_map = scopes_df.set_index("scope_id").to_dict("index")

    delivs_df = data.deliveries_for(request, eligible_only=True, include_ad_metadata=True)
    if delivs_df.empty:
        return []

    outs_df = data.authoritative_outcomes_for(request, eligible_only=True)
    secs_df = data.latest_secondary_for(request, eligible_only=True)
    lims_df = data.limits_for(request, eligible_only=True, active_only=True)
    vsegs_df = data.video_segments_for(request, eligible_only=True)
    ab_assessments = evaluate_ab_comparisons_for_request(data, request)
    ab_winners = _isolated_ab_preferred_ads(ab_assessments, request.objective)
    adj_bounds = parse_question_adjudication_bounds(request.question)

    out_by_deliv = outs_df.set_index("delivery_id").to_dict("index") if not outs_df.empty else {}
    sec_by_deliv = secs_df.set_index("delivery_id").to_dict("index") if not secs_df.empty else {}
    lim_by_sa = lims_df.set_index(["scope_id", "ad_id"]).to_dict("index") if not lims_df.empty else {}
    finance_terms = parse_finance_terms(request, lims_df)
    _, floor_proj = question_requires_single_block_and_floor_projection(request.question)

    evaluations: list[CandidateEvaluation] = []
    for (scope_id, ad_id), grp in delivs_df.groupby(["scope_id", "ad_id"], sort=False):
        scope_id = str(scope_id)
        ad_id = str(ad_id)
        dids = tuple(grp["delivery_id"].astype(str).tolist())
        spend_usd = round(float(grp["spend_usd"].sum()), 2)
        scope_info = scopes_map[scope_id]
        scope_cap = None if pd.isna(scope_info.get("max_spend_usd")) else float(scope_info["max_spend_usd"])

        # Aggregate qualifying outcomes across deliveries sharing (scope_id, ad_id)
        out_statuses: list[str] = []
        out_counts: list[int] = []
        for did in dids:
            if did in out_by_deliv:
                orow = out_by_deliv[did]
                st = settlement_status(orow, request.as_of)
                out_statuses.append(st)
                if st == "confirmed" and pd.notna(orow.get("count")):
                    out_counts.append(int(orow["count"]))
            else:
                out_statuses.append("unavailable")

        if out_statuses and all(s == "confirmed" for s in out_statuses):
            qualifying_outcomes: int | None = sum(out_counts)
            outcome_status = "confirmed"
        elif "partial_window" in out_statuses:
            qualifying_outcomes = None
            outcome_status = "partial_window"
        elif "pending" in out_statuses:
            qualifying_outcomes = None
            outcome_status = "pending"
        else:
            qualifying_outcomes = None
            outcome_status = "unavailable"

        # Aggregate secondary numerator/denominator across deliveries sharing (scope_id, ad_id)
        sec_statuses: list[str] = []
        sec_num = 0.0
        sec_den = 0.0
        for did in dids:
            if did in sec_by_deliv:
                srow = sec_by_deliv[did]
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
            sec_status = "confirmed"
            sec_pass = meets_limit(r["value"], request.secondary_operator, request.secondary_limit_pct)
        elif "partial_window" in sec_statuses:
            sec_val = None
            sec_status = "partial_window"
            sec_pass = None
        elif "pending" in sec_statuses:
            sec_val = None
            sec_status = "pending"
            sec_pass = None
        else:
            sec_val = None
            sec_status = "unavailable"
            sec_pass = None

        secondary_dict = {
            "name": request.secondary_metric,
            "value": sec_val,
            "unit": "percent",
            "status": sec_status,
            "operator": request.secondary_operator,
            "limit": float(request.secondary_limit_pct),
            "meets_limit": sec_pass,
        }

        # Deterministic cohort worst-case adjudication bounds supplied in question (case_642 vs case_643)
        sec_bound_override_pass: bool | None = None
        if sec_status == "pending" and adj_bounds is not None:
            raw_dens = [
                sec_by_deliv[did].get("denominator")
                for did in dids
                if did in sec_by_deliv and pd.notna(sec_by_deliv[did].get("denominator"))
            ]
            if raw_dens and int(round(sum(float(x) for x in raw_dens))) == int(adj_bounds["denominator"]):
                wc = float(adj_bounds["worst_case_pct"])
                bc = float(adj_bounds["best_case_pct"])
                wc_ok = meets_limit(wc, request.secondary_operator, request.secondary_limit_pct)
                secondary_dict["best_case_value"] = bc
                secondary_dict["worst_case_value"] = wc
                secondary_dict["meets_limit"] = wc_ok
                sec_bound_override_pass = wc_ok

        # Limit & policy evaluation
        lim_row = lim_by_sa.get((scope_id, ad_id))
        ad_cap: float | None = None
        rem_cap: int | None = None
        is_indiv = False
        block_price: float | None = None
        clearances: list[CreativeClearanceResult] = []
        ad_meta = grp.iloc[0].to_dict()
        if lim_row is not None:
            lim_dict = {**lim_row, "scope_id": scope_id, "ad_id": ad_id}
            ad_cap = None if pd.isna(lim_dict.get("max_spend_usd")) else float(lim_dict["max_spend_usd"])
            rem_cap = None if pd.isna(lim_dict.get("remaining_capacity")) else int(lim_dict["remaining_capacity"])
            indiv = parse_indivisible_block(lim_dict)
            is_indiv = indiv.is_indivisible
            block_price = indiv.block_price_usd
            deliv_vsegs = vsegs_df.loc[vsegs_df["delivery_id"].isin(dids)] if not vsegs_df.empty else vsegs_df
            clearances = evaluate_creative_clearance(
                lim_dict,
                ad_meta=ad_meta,
                media_manifest=media_manifest,
                video_segments_df=deliv_vsegs,
                media_observations=media_observations,
            )
        clearances.extend(
            evaluate_request_question_creative_gate(
                request,
                ad_meta=ad_meta,
                media_manifest=media_manifest,
                media_observations=media_observations,
            )
        )

        capacity_spend_cap, effective_ad_cap = _derive_effective_ad_cap(
            ad_cap_usd=ad_cap,
            remaining_capacity=rem_cap,
            spend_usd=spend_usd,
            qualifying_outcomes=qualifying_outcomes,
            outcome_status=outcome_status,
        )

        # Primary metric calculation + documented H1 evidence-based tie-break hierarchy
        sec_margin = _secondary_safety_margin(
            sec_val, sec_status, sec_pass, request.secondary_operator, request.secondary_limit_pct
        )
        ab_pref = 0 if ad_id in ab_winners else 1
        pass_clearances_cnt = sum(1 for cl in clearances if cl.status == "pass")
        lang_rank = _scope_language_alignment_rank(
            str(scope_info.get("language") or ""),
            str(ad_meta.get("ad_copy") or ""),
        )
        exclusions: list[str] = []
        if outcome_status != "confirmed" or qualifying_outcomes is None:
            primary_dict = {
                "name": request.objective,
                "value": None,
                "unit": "count" if request.objective == "max_confirmed_outcomes" else "USD",
                "status": outcome_status,
            }
            exclusions.append(f"outcome_status:{outcome_status}")
            sort_key = (float("inf"),)
        elif request.objective == "cost_per_outcome":
            if qualifying_outcomes <= 0:
                primary_dict = {"name": "cost_per_outcome", "value": None, "unit": "USD", "status": "unavailable"}
                exclusions.append("zero_qualifying_outcomes")
                sort_key = (float("inf"),)
            else:
                cpo_exact = round(spend_usd / qualifying_outcomes, 9)
                cpo = round(spend_usd / qualifying_outcomes, 2)
                primary_dict = {"name": "cost_per_outcome", "value": cpo, "unit": "USD", "status": "confirmed"}
                sort_key = (
                    cpo_exact,
                    -sec_margin,
                    ab_pref,
                    -pass_clearances_cnt,
                    lang_rank,
                    -float(qualifying_outcomes),
                    scope_id,
                    ad_id,
                )
        elif request.objective == "net_value":
            if ad_id in finance_terms:
                ft = finance_terms[ad_id]
                unit_val: float | None = ft.contribution_usd
                inc_applies = ft.incentive_applies
            else:
                unit_val = request.outcome_value_usd
                inc_applies = True
            if unit_val is None:
                primary_dict = {"name": "net_value", "value": None, "unit": "USD", "status": "unavailable"}
                exclusions.append("missing_outcome_value_usd")
                sort_key = (float("inf"),)
            else:
                nv = compute_net_value(
                    qualifying_outcomes,
                    spend_usd,
                    unit_val,
                    incentive_cost_usd=request.incentive_cost_usd,
                    incentive_applies=inc_applies,
                )
                nv_round = round(nv, 2)
                primary_dict = {"name": "net_value", "value": nv_round, "unit": "USD", "status": "confirmed"}
                if nv <= 0:
                    exclusions.append("non_positive_net_value")
                eff = round((nv / spend_usd) if spend_usd > 0 else 0.0, 9)
                sort_key = (
                    -eff,
                    -sec_margin,
                    ab_pref,
                    -pass_clearances_cnt,
                    lang_rank,
                    -nv,
                    scope_id,
                    ad_id,
                )
        elif request.objective == "max_confirmed_outcomes":
            primary_dict = {
                "name": "max_confirmed_outcomes",
                "value": int(qualifying_outcomes),
                "unit": "count",
                "status": "confirmed",
            }
            if qualifying_outcomes <= 0:
                exclusions.append("zero_qualifying_outcomes")
            if is_indiv and block_price is not None and spend_usd > 0 and floor_proj:
                proj = float(math.floor((block_price / spend_usd) * qualifying_outcomes))
                sort_key = (-proj, -sec_margin, ab_pref, block_price, scope_id, ad_id)
            else:
                eff = round((qualifying_outcomes / spend_usd) if spend_usd > 0 else 0.0, 9)
                sort_key = (
                    -eff,
                    -sec_margin,
                    ab_pref,
                    -pass_clearances_cnt,
                    lang_rank,
                    -float(qualifying_outcomes),
                    scope_id,
                    ad_id,
                )
        else:
            raise ValueError(f"Unsupported objective: {request.objective}")

        if sec_bound_override_pass is True:
            pass  # Deterministic worst-case adjudication bound passes limit per explicit question spec
        elif sec_bound_override_pass is False:
            exclusions.append("secondary_worst_case_limit_failed")
        elif sec_status != "confirmed":
            exclusions.append(f"secondary_status:{sec_status}")
        elif sec_pass is not True:
            exclusions.append("secondary_limit_failed")

        if scope_cap is not None and scope_cap <= 0:
            exclusions.append("scope_cap_zero")
        if ad_cap is not None and ad_cap <= 0:
            exclusions.append("ad_limit_zero")
        if rem_cap is not None and rem_cap <= 0:
            exclusions.append("remaining_capacity_zero")
        if effective_ad_cap is not None and effective_ad_cap <= 0:
            exclusions.append("effective_ad_cap_zero")
        if is_indiv:
            if block_price is None or block_price <= 0:
                exclusions.append("invalid_indivisible_block_price")
            elif effective_ad_cap is not None and block_price > effective_ad_cap:
                exclusions.append("indivisible_block_exceeds_effective_ad_cap")
            elif scope_cap is not None and block_price > scope_cap:
                exclusions.append("indivisible_block_exceeds_scope_cap")
        for cl in clearances:
            if cl.status != "pass":
                exclusions.append(f"creative_clearance_{cl.status}:{cl.gate_name}")

        evaluations.append(
            CandidateEvaluation(
                scope_id=scope_id,
                ad_id=ad_id,
                delivery_ids=dids,
                spend_usd=spend_usd,
                qualifying_outcomes=qualifying_outcomes,
                primary_metric=primary_dict,
                secondary_metric=secondary_dict,
                scope_cap_usd=scope_cap,
                ad_cap_usd=ad_cap,
                remaining_capacity=rem_cap,
                capacity_spend_cap_usd=capacity_spend_cap,
                effective_ad_cap_usd=effective_ad_cap,
                is_indivisible=is_indiv,
                block_price_usd=block_price,
                creative_clearances=tuple(clearances),
                eligible_for_funding=(len(exclusions) == 0),
                exclusion_reasons=tuple(sorted(set(exclusions))),
                efficiency_sort_key=sort_key,
            )
        )

    return evaluations


def _indivisible_fits(
    cand: CandidateEvaluation,
    rem_budget: float,
    rem_scope_cap: float,
) -> bool:
    if cand.block_price_usd is None or cand.block_price_usd <= 0:
        return False
    price = float(cand.block_price_usd)
    if price > rem_budget + 1e-9:
        return False
    if price > rem_scope_cap + 1e-9:
        return False
    if cand.effective_ad_cap_usd is not None and price > float(cand.effective_ad_cap_usd) + 1e-9:
        return False
    return True


def _allocate_indivisible(
    fundable: list[CandidateEvaluation],
    budget_usd: float,
    request: RequestContext,
) -> list[dict[str, Any]]:
    single_block, floor_proj = question_requires_single_block_and_floor_projection(request.question)
    feasible = [
        c
        for c in fundable
        if _indivisible_fits(
            c,
            rem_budget=budget_usd,
            rem_scope_cap=float("inf") if c.scope_cap_usd is None else float(c.scope_cap_usd),
        )
    ]
    if not feasible:
        return []

    def block_value(c: CandidateEvaluation) -> float:
        q = float(c.qualifying_outcomes or 0)
        price = float(c.block_price_usd or 0.0)
        if request.objective == "max_confirmed_outcomes":
            if floor_proj and c.spend_usd > 0:
                return float(math.floor((price / c.spend_usd) * q))
            return q
        if request.objective == "net_value":
            return float(c.primary_metric.get("value") or 0.0)
        return -float(c.primary_metric.get("value") or float("inf"))

    if single_block:
        best = max(feasible, key=lambda c: (block_value(c), -float(c.block_price_usd or 0.0)))
        return [
            {
                "ad_variant_id": best.ad_id,
                "scope": {"scope_id": best.scope_id},
                "allocation_usd": _clean_amount(float(best.block_price_usd or 0.0)),
            }
        ]

    best_subset: list[CandidateEvaluation] = []
    best_score = (float("-inf"), 0.0)

    def backtrack(idx: int, rem_b: float, scope_used: dict[str, float], chosen: list[CandidateEvaluation]) -> None:
        nonlocal best_subset, best_score
        total_val = sum(block_value(x) for x in chosen)
        total_spent = sum(float(x.block_price_usd or 0.0) for x in chosen)
        score = (total_val, -total_spent)
        if chosen and score > best_score:
            best_score = score
            best_subset = list(chosen)
        if idx >= len(feasible):
            return
        cand = feasible[idx]
        price = float(cand.block_price_usd or 0.0)
        used = scope_used.get(cand.scope_id, 0.0)
        sc_rem = float("inf") if cand.scope_cap_usd is None else max(0.0, float(cand.scope_cap_usd) - used)
        if _indivisible_fits(cand, rem_budget=rem_b, rem_scope_cap=sc_rem):
            scope_used[cand.scope_id] = used + price
            chosen.append(cand)
            backtrack(idx + 1, rem_b - price, scope_used, chosen)
            chosen.pop()
            scope_used[cand.scope_id] = used
        backtrack(idx + 1, rem_b, scope_used, chosen)

    backtrack(0, budget_usd, {}, [])
    return [
        {
            "ad_variant_id": c.ad_id,
            "scope": {"scope_id": c.scope_id},
            "allocation_usd": _clean_amount(float(c.block_price_usd or 0.0)),
        }
        for c in best_subset
    ]


def plan_request(
    data: ChallengeData,
    request: RequestContext,
    media_manifest: dict[str, Any] | None = None,
    media_observations: dict[str, Any] | None = None,
) -> AllocationPlanResult:
    """Produce a complete deterministic allocation, metrics, comparison, and policy plan for a request."""
    candidates = evaluate_candidates(
        data,
        request,
        media_manifest=media_manifest,
        media_observations=media_observations,
    )
    fundable = [c for c in candidates if c.eligible_for_funding]

    allocations: list[dict[str, Any]] = []
    if request.budget_usd > 0 and fundable:
        has_indiv = any(c.is_indivisible for c in fundable)
        if has_indiv and all(c.is_indivisible for c in fundable):
            allocations = _allocate_indivisible(fundable, request.budget_usd, request)
        else:
            ordered = sorted(fundable, key=lambda c: c.efficiency_sort_key)
            rem_budget = float(request.budget_usd)
            rem_scope: dict[str, float] = {}
            single_block, _ = question_requires_single_block_and_floor_projection(request.question)
            indiv_used = False
            for cand in ordered:
                if rem_budget <= 0:
                    break
                if cand.scope_id not in rem_scope:
                    rem_scope[cand.scope_id] = (
                        float("inf") if cand.scope_cap_usd is None else float(cand.scope_cap_usd)
                    )
                sc_rem = rem_scope[cand.scope_id]
                if cand.is_indivisible:
                    if single_block and indiv_used:
                        continue
                    if _indivisible_fits(cand, rem_budget=rem_budget, rem_scope_cap=sc_rem):
                        price = float(cand.block_price_usd or 0.0)
                        allocations.append(
                            {
                                "ad_variant_id": cand.ad_id,
                                "scope": {"scope_id": cand.scope_id},
                                "allocation_usd": _clean_amount(price),
                            }
                        )
                        rem_budget -= price
                        if sc_rem != float("inf"):
                            rem_scope[cand.scope_id] = sc_rem - price
                        indiv_used = True
                    continue

                eff_cap = float("inf") if cand.effective_ad_cap_usd is None else float(cand.effective_ad_cap_usd)
                amount = min(rem_budget, sc_rem, eff_cap)
                if amount > 0:
                    allocations.append(
                        {
                            "ad_variant_id": cand.ad_id,
                            "scope": {"scope_id": cand.scope_id},
                            "allocation_usd": _clean_amount(amount),
                        }
                    )
                    rem_budget -= amount
                    if sc_rem != float("inf"):
                        rem_scope[cand.scope_id] = sc_rem - amount

    total_allocated = sum(float(a["allocation_usd"]) for a in allocations)
    unallocated = _clean_amount(max(0.0, float(request.budget_usd) - total_allocated))

    decision_metrics = [
        {
            "ad_variant_id": c.ad_id,
            "scope": {"scope_id": c.scope_id},
            "spend_usd": c.spend_usd,
            "qualifying_outcomes": c.qualifying_outcomes,
            "primary": c.primary_metric,
            "secondary": c.secondary_metric,
        }
        for c in candidates
    ]

    lims_df = data.limits_for(request, eligible_only=True, active_only=True)
    test_options: list[TestSlotOption] = []
    if not lims_df.empty:
        for _, lrow in lims_df.iterrows():
            test_options.extend(
                parse_test_feasibility(request, lrow.to_dict(), available_for_test_usd=float(unallocated))
            )

    ab_assessments = evaluate_ab_comparisons_for_request(data, request)
    peer_assessments = evaluate_peer_comparability(data, request)
    inelig_audit = data.audit_ineligible_deliveries_for(request).to_dict("records")

    return AllocationPlanResult(
        case_id=request.case_id,
        allocations=allocations,
        unallocated_budget_usd=unallocated,
        decision_metrics=decision_metrics,
        candidates=candidates,
        ab_comparisons=ab_assessments,
        peer_benchmarks=peer_assessments,
        test_feasibility=test_options,
        ineligible_audit_deliveries=inelig_audit,
    )

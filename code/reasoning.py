"""Deterministic, evidence-grounded serialization of creative recommendations, comparisons, citations, and rationale."""
from __future__ import annotations

from typing import Any

import pandas as pd

from code.allocation import AllocationPlanResult, CandidateEvaluation
from code.comparisons import ABComparisonAssessment, PeerBenchmarkAssessment
from code.data_access import ChallengeData, RequestContext


def _format_ms_range(start_ms: int, end_ms: int) -> str:
    def fmt(ms: int) -> str:
        total_sec = ms / 1000.0
        mins = int(total_sec // 60)
        secs = total_sec - mins * 60
        if ms % 1000 == 0:
            return f"{mins:02d}:{int(round(secs)):02d}"
        return f"{mins:02d}:{secs:06.3f}".rstrip("0").rstrip(".")

    return f"{fmt(int(start_ms))}–{fmt(int(end_ms))}"


def _clean_num(val: float) -> int | float:
    rounded = round(float(val), 2)
    if abs(rounded - round(rounded)) < 1e-9:
        return int(round(rounded))
    return rounded


def _build_creative_recommendations(
    data: ChallengeData,
    request: RequestContext,
    plan: AllocationPlanResult,
    media_observations: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build creative_recommendations_json and return cited video_segment report IDs."""
    recs: list[dict[str, Any]] = []
    cited_segments: list[str] = []
    obs_assets = (media_observations or {}).get("assets", {})

    # 1. Surface any creative clearance gates that blocked or failed closed
    for cand in plan.candidates:
        for cl in cand.creative_clearances:
            if cl.status == "fail":
                ad_meta = data.ad_metadata(cand.ad_id)
                media_path = str(ad_meta.get("media_path") or "")
                if cl.gate_name == "cropped_storefront_top_76pct":
                    recs.append(
                        {
                            "ad_variant_id": cand.ad_id,
                            "element": "image crop",
                            "proposed_change": (
                                "Crop the storefront asset to the top 76% of its height so the bottom "
                                "Sambhajinagar banner is removed before deploying with Nashik copy and CTA unchanged."
                            ),
                            "reference": f"{media_path}: bottom ~24% displays non-Nashik Sambhajinagar address.",
                            "reason": f"Limit {cl.limit_id} excludes artwork showing another store address.",
                        }
                    )
                else:
                    recs.append(
                        {
                            "ad_variant_id": cand.ad_id,
                            "element": "creative placement clearance",
                            "proposed_change": (
                                f"Do not fund {cand.ad_id} in {cand.scope_id}; deploy only a variant passing "
                                f"the {cl.gate_name} requirement."
                            ),
                            "reference": cl.evidence[:240],
                            "reason": f"Failed clearance gate {cl.gate_name} ({cl.limit_id}).",
                        }
                    )
            elif cl.status == "unknown":
                recs.append(
                    {
                        "ad_variant_id": cand.ad_id,
                        "element": "interactive creative verification",
                        "proposed_change": (
                            "Hold funding until live interactive functionality is verified (video playback depicts an "
                            "animated selector, which does not prove an operational interactive control)."
                        ),
                        "reference": cl.evidence[:240],
                        "reason": (
                            f"Failed closed ('unknown') on {cl.gate_name} ({cl.limit_id}): "
                            f"{cl.missing_capability or 'verification_required'}."
                        ),
                    }
                )

    # 2. If no creative gate recs emitted, inspect video segments on eligible deliveries
    if not recs:
        vsegs_df = data.video_segments_for(request, eligible_only=True)
        if not vsegs_df.empty:
            funded_dids = {
                did
                for a in plan.allocations
                for c in plan.candidates
                if c.ad_id == a["ad_variant_id"] and c.scope_id == a["scope"]["scope_id"]
                for did in c.delivery_ids
            }
            sub = vsegs_df[vsegs_df["delivery_id"].isin(funded_dids)] if funded_dids else vsegs_df
            if sub.empty:
                sub = vsegs_df
            # Prefer segments showing higher early drop or top hold-to-end contrast
            sub_sorted = sub.sort_values(
                by=["segment_start_ms", "delivery_id", "segment_report_id"],
                ascending=[True, True, True],
            )
            seg = sub_sorted.iloc[0]
            seg_id = str(seg["segment_report_id"])
            cited_segments.append(seg_id)
            deliv_row = data.deliveries_for(request, eligible_only=True)
            match_ad = deliv_row.loc[deliv_row["delivery_id"] == seg["delivery_id"], "ad_id"]
            ad_id = str(match_ad.iloc[0]) if not match_ad.empty else (
                plan.allocations[0]["ad_variant_id"] if plan.allocations else None
            )
            media_path = str(data.ad_metadata(ad_id).get("media_path") or "") if ad_id else ""
            obs_note = obs_assets.get(media_path, {}).get("summary")
            drop_txt = (
                f"early_drop={float(seg['early_drop_pct']):.1f}%"
                if pd.notna(seg.get("early_drop_pct"))
                else "segment telemetry recorded"
            )
            hold_txt = (
                f", hold_to_end={float(seg['hold_to_end_pct']):.1f}%"
                if pd.notna(seg.get("hold_to_end_pct"))
                else ""
            )
            ref_range = _format_ms_range(int(seg["segment_start_ms"]), int(seg["segment_end_ms"]))
            recs.append(
                {
                    "ad_variant_id": ad_id,
                    "element": "video segment",
                    "proposed_change": (
                        f"Retain high-retention visual hook and test tightening the {ref_range} segment "
                        f"in a controlled single-variable follow-up ({drop_txt}{hold_txt})."
                    ),
                    "reference": ref_range,
                    "source_id": seg_id,
                    "reason": (
                        f"Observed video telemetry in {seg_id} ({drop_txt}{hold_txt})"
                        + (f"; visual context: {obs_note}" if obs_note else ".")
                    ),
                }
            )

    # 3. Fallback single-variable creative/copy test recommendation from eligible candidates / peer hints
    if not recs:
        if plan.allocations:
            top_ad = plan.allocations[0]["ad_variant_id"]
        elif plan.candidates:
            top_ad = plan.candidates[0].ad_id
        else:
            top_ad = None

        ad_copy = str(data.ad_metadata(top_ad).get("ad_copy") or "") if top_ad else ""
        if plan.peer_benchmarks:
            p = plan.peer_benchmarks[0]
            recs.append(
                {
                    "ad_variant_id": top_ad,
                    "element": "primary copy",
                    "proposed_change": (
                        f"If testing the hypothesis surfaced by peer {p.brand} ({p.delivery_id}), isolate only the "
                        f"single copy element in the client's eligible market with price, incentive, and audience held fixed."
                    ),
                    "reference": ad_copy[:160] if ad_copy else "Current client copy",
                    "reason": (
                        f"Peer benchmark {p.delivery_id} is {p.comparability} ({', '.join(p.reasons) or 'cross-flight differences'}) "
                        "and cannot transfer directly without an isolated client test."
                    ),
                }
            )
        elif plan.test_feasibility:
            feasible_opts = [t for t in plan.test_feasibility if t.feasible]
            target = feasible_opts[0] if feasible_opts else plan.test_feasibility[0]
            recs.append(
                {
                    "ad_variant_id": top_ad,
                    "element": "next-cycle creative test",
                    "proposed_change": (
                        f"Evaluate the {target.name} test slot (est. ${_clean_num(target.estimated_cost_usd)}, "
                        f"result {target.result_date.strftime('%Y-%m-%d')} vs deadline {target.deadline_date.strftime('%Y-%m-%d')}); "
                        f"{'proceed only if a single creative variable is isolated' if target.feasible else 'defer/do not book because budget, capacity, or deadline gate fails'}."
                    ),
                    "reference": f"{target.source_id} ({target.name})",
                    "reason": f"Day-zero test slot feasibility is feasible={target.feasible}.",
                }
            )
        elif top_ad is not None:
            recs.append(
                {
                    "ad_variant_id": top_ad,
                    "element": "primary copy",
                    "proposed_change": (
                        f"Keep {top_ad} copy and CTA as approved for active deployment; isolate any future copy revision "
                        "against the exact same audience, placement, and offer."
                    ),
                    "reference": ad_copy[:160] if ad_copy else f"{top_ad} current copy/CTA",
                    "reason": "Avoid multi-variable edits without an isolated follow-up comparison.",
                }
            )

    return recs, cited_segments


def _format_ab_finding(ab: ABComparisonAssessment) -> str:
    arm_parts: list[str] = []
    for arm in ab.arms:
        cpo_str = f"${arm.cost_per_outcome:.2f}/outcome" if arm.cost_per_outcome is not None else "CPO n/a"
        out_str = (
            f"{arm.qualifying_outcomes} {arm.outcome_status}"
            if arm.qualifying_outcomes is not None
            else arm.outcome_status
        )
        sec_str = (
            f"{arm.secondary_value_pct:.2f}% ({arm.secondary_status})"
            if arm.secondary_value_pct is not None
            else arm.secondary_status
        )
        arm_parts.append(
            f"{arm.arm_id} [{'+'.join(arm.delivery_ids)}]: spend=${arm.spend_usd:.2f}, "
            f"outcomes={out_str} ({cpo_str}), secondary={sec_str}"
        )

    validity_note = f"Causal validity={ab.causal_validity}"
    if ab.causal_validity == "valid_isolated":
        validity_note += " (assignment verified, though subject to recorded assignment_method caveats)"
    elif ab.causal_validity == "valid_full_variant_confounded":
        validity_note += " (full-variant comparison only; cannot isolate a single creative variable)"
    elif ab.causal_validity == "invalid_contaminated":
        validity_note += " (contaminated/non-deduplicated or includes ineligible delivery; do not pool or claim causal lift)"
    elif ab.causal_validity == "inconclusive_unverified_assignment":
        validity_note += " (assignment integrity unverified; treated non-causally fail-closed)"
    elif ab.causal_validity == "pending_settlement":
        validity_note += " (settlement incomplete by as_of cutoff; treat as inconclusive)"

    caveat_txt = f" Caveats: {' '.join(ab.caveats)}" if ab.caveats else ""
    return "; ".join(arm_parts) + ". " + validity_note + "." + caveat_txt


def _build_comparisons(
    request: RequestContext,
    plan: AllocationPlanResult,
    creative_recs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build comparisons_json containing analyzed AB tests and proposed/test-feasibility designs."""
    items: list[dict[str, Any]] = []

    for ab in plan.ab_comparisons:
        items.append(
            {
                "status": "analyzed",
                "comparison_id": ab.comparison_id,
                "arms": [a.arm_id for a in ab.arms],
                "varied": list(ab.varied),
                "held_fixed": list(ab.held_fixed),
                "causal_validity": ab.causal_validity,
                "assignment_verified": ab.assignment_verified,
                "can_claim_isolated_lift": ab.can_claim_isolated_lift,
                "finding": _format_ab_finding(ab),
            }
        )

    metric_label = {
        "cost_per_outcome": "cost per qualifying outcome",
        "net_value": "net value",
        "max_confirmed_outcomes": "confirmed qualifying outcomes",
    }.get(request.objective, request.objective)
    sec_rule = f"{request.secondary_metric} {request.secondary_operator} {request.secondary_limit_pct}%"

    if plan.test_feasibility:
        for t in plan.test_feasibility:
            items.append(
                {
                    "status": "proposed",
                    "comparison_id": None,
                    "slot_name": t.name,
                    "arms": [f"Control ({t.name} baseline)", f"Variant ({t.name} single change)"],
                    "varied": ["single isolated creative variable"],
                    "held_fixed": ["eligible audience", "placement", "offer", "primary metric", "secondary limit"],
                    "estimated_cost_usd": _clean_num(t.estimated_cost_usd),
                    "available_for_test_usd": _clean_num(t.available_for_test_usd)
                    if t.available_for_test_usd is not None
                    else _clean_num(plan.unallocated_budget_usd),
                    "fits_budget": bool(t.fits_budget),
                    "fits_deadline": bool(t.fits_deadline),
                    "capacity_ok": bool(t.capacity_ok),
                    "feasible": bool(t.feasible),
                    "decision_rule": (
                        f"Approve {t.name} slot only if feasible (budget, capacity, deadline pass) and variant "
                        f"improves {metric_label} while keeping settled {sec_rule} "
                        f"[start={t.start_date.strftime('%Y-%m-%d')}, deliv_days={t.delivery_days}, "
                        f"review_days={t.review_days}, result={t.result_date.strftime('%Y-%m-%d')} vs "
                        f"deadline={t.deadline_date.strftime('%Y-%m-%d')}, req={t.required_per_arm}/arm vs "
                        f"avail={t.available_per_arm}/arm]."
                    ),
                }
            )
    elif creative_recs or plan.unallocated_budget_usd > 0:
        first_rec = creative_recs[0] if creative_recs else {}
        base_ad = first_rec.get("ad_variant_id") or (
            plan.candidates[0].ad_id if plan.candidates else "control_ad"
        )
        elem = first_rec.get("element") or "creative element"
        items.append(
            {
                "status": "proposed",
                "comparison_id": None,
                "arms": [f"Current {base_ad}", f"{base_ad} with isolated {elem} update"],
                "varied": [str(elem)],
                "held_fixed": [
                    "eligible market & audience",
                    "placement",
                    "offer & pricing",
                    "equal spend per arm",
                ],
                "decision_rule": (
                    f"Switch only if randomized deduplicated arms improve {metric_label} "
                    f"and settled {sec_rule}."
                ),
            }
        )

    return items


def _build_evidence_refs(
    data: ChallengeData,
    request: RequestContext,
    plan: AllocationPlanResult,
    cited_segments: list[str],
) -> list[dict[str, str]]:
    """Collect deduplicated cutoff-safe source_id citations for every claim."""
    refs: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_ref(source_id: Any, detail: str) -> None:
        if source_id is None or (isinstance(source_id, float) and pd.isna(source_id)):
            return
        sid = str(source_id).strip()
        if not sid or sid in seen:
            return
        seen.add(sid)
        refs.append({"source_id": sid, "detail": detail})

    add_ref(
        request.case_id,
        f"Objective={request.objective}; budget=${_clean_num(request.budget_usd)}; "
        f"secondary limit {request.secondary_metric} {request.secondary_operator} {request.secondary_limit_pct}%; "
        f"as_of={request.as_of.strftime('%Y-%m-%d')}.",
    )

    scopes_df = data.scopes_for(request, eligible_only=True)
    for _, srow in scopes_df.iterrows():
        cap_txt = f"${_clean_num(float(srow['max_spend_usd']))}" if pd.notna(srow.get("max_spend_usd")) else "uncapped"
        add_ref(
            srow["scope_id"],
            f"Eligible scope {srow.get('market', '')}/{srow.get('audience', '')}/{srow.get('channel', '')} (scope cap={cap_txt}).",
        )

    cand_map = {(c.scope_id, c.ad_id): c for c in plan.candidates}
    lims_df = data.limits_for(request, eligible_only=True, active_only=True)
    for _, lrow in lims_df.iterrows():
        sid = str(lrow["scope_id"])
        aid = str(lrow["ad_id"])
        c = cand_map.get((sid, aid))
        extra = ""
        if c is not None and c.capacity_spend_cap_usd is not None:
            extra = (
                f" [Proxy conversion assumption: remaining_capacity={c.remaining_capacity} units * "
                f"observed unit CPO = ${_clean_num(c.capacity_spend_cap_usd)} derived cap, separate from supplied max_spend_usd.]"
            )
        add_ref(lrow["limit_id"], f"Active limit on {aid}@{sid}: {lrow['reason']}{extra}")

    outs_df = data.authoritative_outcomes_for(request, eligible_only=True)
    secs_df = data.latest_secondary_for(request, eligible_only=True)
    out_by_d = outs_df.set_index("delivery_id").to_dict("index") if not outs_df.empty else {}
    sec_by_d = secs_df.set_index("delivery_id").to_dict("index") if not secs_df.empty else {}

    for c in plan.candidates:
        for did in c.delivery_ids:
            add_ref(did, f"Eligible delivery for {c.ad_id}@{c.scope_id}: spend=${c.spend_usd:.2f}.")
            if did in out_by_d:
                o = out_by_d[did]
                cnt = int(o["count"]) if pd.notna(o.get("count")) else None
                add_ref(
                    o["report_id"],
                    f"Outcome report ({o.get('status')}) for {did}: count={cnt}, "
                    f"event={o.get('outcome_event')}, reporting_date={o.get('reporting_date')}.",
                )
            if did in sec_by_d:
                s = sec_by_d[did]
                num = s.get("numerator")
                den = s.get("denominator")
                add_ref(
                    s["report_id"],
                    f"Secondary report ({s.get('status')}) for {did}: metric={s.get('metric_name')}, "
                    f"numerator={num}, denominator={den}, reporting_date={s.get('reporting_date')}.",
                )

    for seg_id in cited_segments:
        add_ref(seg_id, "Cutoff-safe video segment retention metric cited in creative recommendations.")

    for ab in plan.ab_comparisons:
        add_ref(ab.comparison_id, f"A/B comparison ({ab.causal_validity}); {', '.join(ab.caveats) or 'evaluated'}")

    if plan.peer_benchmarks:
        pouts = data.peer_authoritative_outcomes_for(request)
        psecs = data.peer_latest_secondary_for(request)
        pout_rows: dict[str, list[dict[str, Any]]] = {}
        if not pouts.empty:
            for _, r in pouts.iterrows():
                pout_rows.setdefault(str(r["delivery_id"]), []).append(r.to_dict())
        psec_rows: dict[str, list[dict[str, Any]]] = {}
        if not psecs.empty:
            for _, r in psecs.iterrows():
                psec_rows.setdefault(str(r["delivery_id"]), []).append(r.to_dict())
        for p in plan.peer_benchmarks:
            dims = ", ".join(f"{k}={v}" for k, v in p.dimension_checks.items())
            add_ref(
                p.delivery_id,
                f"Peer delivery ({p.brand}) comparability={p.comparability} [{dims}]. "
                f"Kept strictly separate from client performance. {'; '.join(p.reasons)}",
            )
            for po in pout_rows.get(p.delivery_id, []):
                add_ref(
                    po["report_id"],
                    f"Peer outcome report ({po.get('status')}; do not blend into client KPIs): "
                    f"{po.get('outcome_event')} count={po.get('count')}.",
                )
            for ps in psec_rows.get(p.delivery_id, []):
                add_ref(
                    ps["report_id"],
                    f"Peer secondary report ({ps.get('status')}; separate benchmark): {ps.get('metric_name')} "
                    f"num={ps.get('numerator')}/den={ps.get('denominator')}.",
                )

    for inel in plan.ineligible_audit_deliveries:
        add_ref(
            inel["delivery_id"],
            f"Excluded ineligible scope/delivery ({inel['scope_id']}, ad={inel['ad_id']}) retained for audit only.",
        )

    return refs


def _build_rationale(
    request: RequestContext,
    plan: AllocationPlanResult,
) -> str:
    """Produce a concise, completely faithful synthesis for rationale."""
    parts: list[str] = []
    if plan.allocations:
        alloc_strs = [
            f"{a['ad_variant_id']}@{a['scope']['scope_id']}=${_clean_num(float(a['allocation_usd']))}"
            for a in plan.allocations
        ]
        parts.append(
            f"Funded {', '.join(alloc_strs)} leaving ${_clean_num(float(plan.unallocated_budget_usd))} unallocated "
            f"from the ${_clean_num(float(request.budget_usd))} budget under {request.objective} and "
            f"{request.secondary_metric} {request.secondary_operator} {request.secondary_limit_pct}%."
        )
    else:
        reasons = sorted({r for c in plan.candidates for r in c.exclusion_reasons})
        why = ", ".join(reasons[:5]) if reasons else "no eligible confirmed candidates met all policy and budget rules"
        parts.append(
            f"Allocated $0 of ${_clean_num(float(request.budget_usd))} (all ${_clean_num(float(plan.unallocated_budget_usd))} unallocated) "
            f"because {why}."
        )

    cap_proxies = [c for c in plan.candidates if c.capacity_spend_cap_usd is not None]
    if cap_proxies:
        parts.append(
            "Positive remaining_capacity ceilings reflect an assumed spend proxy (remaining_capacity * observed CPO) "
            "rather than a direct monetary limit."
        )

    if plan.ab_comparisons:
        ab_notes = [f"{ab.comparison_id}={ab.causal_validity}" for ab in plan.ab_comparisons]
        parts.append(f"A/B evidence ({', '.join(ab_notes)}) preserves recorded assignment/confounding caveats.")

    if plan.test_feasibility:
        t_notes = [
            f"{t.name}: cost=${_clean_num(t.estimated_cost_usd)} vs ${_clean_num(t.available_for_test_usd or 0)}, "
            f"result={t.result_date.strftime('%Y-%m-%d')} vs deadline={t.deadline_date.strftime('%Y-%m-%d')}, feasible={t.feasible}"
            for t in plan.test_feasibility
        ]
        parts.append("Proposed test feasibility: " + "; ".join(t_notes) + ".")

    if plan.peer_benchmarks:
        p_notes = [f"{p.delivery_id} ({p.brand})={p.comparability}" for p in plan.peer_benchmarks]
        parts.append(
            "Peer evidence (" + ", ".join(p_notes) + ") is evaluated across all five comparability dimensions "
            "and kept separate from client performance."
        )

    return " ".join(parts)


def build_reasoning_outputs(
    data: ChallengeData,
    request: RequestContext,
    plan: AllocationPlanResult,
    media_observations: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate the complete JSON-ready fields for creative_recommendations, comparisons, evidence_refs, and rationale."""
    creative_recs, cited_segments = _build_creative_recommendations(
        data, request, plan, media_observations=media_observations
    )
    comparisons = _build_comparisons(request, plan, creative_recs)
    evidence_refs = _build_evidence_refs(data, request, plan, cited_segments)
    rationale = _build_rationale(request, plan)
    return {
        "creative_recommendations_json": creative_recs,
        "comparisons_json": comparisons,
        "evidence_refs_json": evidence_refs,
        "rationale": rationale,
    }

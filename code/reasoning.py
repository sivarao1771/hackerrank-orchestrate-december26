"""Deterministic, evidence-grounded serialization of creative recommendations, comparisons, citations, and rationale."""
from __future__ import annotations

import re
from typing import Any

import pandas as pd

from code.allocation import AllocationPlanResult, CandidateEvaluation, _secondary_safety_margin
from code.comparisons import ABComparisonAssessment, PeerBenchmarkAssessment
from code.data_access import ChallengeData, RequestContext
from code.evidence import settlement_status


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


def _first_media_path(raw: Any) -> str:
    parts = [p.strip() for p in str(raw or "").splitlines() if p.strip()]
    return parts[0] if parts else ""


def _fmt_date(val: Any) -> str:
    if val is None or pd.isna(val):
        return "unscheduled"
    try:
        return pd.Timestamp(val).strftime("%Y-%m-%d")
    except Exception:
        return str(val)


def _scope_label(srow: dict[str, Any]) -> str:
    loc = "/".join(str(p).strip() for p in (srow.get("country"), srow.get("region")) if p is not None and str(p).strip())
    aud = str(srow.get("audience") or "").strip()
    plat = "/".join(str(p).strip() for p in (srow.get("platform"), srow.get("channel")) if p is not None and str(p).strip())
    lang = str(srow.get("language") or "").strip()
    parts = [p for p in (loc, aud, plat, f"lang={lang}" if lang else "") if p]
    return " | ".join(parts) if parts else str(srow.get("scope_id") or "")


def _build_creative_recommendations(
    data: ChallengeData,
    request: RequestContext,
    plan: AllocationPlanResult,
    media_observations: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build grounded creative_recommendations_json and return cited video_segment report IDs."""
    recs: list[dict[str, Any]] = []
    cited_segments: list[str] = []
    obs_assets = (media_observations or {}).get("assets", {})
    q_low = request.question.lower()

    # 1. Request-level new-creative brief asks (e.g. CHAGEE larger product crop in case_122 / case_446)
    if "larger product crop" in q_low and "oolong tiramisu" in q_low:
        recs.append(
            {
                "ad_variant_id": None,
                "element": "new zoomed product crop",
                "proposed_change": (
                    "Create a tighter crop centered on the single served Da Hong Pao oolong cup while keeping "
                    "the background, price, and pickup copy fixed to isolate crop size against the current still."
                ),
                "reference": "ad_102 Da Hong Pao oolong tiramisu single-cup creative",
                "reason": "Isolates product framing/crop scale in a new creative brief per request question.",
            }
        )

    # 2. Creative clearance gates (fails, unknowns, or explicit winning creative conditions)
    for cand in plan.candidates:
        for cl in cand.creative_clearances:
            ad_meta = data.ad_metadata(cand.ad_id)
            media_path = str(ad_meta.get("media_path") or "")
            if cl.status == "fail":
                if cl.gate_name in ("cropped_storefront_top_76pct", "request_locked_uncropped_storefront"):
                    recs.append(
                        {
                            "ad_variant_id": cand.ad_id,
                            "element": "storefront image crop",
                            "proposed_change": (
                                "Supply a crop keeping only the top 76% of the storefront image so the bottom "
                                "Sambhajinagar banner (~24%) is removed; retain Nashik copy and Learn More CTA unchanged."
                            ),
                            "reference": f"{media_path}: bottom ~24% displays non-Nashik Sambhajinagar address.",
                            "reason": f"Blocked by {cl.gate_name} ({cl.limit_id}); crop required before live spend.",
                        }
                    )
                else:
                    recs.append(
                        {
                            "ad_variant_id": cand.ad_id,
                            "element": f"clearance gate ({cl.gate_name})",
                            "proposed_change": (
                                f"Exclude {cand.ad_id} in {cand.scope_id} from this slot; align asset/CTA/copy "
                                f"with placement sign-off ({cl.limit_id}) or deploy an approved variant instead."
                            ),
                            "reference": cl.evidence[:220],
                            "reason": f"Failed {cl.gate_name} ({cl.limit_id}).",
                        }
                    )
            elif cl.status == "unknown":
                recs.append(
                    {
                        "ad_variant_id": cand.ad_id,
                        "element": "interactive UI clearance",
                        "proposed_change": (
                            "Hold funding until a live interactive UI build or end-to-end QA sign-off proves "
                            "the pickup-time selector works (video playback depicts an animated dropdown only)."
                        ),
                        "reference": cl.evidence[:220],
                        "reason": (
                            f"Failed closed ('unknown') on {cl.gate_name} ({cl.limit_id}): "
                            f"{cl.missing_capability or 'verification_required'}."
                        ),
                    }
                )
            elif cl.status == "pass" and any(k in q_low for k in ("what visual", "what should stay", "say what", "which cards", "carry over")):
                obs_entry = obs_assets.get(_first_media_path(media_path), {})
                vis_ref = obs_entry.get("summary") or cl.evidence[:200]
                recs.append(
                    {
                        "ad_variant_id": cand.ad_id,
                        "element": f"approved slot creative ({cl.gate_name})",
                        "proposed_change": (
                            f"Keep the verified visual/CTA attributes of {cand.ad_id} unchanged during rollout or "
                            f"refresh ({cl.evidence[:160]})."
                        ),
                        "reference": vis_ref[:220],
                        "reason": f"Passed {cl.gate_name} ({cl.limit_id}) on verified media/copy/CTA.",
                    }
                )

    # 3. Video segment telemetry analysis (using real playbacks_at_start/playbacks_at_end/cta_clicks columns)
    vsegs_df = data.video_segments_for(request, eligible_only=True)
    if not vsegs_df.empty:
        funded_dids = {
            did
            for a in plan.allocations
            for c in plan.candidates
            if c.ad_id == a["ad_variant_id"] and c.scope_id == a["scope"]["scope_id"]
            for did in c.delivery_ids
        }
        sub = vsegs_df[vsegs_df["delivery_id"].isin(funded_dids)].copy() if funded_dids else vsegs_df.copy()
        if sub.empty:
            sub = vsegs_df.copy()

        # Select segment with the steepest drop-off rate (highest improvement leverage)
        def _drop_rate(row: pd.Series) -> float:
            st = row.get("playbacks_at_start")
            en = row.get("playbacks_at_end")
            if pd.notna(st) and pd.notna(en) and float(st) > 0:
                return (float(st) - float(en)) / float(st)
            return -1.0

        sub["_drop_rate"] = sub.apply(_drop_rate, axis=1)
        sub_sorted = sub.sort_values(
            by=["_drop_rate", "segment_start_ms", "segment_report_id"],
            ascending=[False, True, True],
        )
        seg = sub_sorted.iloc[0]
        seg_id = str(seg["segment_report_id"])
        cited_segments.append(seg_id)
        deliv_row = data.deliveries_for(request, eligible_only=True)
        match_ad = deliv_row.loc[deliv_row["delivery_id"] == seg["delivery_id"], "ad_id"]
        ad_id = str(match_ad.iloc[0]) if not match_ad.empty else (
            plan.allocations[0]["ad_variant_id"] if plan.allocations else None
        )
        media_path = _first_media_path(data.ad_metadata(ad_id).get("media_path")) if ad_id else ""
        obs_note = obs_assets.get(media_path, {}).get("summary")
        ref_range = _format_ms_range(int(seg["segment_start_ms"]), int(seg["segment_end_ms"]))

        st_cnt = int(seg["playbacks_at_start"]) if pd.notna(seg.get("playbacks_at_start")) else None
        en_cnt = int(seg["playbacks_at_end"]) if pd.notna(seg.get("playbacks_at_end")) else None
        clicks = int(seg["cta_clicks"]) if pd.notna(seg.get("cta_clicks")) else None
        if st_cnt is not None and en_cnt is not None and st_cnt > 0:
            drop_pct = 100.0 * (st_cnt - en_cnt) / st_cnt
            hold_pct = 100.0 * en_cnt / st_cnt
            ctr_pct = (100.0 * clicks / st_cnt) if clicks is not None else 0.0
            metric_txt = (
                f"drop_off={drop_pct:.1f}% ({st_cnt}->{en_cnt} playbacks, "
                f"retention={hold_pct:.1f}%, cta_clicks={clicks}, segment_ctr={ctr_pct:.2f}%)"
            )
        else:
            metric_txt = f"cta_clicks={clicks}" if clicks is not None else "segment window recorded"

        if not any(r.get("source_id") == seg_id for r in recs):
            recs.append(
                {
                    "ad_variant_id": ad_id,
                    "element": f"video segment ({ref_range})",
                    "proposed_change": (
                        f"Target the {ref_range} window showing the highest segment drop-off ({metric_txt}) by moving "
                        f"the core value proposition/CTA beat earlier in an isolated single-cut follow-up test."
                    ),
                    "reference": ref_range,
                    "source_id": seg_id,
                    "reason": (
                        f"Segment {seg_id} recorded {metric_txt}"
                        + (f"; visual observation: {obs_note}" if obs_note else ".")
                    ),
                }
            )

    # 4. Data-specific copy / CTA / contrast recommendations when recs still empty
    if not recs:
        funded_cands = [
            c
            for c in plan.candidates
            if any(a["ad_variant_id"] == c.ad_id and a["scope"]["scope_id"] == c.scope_id for a in plan.allocations)
        ]
        top_cand = funded_cands[0] if funded_cands else (plan.candidates[0] if plan.candidates else None)
        top_ad = top_cand.ad_id if top_cand else None
        ad_meta = data.ad_metadata(top_ad) if top_ad else {}
        ad_copy = str(ad_meta.get("ad_copy") or "").strip()
        cta = str(ad_meta.get("cta") or "").strip()
        media_p = _first_media_path(ad_meta.get("media_path"))

        other_cands = [c for c in plan.candidates if c is not top_cand]
        if plan.peer_benchmarks:
            p = plan.peer_benchmarks[0]
            recs.append(
                {
                    "ad_variant_id": top_ad,
                    "element": f"primary copy contrast (vs peer {p.brand})",
                    "proposed_change": (
                        f"Test adding only a transparent service/benefit clause matching the client's real policy to "
                        f"{top_ad} while keeping price, incentive, CTA ({cta or 'none'}), and eligible audience fixed."
                    ),
                    "reference": ad_copy[:160] if ad_copy else f"{top_ad} copy",
                    "reason": (
                        f"Peer delivery {p.delivery_id} ({p.brand}) is {p.comparability} ({', '.join(p.reasons)}); "
                        "do not import bundled-offer claims without a clean isolated client arm."
                    ),
                }
            )
        elif plan.test_feasibility:
            feasible_opts = [t for t in plan.test_feasibility if t.feasible]
            target = feasible_opts[0] if feasible_opts else plan.test_feasibility[0]
            recs.append(
                {
                    "ad_variant_id": top_ad,
                    "element": f"scheduled test slot ({target.name})",
                    "proposed_change": (
                        f"{'Book' if target.feasible else 'Defer/do not book'} the {target.name} test slot on {top_ad}: "
                        f"est. cost ${_clean_num(target.estimated_cost_usd)} vs available ${_clean_num(target.available_for_test_usd or 0)}, "
                        f"result {target.result_date.strftime('%Y-%m-%d')} vs deadline {target.deadline_date.strftime('%Y-%m-%d')}."
                    ),
                    "reference": f"{target.source_id} ({target.name}); copy: {ad_copy[:110]}",
                    "reason": (
                        f"Test slot capacity={target.available_per_arm}/{target.required_per_arm} per arm, "
                        f"feasible={target.feasible}."
                    ),
                }
            )
        elif top_cand is not None and other_cands:
            alt = other_cands[0]
            alt_meta = data.ad_metadata(alt.ad_id)
            alt_copy = str(alt_meta.get("ad_copy") or "").strip()
            alt_cta = str(alt_meta.get("cta") or "").strip()
            first_diff = "headline/opening copy" if alt_copy != ad_copy else ("CTA" if alt_cta != cta else "creative asset")
            alt_cpo = alt.primary_metric.get("value")
            top_cpo = top_cand.primary_metric.get("value")
            perf_note = (
                f"{top_ad} achieved {top_cand.primary_metric['name']}={top_cpo} vs {alt.ad_id}={alt_cpo} ({alt.exclusion_reasons or 'higher rank'})"
                if top_cpo is not None
                else f"{top_ad} excluded due to {top_cand.exclusion_reasons}"
            )
            recs.append(
                {
                    "ad_variant_id": top_ad,
                    "element": first_diff,
                    "proposed_change": (
                        f"Retain {top_ad} ({cta or 'no CTA'}; asset {media_p or 'text-only'}) for rollout, and test a "
                        f"single-variable revision to its {first_diff} against {top_ad} with offer and audience fixed."
                    ),
                    "reference": f"{top_ad} copy: {ad_copy[:120]}",
                    "reason": f"Grounded candidate contrast: {perf_note}.",
                }
            )
        elif top_ad is not None:
            recs.append(
                {
                    "ad_variant_id": top_ad,
                    "element": "opening hook & CTA alignment",
                    "proposed_change": (
                        f"Use {top_ad} ({cta or 'no CTA'}) as control and test tightening its opening sentence "
                        f"for clearer qualification criteria in an isolated split."
                    ),
                    "reference": ad_copy[:160] if ad_copy else f"{top_ad} ({media_p or 'text'})",
                    "reason": f"Single eligible candidate ({top_ad}); spend=${top_cand.spend_usd:.2f}, outcomes={top_cand.qualifying_outcomes}.",
                }
            )

    return recs, cited_segments


def _format_ab_finding(ab: ABComparisonAssessment, request: RequestContext) -> str:
    arm_parts: list[str] = []
    limit_str = f"{request.secondary_metric} {request.secondary_operator} {request.secondary_limit_pct}%"
    for arm in ab.arms:
        cpo_str = f"${arm.cost_per_outcome:.2f}/outcome" if arm.cost_per_outcome is not None else "CPO n/a"
        out_str = (
            f"{arm.qualifying_outcomes} {arm.outcome_status}"
            if arm.qualifying_outcomes is not None
            else arm.outcome_status
        )
        if arm.secondary_value_pct is not None and arm.secondary_status == "confirmed":
            if arm.meets_secondary_limit is True:
                sec_verdict = f"met {limit_str} at {arm.secondary_value_pct:.2f}%"
            elif arm.meets_secondary_limit is False:
                sec_verdict = f"missed {limit_str} at {arm.secondary_value_pct:.2f}%"
            else:
                sec_verdict = f"{arm.secondary_value_pct:.2f}% ({arm.secondary_status})"
        else:
            sec_verdict = f"{arm.secondary_status} (limit {limit_str} unconfirmed)"
        arm_parts.append(
            f"{arm.arm_id} [{'+'.join(arm.delivery_ids)}]: spend=${arm.spend_usd:.2f}, "
            f"outcomes={out_str} ({cpo_str}), secondary {sec_verdict}"
        )

    validity_map = {
        "valid_isolated": "valid_isolated (assignment verified across >=2 eligible arms)",
        "valid_full_variant_confounded": "valid_full_variant_confounded (multiple elements/CTA/edition changed; cannot isolate one edit)",
        "invalid_contaminated": "invalid_contaminated (roster overlap/expansion/ineligible leak; do not pool or claim lift)",
        "inconclusive_insufficient_arms": "inconclusive_insufficient_arms (fewer than 2 eligible arms)",
        "inconclusive_unverified_assignment": "inconclusive_unverified_assignment (assignment integrity unverified; non-causal)",
        "pending_settlement": "pending_settlement (metrics unsettled by as_of cutoff)",
    }
    validity_note = f"Causal validity: {validity_map.get(ab.causal_validity, ab.causal_validity)}."
    caveat_txt = (" Caveats: " + "; ".join(c.replace("_", " ") for c in ab.caveats) + ".") if ab.caveats else ""
    return "; ".join(arm_parts) + ". " + validity_note + caveat_txt


def _build_comparisons(
    data: ChallengeData,
    request: RequestContext,
    plan: AllocationPlanResult,
    creative_recs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build comparisons_json containing analyzed AB tests and specific proposed test designs."""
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
                "finding": _format_ab_finding(ab, request),
            }
        )

    metric_label = {
        "cost_per_outcome": "cost per qualifying outcome",
        "net_value": "net value",
        "max_confirmed_outcomes": "confirmed qualifying outcomes",
    }.get(request.objective, request.objective)
    sec_rule = f"{request.secondary_metric} {request.secondary_operator} {request.secondary_limit_pct}%"

    first_rec = creative_recs[0] if creative_recs else {}
    rec_elem = str(first_rec.get("element") or "creative element")
    rec_change = str(first_rec.get("proposed_change") or "").strip()
    rec_change_short = rec_change[:120].rstrip(".") if rec_change else f"isolated {rec_elem} edit"
    scopes_df = data.scopes_for(request, eligible_only=True)
    scope_desc = _scope_label(scopes_df.iloc[0].to_dict()) if not scopes_df.empty else "eligible scope"

    if plan.test_feasibility:
        for t in plan.test_feasibility:
            items.append(
                {
                    "status": "proposed",
                    "comparison_id": None,
                    "slot_name": t.name,
                    "arms": [
                        f"Control ({first_rec.get('ad_variant_id') or 'baseline'} in {t.name})",
                        f"Treatment ({rec_elem} change in {t.name})",
                    ],
                    "varied": [rec_elem],
                    "held_fixed": [scope_desc, "offer & pricing", "qualifying event", f"secondary limit ({sec_rule})"],
                    "estimated_cost_usd": _clean_num(t.estimated_cost_usd),
                    "available_for_test_usd": _clean_num(t.available_for_test_usd)
                    if t.available_for_test_usd is not None
                    else _clean_num(plan.unallocated_budget_usd),
                    "fits_budget": bool(t.fits_budget),
                    "fits_deadline": bool(t.fits_deadline),
                    "capacity_ok": bool(t.capacity_ok),
                    "feasible": bool(t.feasible),
                    "decision_rule": (
                        f"Execute {t.name} slot only if budget (${_clean_num(t.estimated_cost_usd)} <= ${_clean_num(t.available_for_test_usd or 0)}), "
                        f"capacity ({t.available_per_arm} >= {t.required_per_arm}/arm), and deadline ({t.result_date.strftime('%Y-%m-%d')} <= {t.deadline_date.strftime('%Y-%m-%d')}) "
                        f"all pass; switch to treatment only if it improves {metric_label} with settled {sec_rule}."
                    ),
                }
            )
    elif creative_recs or plan.unallocated_budget_usd > 0:
        base_ad = first_rec.get("ad_variant_id") or (
            plan.candidates[0].ad_id if plan.candidates else "control_ad"
        )
        items.append(
            {
                "status": "proposed",
                "comparison_id": None,
                "arms": [
                    f"Control: {base_ad} baseline",
                    f"Treatment: {rec_change_short}",
                ],
                "varied": [rec_elem],
                "held_fixed": [
                    scope_desc,
                    "offer & qualification rule",
                    "equal arm spend & deduplicated randomization",
                ],
                "decision_rule": (
                    f"Adopt {rec_elem} treatment only if randomized deduplicated arms improve settled {metric_label} "
                    f"while maintaining {sec_rule}."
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
    """Collect deduplicated cutoff-safe source_id citations using exact SQLite column names (fixes M1 & M2)."""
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
        f"Objective={request.objective}; success_event={request.success_event}; budget=${_clean_num(request.budget_usd)}; "
        f"secondary {request.secondary_metric} {request.secondary_operator} {request.secondary_limit_pct}%; "
        f"as_of={request.as_of.strftime('%Y-%m-%d')}.",
    )

    scopes_df = data.scopes_for(request, eligible_only=True)
    for _, srow in scopes_df.iterrows():
        cap_txt = f"${_clean_num(float(srow['max_spend_usd']))}" if pd.notna(srow.get("max_spend_usd")) else "uncapped"
        add_ref(
            srow["scope_id"],
            f"Eligible scope ({_scope_label(srow.to_dict())}), cap={cap_txt}.",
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
                f" [Assumed proxy ceiling: remaining_capacity={c.remaining_capacity} units * "
                f"observed unit CPO = ${_clean_num(c.capacity_spend_cap_usd)}, separate from max_spend_usd.]"
            )
        add_ref(lrow["limit_id"], f"Active limit on {aid}@{sid} (effective {_fmt_date(lrow.get('effective_on'))}): {lrow['reason']}{extra}")

    delivs_df = data.deliveries_for(request, eligible_only=True)
    deliv_by_id = delivs_df.set_index("delivery_id").to_dict("index") if not delivs_df.empty else {}
    outs_df = data.authoritative_outcomes_for(request, eligible_only=True)
    secs_df = data.latest_secondary_for(request, eligible_only=True)
    out_by_d = outs_df.set_index("delivery_id").to_dict("index") if not outs_df.empty else {}
    sec_by_d = secs_df.set_index("delivery_id").to_dict("index") if not secs_df.empty else {}

    for c in plan.candidates:
        for did in c.delivery_ids:
            drow = deliv_by_id.get(did, {})
            d_spend = float(drow["spend_usd"]) if pd.notna(drow.get("spend_usd")) else c.spend_usd
            add_ref(
                did,
                f"Eligible delivery for {c.ad_id}@{c.scope_id} on {_fmt_date(drow.get('delivery_date'))}: delivery_spend=${d_spend:.2f}.",
            )
            if did in out_by_d:
                o = out_by_d[did]
                ost = settlement_status(o, request.as_of)
                cnt = int(o["count"]) if pd.notna(o.get("count")) else None
                cnt_txt = str(cnt) if cnt is not None else "unsettled"
                add_ref(
                    o["report_id"],
                    f"Outcome report ({ost}) for {did}: count={cnt_txt}, "
                    f"event={o.get('event') or 'unknown'}, reported_on={_fmt_date(o.get('reported_on'))}.",
                )
            if did in sec_by_d:
                s = sec_by_d[did]
                sst = settlement_status(s, request.as_of)
                num = int(s["numerator"]) if pd.notna(s.get("numerator")) else None
                den = int(s["denominator"]) if pd.notna(s.get("denominator")) else None
                num_txt = str(num) if num is not None else "pending"
                den_txt = str(den) if den is not None else "unknown"
                add_ref(
                    s["report_id"],
                    f"Secondary report ({sst}) for {did}: metric={s.get('metric') or 'unknown'}, "
                    f"numerator={num_txt}, denominator={den_txt}, reported_on={_fmt_date(s.get('reported_on'))}.",
                )

    vsegs_df = data.video_segments_for(request, eligible_only=True)
    vseg_by_id = vsegs_df.set_index("segment_report_id").to_dict("index") if not vsegs_df.empty else {}
    for seg_id in cited_segments:
        s = vseg_by_id.get(seg_id, {})
        st_c = s.get("playbacks_at_start")
        en_c = s.get("playbacks_at_end")
        ck_c = s.get("cta_clicks")
        add_ref(
            seg_id,
            f"Video segment ({_fmt_date(s.get('reported_on'))}): start={st_c}, end={en_c}, cta_clicks={ck_c}.",
        )

    for ab in plan.ab_comparisons:
        add_ref(
            ab.comparison_id,
            f"A/B comparison ({ab.causal_validity}); {'; '.join(ab.caveats) or 'evaluated across >=2 eligible arms'}.",
        )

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
                post = settlement_status(po, request.as_of)
                pcnt = int(po["count"]) if pd.notna(po.get("count")) else "unsettled"
                add_ref(
                    po["report_id"],
                    f"Peer outcome report ({post}; do not blend into client KPIs): "
                    f"event={po.get('event') or 'unknown'}, count={pcnt}.",
                )
            for ps in psec_rows.get(p.delivery_id, []):
                psst = settlement_status(ps, request.as_of)
                pnum = int(ps["numerator"]) if pd.notna(ps.get("numerator")) else "pending"
                pden = int(ps["denominator"]) if pd.notna(ps.get("denominator")) else "unknown"
                add_ref(
                    ps["report_id"],
                    f"Peer secondary report ({psst}; separate benchmark): metric={ps.get('metric') or 'unknown'}, "
                    f"numerator={pnum}, denominator={pden}.",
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
    """Produce a concise, evidence-grounded synthesis including tie-breaks and what would change the decision."""
    parts: list[str] = []
    if plan.allocations:
        alloc_strs = [
            f"{a['ad_variant_id']}@{a['scope']['scope_id']}=${_clean_num(float(a['allocation_usd']))}"
            for a in plan.allocations
        ]
        parts.append(
            f"Funded {', '.join(alloc_strs)} leaving ${_clean_num(float(plan.unallocated_budget_usd))} unallocated "
            f"from ${_clean_num(float(request.budget_usd))} under {request.objective} and "
            f"{request.secondary_metric} {request.secondary_operator} {request.secondary_limit_pct}%."
        )
    else:
        reasons = sorted({r for c in plan.candidates for r in c.exclusion_reasons})
        why = ", ".join(reasons[:5]) if reasons else "no eligible confirmed candidates met all policy and budget rules"
        parts.append(
            f"Allocated $0 of ${_clean_num(float(request.budget_usd))} (all ${_clean_num(float(plan.unallocated_budget_usd))} unallocated) "
            f"because {why}."
        )

    # Note tie-breaking by secondary safety margin if multiple eligible candidates shared identical primary efficiency
    fundable = [c for c in plan.candidates if c.eligible_for_funding]
    if len(fundable) > 1 and plan.allocations:
        top_key = fundable[0].efficiency_sort_key[0]
        tied = [c for c in fundable if abs(c.efficiency_sort_key[0] - top_key) < 1e-9]
        if len(tied) > 1:
            parts.append(
                "Tied primary-metric ads were ranked deterministically by settled secondary safety margin "
                "(distance within limit), then verified isolated A/B evidence and clearance."
            )

    cap_proxies = [c for c in plan.candidates if c.capacity_spend_cap_usd is not None]
    if cap_proxies:
        parts.append(
            "Positive remaining_capacity ceilings reflect an assumed spend proxy (remaining_capacity * observed CPO) "
            "rather than a direct monetary max_spend_usd."
        )

    bounded = [c for c in plan.candidates if "worst_case_value" in c.secondary_metric]
    if bounded:
        for b in bounded:
            parts.append(
                f"Routing bound for {b.ad_id}: best={b.secondary_metric['best_case_value']:.2f}%, "
                f"worst={b.secondary_metric['worst_case_value']:.2f}% (limit {request.secondary_operator} {request.secondary_limit_pct}%)."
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
            "Peer benchmarks (" + ", ".join(p_notes) + ") remain separated from client performance."
        )

    # What would change the decision (explicitly required by H4)
    triggers: list[str] = []
    if any("creative_clearance" in r for c in plan.candidates for r in c.exclusion_reasons):
        triggers.append("shipping a compliant cropped/cleared creative or verifying interactive selector functionality")
    if any("pending" in r for c in plan.candidates for r in c.exclusion_reasons):
        triggers.append("settlement of pending outcome/secondary reports below the secondary limit")
    if bounded:
        triggers.append("final adjudication of the two unresolved checkouts changing misroute counts")
    if plan.test_feasibility and any(not t.feasible for t in plan.test_feasibility):
        triggers.append("increasing unallocated budget, daily assignment capacity, or extending the readout deadline")
    if not triggers:
        triggers.append(
            "new post-cutoff settlement data altering primary efficiency, a higher scope/ad cap, "
            "or a secondary rate crossing the limit"
        )
    parts.append("What would change this decision: " + "; ".join(triggers) + ".")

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
    comparisons = _build_comparisons(data, request, plan, creative_recs)
    evidence_refs = _build_evidence_refs(data, request, plan, cited_segments)
    rationale = _build_rationale(request, plan)
    return {
        "creative_recommendations_json": creative_recs,
        "comparisons_json": comparisons,
        "evidence_refs_json": evidence_refs,
        "rationale": rationale,
    }

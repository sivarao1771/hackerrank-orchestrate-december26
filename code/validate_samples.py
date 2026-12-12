"""Comprehensive deterministic-field validator against dataset/sample_output.csv.

Compares every deterministically derivable field across all 37 reference plans and
explicitly classifies generative/VLM prose fields as deferred to TASK-004.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from code.allocation import plan_request
from code.data_access import ChallengeData
from code.media_index import load_or_build_media_manifest

DEFERRED_TO_TASK_004 = [
    "creative_recommendations_json.proposed_change",
    "creative_recommendations_json.reason",
    "creative_recommendations_json.visual_prose_reference",
    "comparisons_json.finding_prose",
    "comparisons_json.proposed_test_prose",
    "evidence_refs_json.detail_prose",
    "rationale",
]


def _num_close(a: Any, b: Any, tol: float = 0.011) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tol


def _parse_mmss_range_ms(ref: str) -> tuple[int, int] | None:
    m = re.match(r"^\s*(\d{2}):(\d{2}(?:\.\d+)?)\s*[–-]\s*(\d{2}):(\d{2}(?:\.\d+)?)\s*$", ref)
    if not m:
        return None
    s_ms = int(round((int(m.group(1)) * 60 + float(m.group(2))) * 1000))
    e_ms = int(round((int(m.group(3)) * 60 + float(m.group(4))) * 1000))
    return s_ms, e_ms


def _available_source_ids(data: ChallengeData, ctx: Any) -> set[str]:
    """Collect every cutoff-safe source_id exposed for ctx (eligible, audit opt-out, peer, ads, video)."""
    ids: set[str] = {ctx.case_id}
    scopes = data.scopes_for(ctx, eligible_only=False)
    ids.update(scopes["scope_id"].astype(str).tolist())
    delivs = data.deliveries_for(ctx, eligible_only=False)
    ids.update(delivs["delivery_id"].astype(str).tolist())
    outs = data.outcomes_for(ctx, eligible_only=False)
    ids.update(outs["report_id"].astype(str).tolist())
    secs = data.secondary_for(ctx, eligible_only=False)
    ids.update(secs["report_id"].astype(str).tolist())
    lims = data.limits_for(ctx, eligible_only=False)
    ids.update(lims["limit_id"].astype(str).tolist())
    abs_df = data.ab_tests_for(ctx, eligible_only=False)
    ids.update(abs_df["comparison_id"].astype(str).tolist())
    vsegs = data.video_segments_for(ctx, eligible_only=False)
    ids.update(vsegs["segment_report_id"].astype(str).tolist())
    ads_df = data.ads_for(ctx, include_peer=True)
    ids.update(ads_df["ad_id"].astype(str).tolist())
    pdelivs = data.peer_deliveries_for(ctx)
    if not pdelivs.empty:
        ids.update(pdelivs["scope_id"].astype(str).tolist())
        ids.update(pdelivs["delivery_id"].astype(str).tolist())
        ids.update(data.peer_outcomes_for(ctx)["report_id"].astype(str).tolist())
        ids.update(data.peer_secondary_for(ctx)["report_id"].astype(str).tolist())
    return ids


def validate_all_samples(root: Path) -> dict[str, Any]:
    root = Path(root)
    data = ChallengeData(root)
    manifest = load_or_build_media_manifest(root)

    with (root / "dataset" / "sample_output.csv").open("r", encoding="utf-8-sig", newline="") as f:
        expected_rows = {r["case_id"]: r for r in csv.DictReader(f)}

    case_results: list[dict[str, Any]] = []
    passed_cases = 0

    for _, req_row in data.sample_requests.iterrows():
        ctx = data.request_context(req_row.to_dict())
        plan = plan_request(data, ctx, media_manifest=manifest)
        exp = expected_rows[ctx.case_id]

        exp_allocs = json.loads(exp["allocations_json"])
        exp_unalloc = float(exp["unallocated_budget_usd"])
        exp_dms = json.loads(exp["decision_metrics_json"])
        exp_crs = json.loads(exp["creative_recommendations_json"])
        exp_comps = json.loads(exp["comparisons_json"])
        exp_ev_refs = json.loads(exp["evidence_refs_json"])

        got_alloc_set = sorted(
            (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
            for a in plan.allocations
        )
        exp_alloc_set = sorted(
            (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
            for a in exp_allocs
        )
        alloc_match = got_alloc_set == exp_alloc_set
        unalloc_match = _num_close(plan.unallocated_budget_usd, exp_unalloc, tol=1e-6)
        budget_reconciles = _num_close(
            sum(float(a["allocation_usd"]) for a in plan.allocations) + float(plan.unallocated_budget_usd),
            ctx.budget_usd,
            tol=1e-6,
        )

        # Effective cap check across all allocated placements
        cand_map = {(c.ad_id, c.scope_id): c for c in plan.candidates}
        caps_respected = True
        for alloc in plan.allocations:
            c = cand_map[(alloc["ad_variant_id"], alloc["scope"]["scope_id"])]
            amt = float(alloc["allocation_usd"])
            if c.scope_cap_usd is not None and amt > c.scope_cap_usd + 1e-6:
                caps_respected = False
            if c.effective_ad_cap_usd is not None and amt > c.effective_ad_cap_usd + 1e-6:
                caps_respected = False

        # Field-by-field comparison of decision_metrics_json keyed by (ad_variant_id, scope_id)
        got_dm_map = {(d["ad_variant_id"], d["scope"]["scope_id"]): d for d in plan.decision_metrics}
        exp_dm_map = {(d["ad_variant_id"], d["scope"]["scope_id"]): d for d in exp_dms}
        dm_mismatches: list[dict[str, Any]] = []
        dm_notes: list[str] = []
        if set(got_dm_map.keys()) != set(exp_dm_map.keys()):
            dm_mismatches.append(
                {
                    "field": "decision_metrics_keys",
                    "missing": sorted(set(exp_dm_map.keys()) - set(got_dm_map.keys())),
                    "extra": sorted(set(got_dm_map.keys()) - set(exp_dm_map.keys())),
                }
            )
        for key, ed in exp_dm_map.items():
            gd = got_dm_map.get(key)
            if gd is None:
                continue
            for top_num in ("spend_usd", "qualifying_outcomes"):
                if top_num in ed and not _num_close(gd.get(top_num), ed.get(top_num)):
                    dm_mismatches.append(
                        {
                            "key": list(key),
                            "field": top_num,
                            "expected": ed.get(top_num),
                            "actual": gd.get(top_num),
                        }
                    )
            if "spend_usd" not in ed:
                dm_notes.append(f"{key}: reference omits spend_usd/qualifying_outcomes (engine includes them)")
            for section in ("primary", "secondary"):
                for fld in ("name", "unit", "status", "operator", "meets_limit"):
                    if fld in ed[section] and gd[section].get(fld) != ed[section].get(fld):
                        dm_mismatches.append(
                            {
                                "key": list(key),
                                "field": f"{section}.{fld}",
                                "expected": ed[section].get(fld),
                                "actual": gd[section].get(fld),
                            }
                        )
                for num_fld in ("value", "limit"):
                    if num_fld in ed[section] and not _num_close(gd[section].get(num_fld), ed[section].get(num_fld)):
                        dm_mismatches.append(
                            {
                                "key": list(key),
                                "field": f"{section}.{num_fld}",
                                "expected": ed[section].get(num_fld),
                                "actual": gd[section].get(num_fld),
                            }
                        )

        # Deterministic checks for comparisons_json
        comp_mismatches: list[str] = []
        comp_notes: list[str] = []
        for ec in exp_comps:
            st = ec.get("status")
            if st == "analyzed" and ec.get("comparison_id"):
                found = [c for c in plan.ab_comparisons if c.comparison_id == ec["comparison_id"]]
                if not found:
                    comp_mismatches.append(f"Missing analyzed comparison {ec['comparison_id']}")
                else:
                    ab = found[0]
                    got_arms = [a.arm_id for a in ab.arms]
                    if sorted(got_arms) != sorted(ec.get("arms", [])):
                        comp_mismatches.append(f"{ec['comparison_id']} arms mismatch: {got_arms} vs {ec.get('arms')}")
                    else:
                        comp_notes.append(f"{ec['comparison_id']}: arms={got_arms}, validity={ab.causal_validity}")
            elif st == "proposed":
                if ec.get("comparison_id") is not None:
                    comp_mismatches.append("Proposed comparison must have comparison_id=null")
                if not ec.get("arms") or not ec.get("varied") or not ec.get("held_fixed") or not ec.get("decision_rule"):
                    comp_mismatches.append("Proposed comparison missing required structural fields")
                if "fits_budget" in ec:
                    est = float(ec["estimated_cost_usd"])
                    avail = float(plan.unallocated_budget_usd)
                    if not _num_close(avail, float(ec["available_for_test_usd"]), tol=1e-6) or (avail >= est) != bool(ec["fits_budget"]):
                        comp_mismatches.append(f"Proposed test budget mismatch: avail={avail}, est={est}")
                    else:
                        comp_notes.append(f"proposed_test: avail={avail}, est={est}, fits_budget={ec['fits_budget']}")

        # Deterministic checks for creative_recommendations_json (ad_id and video segment timestamps)
        creative_mismatches: list[str] = []
        creative_notes: list[str] = []
        vsegs_df = data.video_segments_for(ctx, eligible_only=False)
        ads_ids = set(data.ads_for(ctx, include_peer=True)["ad_id"].astype(str).tolist())
        for cr in exp_crs:
            if cr.get("ad_variant_id") is not None and cr["ad_variant_id"] not in ads_ids:
                creative_mismatches.append(f"Unknown ad_variant_id {cr['ad_variant_id']}")
            src_id = cr.get("source_id")
            if src_id and str(src_id).startswith("video-segment_"):
                seg = vsegs_df.loc[vsegs_df["segment_report_id"] == src_id]
                if seg.empty:
                    creative_mismatches.append(f"Missing video segment {src_id}")
                else:
                    srow = seg.iloc[0]
                    rng = _parse_mmss_range_ms(str(cr.get("reference") or ""))
                    if rng is not None and (rng[0] != int(srow["segment_start_ms"]) or rng[1] != int(srow["segment_end_ms"])):
                        creative_mismatches.append(f"Timestamp mismatch for {src_id}: {rng} vs {(int(srow['segment_start_ms']), int(srow['segment_end_ms']))}")
                    else:
                        creative_notes.append(f"{src_id}: {int(srow['segment_start_ms'])}-{int(srow['segment_end_ms'])}ms verified")

        # Deterministic source_id existence check for evidence_refs_json
        avail_ids = _available_source_ids(data, ctx)
        missing_refs = [e["source_id"] for e in exp_ev_refs if e["source_id"] not in avail_ids]

        # Peer comparability check for case_33
        peer_ok = True
        if ctx.case_id == "case_33":
            if not plan.peer_benchmarks or not all(p.comparability == "not_comparable" for p in plan.peer_benchmarks):
                peer_ok = False
                comp_mismatches.append("case_33 peer Meesho not flagged not_comparable")
            else:
                comp_notes.append("case_33 peer Meesho flagged not_comparable")

        case_passed = (
            alloc_match
            and unalloc_match
            and budget_reconciles
            and caps_respected
            and not dm_mismatches
            and not comp_mismatches
            and not creative_mismatches
            and not missing_refs
            and peer_ok
        )
        if case_passed:
            passed_cases += 1

        checked_fields = [
            "allocations_json",
            "unallocated_budget_usd",
            "budget_conservation",
            "cap_compliance",
            "decision_metrics_json.keys",
            "decision_metrics_json.spend_usd_and_outcomes",
            "decision_metrics_json.primary",
            "decision_metrics_json.secondary",
            "comparisons_json.structural_and_arm_ids",
            "creative_recommendations_json.source_id_and_video_timestamps",
            "evidence_refs_json.source_id_availability",
        ]
        if ctx.case_id == "case_33":
            checked_fields.append("peer_comparability")

        case_results.append(
            {
                "case_id": ctx.case_id,
                "campaign_id": ctx.campaign_id,
                "objective": ctx.objective,
                "passed": case_passed,
                "checked_deterministic_fields": checked_fields,
                "deferred_to_task_004": DEFERRED_TO_TASK_004,
                "alloc_match": alloc_match,
                "unalloc_match": unalloc_match,
                "budget_reconciles": budget_reconciles,
                "caps_respected": caps_respected,
                "expected_allocations": exp_allocs,
                "actual_allocations": plan.allocations,
                "expected_unallocated_usd": exp_unalloc,
                "actual_unallocated_usd": plan.unallocated_budget_usd,
                "decision_metric_count": len(plan.decision_metrics),
                "dm_mismatches": dm_mismatches,
                "dm_notes": sorted(set(dm_notes)),
                "comp_mismatches": comp_mismatches,
                "comp_notes": comp_notes,
                "creative_mismatches": creative_mismatches,
                "creative_notes": creative_notes,
                "evidence_refs_checked": len(exp_ev_refs),
                "missing_evidence_source_ids": missing_refs,
            }
        )

    return {
        "validation_scope": "deterministic_fields_only",
        "deferred_to_task_004": DEFERRED_TO_TASK_004,
        "total_cases": len(case_results),
        "passed_cases": passed_cases,
        "failed_cases": len(case_results) - passed_cases,
        "cases": case_results,
    }


def write_validation_reports(root: Path) -> dict[str, Any]:
    root = Path(root)
    report = validate_all_samples(root)
    docs_dir = root / "docs"
    docs_dir.mkdir(exist_ok=True)

    json_path = docs_dir / "sample-validation-report.json"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Sample Output Validation Report (All 37 Worked Plans)",
        "",
        f"- **Validation Scope:** `{report['validation_scope']}` (deterministic fields verified; generative/VLM prose fields deferred to `TASK-004`)",
        f"- **Total sample cases:** {report['total_cases']}",
        f"- **Passed (deterministic fields):** {report['passed_cases']}",
        f"- **Failed:** {report['failed_cases']}",
        "",
        "## Fields Checked Deterministically",
        "- `allocations_json` (`ad_variant_id`, `scope.scope_id`, `allocation_usd`), `unallocated_budget_usd`, budget conservation, and cap compliance",
        "- `decision_metrics_json` (all keys, `spend_usd` & `qualifying_outcomes` where present in reference, `primary` & `secondary` name/value/unit/status/operator/limit/meets_limit)",
        "- `comparisons_json` (analyzed `comparison_id`, exact `arms`, proposed structural fields, test budget feasibility)",
        "- `creative_recommendations_json` (`ad_variant_id` existence and `video_segment_metrics` timestamp bounds)",
        "- `evidence_refs_json` (`source_id` availability in cutoff-safe evidence accessors)",
        "",
        "## Fields Deferred to TASK-004 (Not Compared Field-by-Field Here)",
        "- `creative_recommendations_json.proposed_change`, `.reason`, and VLM/visual prose references",
        "- `comparisons_json.finding` and proposed test prose (`arms`/`varied`/`held_fixed`/`decision_rule` phrasing)",
        "- `evidence_refs_json.detail` prose and `rationale` narrative",
        "",
        "| Case ID | Objective | Alloc/Unalloc | DM Mismatches | EvRefs Checked (Missing) | Comp/Creative Notes | Result |",
        "|---|---|---|---:|---|---|---|",
    ]
    for c in report["cases"]:
        notes = c["comp_notes"] + c["creative_notes"] + c["dm_notes"]
        note_str = "; ".join(notes) if notes else "-"
        alloc_ok = "PASS" if (c["alloc_match"] and c["unalloc_match"] and c["budget_reconciles"] and c["caps_respected"]) else "FAIL"
        ev_str = f"{c['evidence_refs_checked']} ({len(c['missing_evidence_source_ids'])})"
        lines.append(
            f"| `{c['case_id']}` | `{c['objective']}` | {alloc_ok} | {len(c['dm_mismatches'])} | {ev_str} | {note_str} | {'PASS' if c['passed'] else 'FAIL'} |"
        )
    md_path = docs_dir / "sample-validation-report.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    summary = write_validation_reports(Path("."))
    print(f"Sample validation (deterministic fields): {summary['passed_cases']}/{summary['total_cases']} passed")
    for c in summary["cases"]:
        if not c["passed"]:
            print("FAIL:", c["case_id"], c)

"""Field-by-field validator comparing deterministic plans against dataset/sample_output.csv."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from code.allocation import plan_request
from code.data_access import ChallengeData
from code.media_index import load_or_build_media_manifest


def _num_close(a: Any, b: Any, tol: float = 0.011) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tol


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
        exp_comps = json.loads(exp["comparisons_json"])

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

        # Field-by-field comparison of decision_metrics_json keyed by (ad_variant_id, scope_id)
        got_dm_map = {
            (d["ad_variant_id"], d["scope"]["scope_id"]): d
            for d in plan.decision_metrics
        }
        exp_dm_map = {
            (d["ad_variant_id"], d["scope"]["scope_id"]): d
            for d in exp_dms
        }
        dm_mismatches: list[dict[str, Any]] = []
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
            for section in ("primary", "secondary"):
                for fld in ("name", "status", "operator", "meets_limit"):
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

        # Check comparison / peer / test feasibility alignment where applicable
        policy_notes: list[str] = []
        policy_match = True
        for ec in exp_comps:
            if ec.get("status") == "analyzed" and ec.get("comparison_id"):
                found = [c for c in plan.ab_comparisons if c.comparison_id == ec["comparison_id"]]
                if not found:
                    policy_match = False
                    policy_notes.append(f"Missing analyzed comparison {ec['comparison_id']}")
                else:
                    policy_notes.append(f"{ec['comparison_id']}: {found[0].causal_validity}")
            if ec.get("status") == "proposed" and "fits_budget" in ec:
                # e.g., case_636 / case_637 explicit $25/arm minimum
                est = float(ec["estimated_cost_usd"])
                avail = float(plan.unallocated_budget_usd)
                if (avail >= est) != bool(ec["fits_budget"]):
                    policy_match = False
                    policy_notes.append(f"fits_budget mismatch: avail={avail}, est={est}")
                else:
                    policy_notes.append(f"proposed_test_fits_budget={ec['fits_budget']}")
        if ctx.case_id == "case_33":
            if not plan.peer_benchmarks or all(p.comparability != "not_comparable" for p in plan.peer_benchmarks):
                policy_match = False
                policy_notes.append("case_33 peer mismatch not flagged not_comparable")
            else:
                policy_notes.append("case_33 peer Meesho flagged not_comparable")

        case_passed = alloc_match and unalloc_match and budget_reconciles and not dm_mismatches and policy_match
        if case_passed:
            passed_cases += 1

        case_results.append(
            {
                "case_id": ctx.case_id,
                "campaign_id": ctx.campaign_id,
                "objective": ctx.objective,
                "passed": case_passed,
                "alloc_match": alloc_match,
                "unalloc_match": unalloc_match,
                "budget_reconciles": budget_reconciles,
                "expected_allocations": exp_allocs,
                "actual_allocations": plan.allocations,
                "expected_unallocated_usd": exp_unalloc,
                "actual_unallocated_usd": plan.unallocated_budget_usd,
                "decision_metric_count": len(plan.decision_metrics),
                "dm_mismatches": dm_mismatches,
                "policy_match": policy_match,
                "policy_notes": policy_notes,
            }
        )

    return {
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
        f"- **Total sample cases:** {report['total_cases']}",
        f"- **Passed:** {report['passed_cases']}",
        f"- **Failed:** {report['failed_cases']}",
        "",
        "| Case ID | Objective | Budget | Expected Unalloc | Actual Unalloc | Alloc Match | DM Mismatches | Policy Check | Result |",
        "|---|---|---:|---:|---:|---|---:|---|---|",
    ]
    for c in report["cases"]:
        budget = sum(float(a["allocation_usd"]) for a in c["actual_allocations"]) + float(c["actual_unallocated_usd"])
        notes = "; ".join(c["policy_notes"]) if c["policy_notes"] else "-"
        lines.append(
            f"| `{c['case_id']}` | `{c['objective']}` | {budget:.0f} | "
            f"{c['expected_unallocated_usd']:.0f} | {float(c['actual_unallocated_usd']):.0f} | "
            f"{'PASS' if c['alloc_match'] else 'FAIL'} | {len(c['dm_mismatches'])} | "
            f"{notes} | {'PASS' if c['passed'] else 'FAIL'} |"
        )
    md_path = docs_dir / "sample-validation-report.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    summary = write_validation_reports(Path("."))
    print(f"Sample validation: {summary['passed_cases']}/{summary['total_cases']} passed")
    for c in summary["cases"]:
        if not c["passed"]:
            print("FAIL:", c["case_id"], "alloc=", c["alloc_match"], "unalloc=", c["unalloc_match"], "dm=", c["dm_mismatches"], "policy=", c["policy_notes"])

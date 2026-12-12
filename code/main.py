"""End-to-end orchestrator producing output.csv and scored execution traces."""
from __future__ import annotations

if __package__ in (None, ""):
    import sys
    import types
    from pathlib import Path as _BootPath

    _code_root = _BootPath(__file__).resolve().parent
    if "code" not in sys.modules or not hasattr(sys.modules["code"], "__path__"):
        _pkg = types.ModuleType("code")
        _pkg.__path__ = [str(_code_root)]
        sys.modules["code"] = _pkg

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from code.allocation import plan_request
from code.data_access import ChallengeData
from code.media_index import load_media_observations, load_or_build_media_manifest
from code.reasoning import build_reasoning_outputs

OUTPUT_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def _compact_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _clean_unallocated(val: Any) -> int | float:
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"Non-finite unallocated_budget_usd: {val!r}")
    rounded = round(fval, 2)
    if abs(rounded - round(rounded)) < 1e-9:
        return int(round(rounded))
    return rounded


def run_pipeline(
    input_root: Path,
    output_csv_path: Path | None = None,
    trace_jsonl_path: Path | None = None,
    code_dir: Path | None = None,
    use_sample_requests: bool = False,
) -> dict[str, Any]:
    """Execute the full deterministic + media-observation-verified pipeline."""
    input_root = Path(input_root).resolve()
    resolved_code_dir = (code_dir or Path(__file__).resolve().parent).resolve()
    out_csv = (output_csv_path or (input_root / "output.csv")).resolve()
    trace_path = (trace_jsonl_path or (resolved_code_dir / "evaluation" / "scored_traces.jsonl")).resolve()
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    out_csv.parent.mkdir(parents=True, exist_ok=True)

    data = ChallengeData(input_root)
    manifest = load_or_build_media_manifest(
        input_root, cache_path=resolved_code_dir / "media_manifest.json"
    )
    observations = load_media_observations(
        input_root, obs_path=resolved_code_dir / "media_observations.json"
    )

    requests_df = data.sample_requests if use_sample_requests else data.requests
    rows: list[dict[str, Any]] = []
    trace_records: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    started_at = datetime.now(timezone.utc).isoformat()

    for _, req_series in requests_df.iterrows():
        raw_req = req_series.to_dict()
        case_id = str(raw_req.get("case_id", ""))
        try:
            ctx = data.request_context(raw_req)
            plan = plan_request(
                data,
                ctx,
                media_manifest=manifest,
                media_observations=observations,
            )
            reasoning = build_reasoning_outputs(
                data,
                ctx,
                plan,
                media_observations=observations,
            )

            row_dict = {
                "case_id": ctx.case_id,
                "allocations_json": _compact_json(plan.allocations),
                "unallocated_budget_usd": _clean_unallocated(plan.unallocated_budget_usd),
                "decision_metrics_json": _compact_json(plan.decision_metrics),
                "creative_recommendations_json": _compact_json(reasoning["creative_recommendations_json"]),
                "comparisons_json": _compact_json(reasoning["comparisons_json"]),
                "evidence_refs_json": _compact_json(reasoning["evidence_refs_json"]),
                "rationale": str(reasoning["rationale"]).replace("\r", " ").replace("\n", " ").strip(),
            }
            rows.append(row_dict)

            trace_records.append(
                {
                    "case_id": ctx.case_id,
                    "campaign_id": ctx.campaign_id,
                    "as_of": ctx.as_of.strftime("%Y-%m-%d"),
                    "objective": ctx.objective,
                    "budget_usd": ctx.budget_usd,
                    "secondary_rule": f"{ctx.secondary_metric} {ctx.secondary_operator} {ctx.secondary_limit_pct}%",
                    "status": "ok",
                    "steps": [
                        {
                            "step": "evidence_retrieval",
                            "eligible_candidates": len(plan.candidates),
                            "ineligible_audit_deliveries": len(plan.ineligible_audit_deliveries),
                            "ab_comparisons": len(plan.ab_comparisons),
                            "peer_benchmarks": len(plan.peer_benchmarks),
                            "test_slots_parsed": len(plan.test_feasibility),
                        },
                        {
                            "step": "creative_clearance",
                            "gates": [
                                {
                                    "ad_id": c.ad_id,
                                    "scope_id": c.scope_id,
                                    "gate": cl.gate_name,
                                    "status": cl.status,
                                    "missing_capability": cl.missing_capability,
                                }
                                for c in plan.candidates
                                for cl in c.creative_clearances
                            ],
                        },
                        {
                            "step": "allocation_and_constraints",
                            "allocations": plan.allocations,
                            "unallocated_budget_usd": row_dict["unallocated_budget_usd"],
                            "exclusions": {
                                f"{c.ad_id}@{c.scope_id}": list(c.exclusion_reasons)
                                for c in plan.candidates
                                if c.exclusion_reasons
                            },
                        },
                        {
                            "step": "comparison_and_peer_audit",
                            "ab_validity": [
                                {
                                    "comparison_id": ab.comparison_id,
                                    "causal_validity": ab.causal_validity,
                                    "assignment_verified": ab.assignment_verified,
                                }
                                for ab in plan.ab_comparisons
                            ],
                            "peer_comparability": [
                                {
                                    "delivery_id": p.delivery_id,
                                    "brand": p.brand,
                                    "comparability": p.comparability,
                                    "dimension_checks": p.dimension_checks,
                                }
                                for p in plan.peer_benchmarks
                            ],
                        },
                        {
                            "step": "reasoning_and_citations",
                            "creative_recommendation_count": len(reasoning["creative_recommendations_json"]),
                            "comparison_item_count": len(reasoning["comparisons_json"]),
                            "evidence_ref_count": len(reasoning["evidence_refs_json"]),
                        },
                    ],
                    "runtime_model_usage": {
                        "external_api_calls": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cost_usd": 0.0,
                        "note": "Deterministic runtime; creative visual features loaded from SHA-256 verified media_observations.json.",
                    },
                }
            )
        except Exception as exc:  # pragma: no cover - defensive isolation for batch runs
            errors.append({"case_id": case_id, "error": repr(exc)})
            trace_records.append(
                {
                    "case_id": case_id,
                    "status": "error",
                    "error": repr(exc),
                }
            )

    if errors:
        raise RuntimeError(f"Pipeline failed on {len(errors)} case(s): {errors[:5]}")

    with out_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    with trace_path.open("w", encoding="utf-8", newline="\n") as f:
        for rec in trace_records:
            f.write(_compact_json(rec) + "\n")

    finished_at = datetime.now(timezone.utc).isoformat()
    return {
        "started_at": started_at,
        "finished_at": finished_at,
        "total_requests": len(rows),
        "output_csv": str(out_csv),
        "trace_jsonl": str(trace_path),
        "errors": errors,
    }


def _default_input_root() -> Path:
    cwd = Path(".").resolve()
    if (cwd / "dataset" / "marketing_requests.csv").is_file():
        return cwd
    here_parent = Path(__file__).resolve().parent.parent
    if (here_parent / "dataset" / "marketing_requests.csv").is_file():
        return here_parent
    return cwd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate scored output.csv and runtime traces.")
    parser.add_argument(
        "--root",
        type=Path,
        default=_default_input_root(),
        help="Directory containing dataset/ (default: repository root).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Destination path for output.csv (default: <root>/output.csv).",
    )
    parser.add_argument(
        "--trace-out",
        type=Path,
        default=None,
        help="Destination path for scored JSONL traces (default: evaluation/scored_traces.jsonl inside code dir).",
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Run against dataset/sample_marketing_requests.csv instead of marketing_requests.csv.",
    )
    args = parser.parse_args(argv)
    summary = run_pipeline(
        input_root=args.root,
        output_csv_path=args.output,
        trace_jsonl_path=args.trace_out,
        use_sample_requests=args.sample,
    )
    print(
        f"Generated {summary['total_requests']} rows -> {summary['output_csv']} "
        f"(traces: {summary['trace_jsonl']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

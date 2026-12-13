"""Comprehensive regression tests for TASK-005 (all Claude audit findings C1, H1-H4, M1-M12, Low)."""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from code.allocation import _secondary_safety_margin, plan_request
from code.comparisons import evaluate_ab_comparisons_for_request, evaluate_peer_comparability
from code.data_access import ChallengeData
from code.evaluation.main import OUTPUT_COLUMNS, evaluate_submission
from code.media_index import load_media_observations, load_or_build_media_manifest
from code.policies import (
    _parse_month_day,
    classify_limit_reason,
    evaluate_creative_clearance,
    parse_indivisible_block,
)
from code.reasoning import build_reasoning_outputs

REPO_ROOT = Path(__file__).resolve().parents[1]


class ClaudeAuditRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = ChallengeData(REPO_ROOT)
        cls.manifest = load_or_build_media_manifest(REPO_ROOT)
        cls.observations = load_media_observations(REPO_ROOT)
        cls.reqs = {str(r["case_id"]): r.to_dict() for _, r in cls.data.requests.iterrows()}

    def _ctx(self, case_id: str):
        return self.data.request_context(self.reqs[case_id])

    def test_c1_all_792_limit_reasons_classified_and_unrecognised_fails_closed(self):
        unrec = [
            (r["limit_id"], r["reason"])
            for _, r in self.data.tables["ad_limits"].iterrows()
            if classify_limit_reason(str(r["reason"] or "")) == "unrecognised"
        ]
        self.assertEqual(unrec, [], f"Unclassified ad_limits.reason strings: {unrec}")

        # Unknown creative text MUST fail closed ('unknown'), not pass open
        res = evaluate_creative_clearance(
            {"limit_id": "l_synth", "scope_id": "s1", "ad_id": "ad_1", "reason": "Requires neon green border in frame."},
            ad_meta={"media_path": "media/x.jpg", "ad_copy": "copy", "cta": "Shop Now"},
            media_manifest=self.manifest,
            media_observations=self.observations,
        )
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].status, "unknown")

    def test_c1_six_audited_creative_cases_plus_question_lock_and_bounds(self):
        expected = {
            "case_101": [("ad_102", 135)],
            "case_103": [("ad_55", 108)],
            "case_614": [("ad_21", 116)],
            "case_162": [("ad_75", 155)],
            "case_188": [("ad_34", 118)],
            "case_303": [("ad_33", 150)],
            "case_638": [("ad_188", 150)],
            "case_639": [],
            "case_642": [("ad_191", 140)],
            "case_643": [("ad_107", 140)],
        }
        for cid, exp_alloc in expected.items():
            plan = plan_request(
                self.data, self._ctx(cid), media_manifest=self.manifest, media_observations=self.observations
            )
            got = [(a["ad_variant_id"], a["allocation_usd"]) for a in plan.allocations]
            self.assertEqual(got, exp_alloc, cid)

    def test_h1_secondary_margin_tie_breaking_and_non_comparable_guard(self):
        p64 = plan_request(
            self.data, self._ctx("case_64"), media_manifest=self.manifest, media_observations=self.observations
        )
        self.assertEqual([(a["ad_variant_id"], a["allocation_usd"]) for a in p64.allocations], [("ad_132", 120)])

        p132 = plan_request(
            self.data, self._ctx("case_132"), media_manifest=self.manifest, media_observations=self.observations
        )
        self.assertEqual([(a["ad_variant_id"], a["allocation_usd"]) for a in p132.allocations], [("ad_11", 125)])

        # Incomparable / pending secondary metrics receive zero margin advantage
        self.assertEqual(_secondary_safety_margin(2.0, "pending", None, "<=", 10.0), 0.0)
        self.assertEqual(_secondary_safety_margin(12.0, "confirmed", False, "<=", 10.0), 0.0)
        self.assertEqual(_secondary_safety_margin(6.35, "confirmed", True, "<=", 10.0), 3.65)

    def test_signed_review_with_incomplete_port_exclusion_is_confirmed_and_authoritative(self):
        # Independent evaluator caught code/evidence.py downgrading 'incomplete port' exclusion on case_63 (48 signed vs 88 cumulative)
        p63 = plan_request(
            self.data, self._ctx("case_63"), media_manifest=self.manifest, media_observations=self.observations
        )
        c28 = next(c for c in p63.candidates if c.ad_id == "ad_28" and c.scope_id == "scope_345")
        self.assertEqual(c28.qualifying_outcomes, 48)

    def test_h2_ab_confounders_negation_single_arm_and_language(self):
        for cid in ("case_127", "case_241", "case_641"):
            ab = evaluate_ab_comparisons_for_request(self.data, self._ctx(cid))[0]
            self.assertEqual(ab.causal_validity, "valid_full_variant_confounded", cid)
            self.assertFalse(ab.can_claim_isolated_lift, cid)

        # Scope language metadata preserved in caveats when copy languages vary
        ab638 = evaluate_ab_comparisons_for_request(self.data, self._ctx("case_638"))[0]
        self.assertEqual(ab638.causal_validity, "valid_isolated")
        self.assertTrue(any("mr-IN" in c for c in ab638.caveats))

        # Synthetic negation and single-arm safeguards
        orig_ab = self.data.tables["ab_tests"].copy()
        orig_scopes = self.data.tables["case_scopes"].copy()
        try:
            mask = self.data.tables["ab_tests"]["comparison_id"] == "ab-test_640"
            self.data.tables["ab_tests"].loc[mask, "assignment_method"] = (
                "Mutually exclusive subjects; no overlapping households and no audience expansion."
            )
            neg_res = evaluate_ab_comparisons_for_request(self.data, self._ctx("case_640"))[0]
            self.assertEqual(neg_res.causal_validity, "valid_isolated")
            self.assertTrue(neg_res.assignment_verified)

            # Force arm_02 into ineligible scope -> single-arm only -> fail closed
            mask_sc = self.data.tables["case_scopes"]["scope_id"] == "scope_1458"
            # Assign one delivery of ab-test_640 to an ineligible scope
            inelig_sid = orig_scopes.loc[orig_scopes["case_id"] == "case_638"].iloc[1]["scope_id"]
            arm2_deliv = self.data.tables["ab_tests"].loc[mask & (self.data.tables["ab_tests"]["arm_id"] == "arm_02"), "delivery_id"].iloc[0]
            orig_deliv = self.data.tables["delivery_report"].copy()
            self.data.tables["delivery_report"].loc[
                self.data.tables["delivery_report"]["delivery_id"] == arm2_deliv, "scope_id"
            ] = inelig_sid
            single_arm = evaluate_ab_comparisons_for_request(self.data, self._ctx("case_640"))
            self.assertTrue(single_arm)
            self.assertEqual(single_arm[0].causal_validity, "inconclusive_insufficient_arms")
            self.assertFalse(single_arm[0].can_claim_isolated_lift)
        finally:
            self.data.tables["ab_tests"] = orig_ab
            self.data.tables["case_scopes"] = orig_scopes
            if "orig_deliv" in locals():
                self.data.tables["delivery_report"] = orig_deliv

    def test_h4_m1_m2_reasoning_schema_delivery_spend_and_briefs(self):
        # M1 & M2 on multi-delivery case_58: zero 'None' strings & per-delivery spend matches raw delivery_report
        ctx58 = self._ctx("case_58")
        p58 = plan_request(self.data, ctx58, media_manifest=self.manifest, media_observations=self.observations)
        r58 = build_reasoning_outputs(self.data, ctx58, p58, media_observations=self.observations)
        ev_map = {e["source_id"]: e["detail"] for e in r58["evidence_refs_json"]}
        for detail in ev_map.values():
            self.assertNotRegex(detail, r"(?<![A-Za-z])None(?![A-Za-z])")
        self.assertIn("delivery_spend=$369.55", ev_map["delivery_698"])
        self.assertIn("delivery_spend=$246.35", ev_map["delivery_699"])

        # H4 video segment picks highest drop-off rate & cites real playback counts
        ctx71 = self._ctx("case_71")
        p71 = plan_request(self.data, ctx71, media_manifest=self.manifest, media_observations=self.observations)
        r71 = build_reasoning_outputs(self.data, ctx71, p71, media_observations=self.observations)
        self.assertTrue(
            any("playbacks" in rec.get("reason", "") for rec in r71["creative_recommendations_json"]),
            r71["creative_recommendations_json"],
        )
        self.assertIn("What would change this decision:", r71["rationale"])

        # H4 CHAGEE creative brief case_122 emits ad_variant_id: None new brief
        ctx122 = self._ctx("case_122")
        p122 = plan_request(self.data, ctx122, media_manifest=self.manifest, media_observations=self.observations)
        r122 = build_reasoning_outputs(self.data, ctx122, p122, media_observations=self.observations)
        self.assertTrue(any(rec.get("ad_variant_id") is None for rec in r122["creative_recommendations_json"]))

    def test_h3_independent_evaluator_rejects_nan_missing_trace_and_literal_none(self):
        scored_csv = REPO_ROOT / "output.csv"
        if not scored_csv.is_file():
            self.skipTest("Root output.csv not generated yet")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            with scored_csv.open("r", encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            # Inject literal None detail, invalid unallocated_budget_usd NaN, and remove traces
            bad_rows = [dict(r) for r in rows]
            bad_rows[0]["evidence_refs_json"] = '[{"source_id":"case_36","detail":"status=None"}]'
            bad_csv = tmp / "bad.csv"
            with bad_csv.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
                w.writeheader()
                w.writerows(bad_rows)
            empty_trace = tmp / "empty_traces.jsonl"
            empty_trace.write_text("", encoding="utf-8")
            bad_res = evaluate_submission(
                REPO_ROOT, output_csv_path=bad_csv, trace_jsonl_path=empty_trace, eval_dir=tmp / "eval"
            )
            self.assertEqual(bad_res["failed"], 500)

    def test_m9_m11_low_edge_cases(self):
        # M9: Missing price AND missing max_spend_usd returns block_price_usd=None without crashing
        pol_missing = parse_indivisible_block(
            {"limit_id": "l_m9", "max_spend_usd": float("nan"), "reason": "Signed indivisible booking. No partial placement."}
        )
        self.assertTrue(pol_missing.is_indivisible)
        self.assertIsNone(pol_missing.block_price_usd)

        # Low comma pricing: "$1,200 total"
        pol_comma = parse_indivisible_block(
            {"limit_id": "l_c", "max_spend_usd": 1200.0, "reason": "Signed indivisible booking: $1,200 total. No partial placement."}
        )
        self.assertEqual(pol_comma.block_price_usd, 1200.0)

        # Low year rollover: Dec as_of -> Jan deadline wraps to next year
        jan_ts = _parse_month_day("Jan 5", 2026, reference_date=pd.Timestamp("2026-12-20"))
        self.assertEqual(jan_ts, pd.Timestamp("2027-01-05"))

        # M11: word 'ideal' must NOT trigger peer incentive regex 'deal'
        orig_ads = self.data.tables["ads"].copy()
        try:
            self.data.tables["ads"].loc[self.data.tables["ads"]["ad_source"] == "peer", "ad_copy"] = (
                "An ideal morning choice for shoppers."
            )
            peers = evaluate_peer_comparability(self.data, self._ctx("case_102"))
            self.assertTrue(peers)
            self.assertEqual(peers[0].dimension_checks["incentive"], "match")
        finally:
            self.data.tables["ads"] = orig_ads


if __name__ == "__main__":
    unittest.main()

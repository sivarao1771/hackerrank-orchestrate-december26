"""Regression tests for deterministic allocation, ad_limits.reason policies, comparisons, media cache, and 37 samples."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import pandas as pd

from code.allocation import plan_request
from code.comparisons import evaluate_ab_comparisons_for_request, evaluate_peer_comparability
from code.data_access import ChallengeData
from code.media_index import build_media_manifest, load_or_build_media_manifest
from code.policies import (
    compute_net_value,
    evaluate_creative_clearance,
    parse_finance_terms,
    parse_indivisible_block,
    parse_test_feasibility,
)
from code.validate_samples import validate_all_samples

REPO_ROOT = Path(__file__).resolve().parents[1]


class AllocationPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = ChallengeData(REPO_ROOT)
        cls.manifest = load_or_build_media_manifest(REPO_ROOT)
        cls.all_requests = pd.concat(
            [cls.data.requests, cls.data.sample_requests], ignore_index=True
        )

    def _ctx(self, case_id: str):
        row = self.all_requests.loc[self.all_requests["case_id"] == case_id].iloc[0].to_dict()
        return self.data.request_context(row)

    def test_all_37_sample_plans_validate_field_by_field(self):
        report = validate_all_samples(REPO_ROOT)
        self.assertEqual(report["total_cases"], 37)
        self.assertEqual(report["passed_cases"], 37, f"Failed cases: {[c for c in report['cases'] if not c['passed']]}")

        by_id = {c["case_id"]: c for c in report["cases"]}
        # case_12: net_value efficiency-ordered multi-scope booking (Midwest scope_101 $75 first, Northeast scope_46 $50)
        self.assertEqual(
            by_id["case_12"]["actual_allocations"],
            [
                {"ad_variant_id": "ad_53", "scope": {"scope_id": "scope_101"}, "allocation_usd": 75},
                {"ad_variant_id": "ad_53", "scope": {"scope_id": "scope_46"}, "allocation_usd": 50},
            ],
        )
        # case_25: exact >= 94.0% boundary pass for ad_113 in scope_94
        self.assertEqual(
            by_id["case_25"]["actual_allocations"],
            [{"ad_variant_id": "ad_113", "scope": {"scope_id": "scope_94"}, "allocation_usd": 65}],
        )

    def test_indivisible_block_booking_and_no_partial_allocation(self):
        ctx_63 = self._ctx("case_63")
        plan_63 = plan_request(self.data, ctx_63, media_manifest=self.manifest)
        self.assertEqual(
            plan_63.allocations,
            [{"ad_variant_id": "ad_28", "scope": {"scope_id": "scope_345"}, "allocation_usd": 131}],
        )
        self.assertEqual(plan_63.unallocated_budget_usd, 14)

        # Synthetic budget below indivisible $131 must not partially allocate $100
        low_row = self.all_requests.loc[self.all_requests["case_id"] == "case_63"].iloc[0].to_dict()
        low_row["budget_usd"] = 60.0
        low_ctx = self.data.request_context(low_row)
        low_plan = plan_request(self.data, low_ctx, media_manifest=self.manifest)
        for alloc in low_plan.allocations:
            self.assertNotEqual(alloc["ad_variant_id"], "ad_28")

        pol = parse_indivisible_block(
            {"limit_id": "lim_x", "max_spend_usd": 131.0, "reason": "Signed indivisible booking: $131 total. No partial placement."}
        )
        self.assertTrue(pol.is_indivisible)
        self.assertEqual(pol.block_price_usd, 131.0)

    def test_net_value_finance_terms_and_single_incentive_deduction(self):
        # Unapproved Next-cycle revision must be ignored; signed contribution minus single incentive applies
        ctx_59 = self._ctx("case_59")
        lims_59 = self.data.limits_for(ctx_59, active_only=True)
        terms = parse_finance_terms(ctx_59, lims_59)
        self.assertEqual(terms["ad_101"].contribution_usd, 9.20)
        self.assertTrue(terms["ad_101"].incentive_applies)

        # Check no double-deduction: 10 * (9.20 - 0.55) - 50 = 36.5
        self.assertAlmostEqual(compute_net_value(10, 50.0, 9.20, 0.55, True), 36.5)
        # When terms already reflect offer credits (case_36), incentive is not deducted again
        self.assertAlmostEqual(compute_net_value(10, 50.0, 22.0, 2.0, False), 170.0)

        ctx_36 = self._ctx("case_36")
        terms_36 = parse_finance_terms(ctx_36, self.data.limits_for(ctx_36, active_only=True))
        self.assertEqual(terms_36["ad_09"].contribution_usd, 22.0)
        self.assertFalse(terms_36["ad_09"].incentive_applies)

    def test_test_pricing_capacity_and_day_zero_deadline_math(self):
        # case_138: start 2026-12-10, 1 delivery day + 2 review days = 2026-12-13 <= Dec 13 (feasible)
        ctx_138 = self._ctx("case_138")
        plan_138 = plan_request(self.data, ctx_138, media_manifest=self.manifest)
        self.assertEqual(len(plan_138.test_feasibility), 1)
        t138 = plan_138.test_feasibility[0]
        self.assertEqual(t138.estimated_cost_usd, 46.0)
        self.assertEqual(t138.available_for_test_usd, 46.0)
        self.assertTrue(t138.fits_budget)
        self.assertEqual(t138.result_date, pd.Timestamp("2026-12-13"))
        self.assertTrue(t138.fits_deadline)

        # case_426: start 2026-12-11, +3 days = 2026-12-14 > Dec 13 (fails deadline)
        ctx_426 = self._ctx("case_426")
        plan_426 = plan_request(self.data, ctx_426, media_manifest=self.manifest)
        t426 = plan_426.test_feasibility[0]
        self.assertEqual(t426.deadline_date, pd.Timestamp("2026-12-13"))
        self.assertEqual(t426.result_date, pd.Timestamp("2026-12-14"))
        self.assertFalse(t426.fits_deadline)

        # case_433 vs case_459 dual slot (Standard vs Accelerated)
        p433 = plan_request(self.data, self._ctx("case_433"), media_manifest=self.manifest)
        by_name_433 = {t.name: t for t in p433.test_feasibility}
        self.assertFalse(by_name_433["Standard"].fits_deadline)
        self.assertTrue(by_name_433["Accelerated"].feasible)

        p459 = plan_request(self.data, self._ctx("case_459"), media_manifest=self.manifest)
        by_name_459 = {t.name: t for t in p459.test_feasibility}
        self.assertFalse(by_name_459["Accelerated"].capacity_ok)  # 13 available < 16 needed
        self.assertFalse(by_name_459["Accelerated"].feasible)

        # case_50: media $22/arm * 2 + $6 setup = $50 <= $51 unallocated; Jan 28 + 1 + 2 = Jan 31
        p50 = plan_request(self.data, self._ctx("case_50"), media_manifest=self.manifest)
        t50 = p50.test_feasibility[0]
        self.assertEqual(t50.estimated_cost_usd, 50.0)
        self.assertTrue(t50.fits_budget)
        self.assertEqual(t50.result_date, pd.Timestamp("2026-01-31"))
        self.assertTrue(t50.fits_deadline)

    def test_creative_clearance_gates_fail_closed_on_unknown(self):
        # Unknown visual gates must not pass
        for reason in (
            "For the next Nashik placement, the only cleared render is the top 76% of its height. Artwork showing another store address is excluded.",
            "The current price-led slot is cleared only if the starting monthly price and four-line qualifier are both legible on screen.",
            "Demonstration inventory is available if the actual image shows the tilted dresser and open drawers.",
            "Seattle mobile video clearance. Keep the app order-ahead message and show a working pickup-time choice in the video itself.",
        ):
            res = evaluate_creative_clearance(
                {"limit_id": "l1", "scope_id": "s1", "ad_id": "a1", "reason": reason},
                ad_meta={"media_path": "media/x.jpg", "ad_copy": "copy", "cta": "Shop Now"},
                media_manifest=self.manifest,
            )
            self.assertTrue(res)
            self.assertEqual(res[0].status, "unknown")

        # Deterministic text-only check
        res_text = evaluate_creative_clearance(
            {"limit_id": "l2", "scope_id": "s1", "ad_id": "a1", "reason": "send no attached image or video."},
            ad_meta={"media_path": "", "ad_copy": "copy", "cta": "Install Now"},
        )
        self.assertEqual(res_text[0].status, "pass")

        # Deterministic video <= 4s check
        vsegs_ok = pd.DataFrame([{"segment_start_ms": 0, "segment_end_ms": 3900}])
        res_v_ok = evaluate_creative_clearance(
            {"limit_id": "l3", "scope_id": "s1", "ad_id": "a1", "reason": "The publisher has sold a maximum 4-second video slot. The played portion must fit the slot."},
            ad_meta={"media_path": "media/x.mp4"},
            video_segments_df=vsegs_ok,
        )
        self.assertEqual(res_v_ok[0].status, "pass")
        vsegs_bad = pd.DataFrame([{"segment_start_ms": 0, "segment_end_ms": 5000}])
        res_v_bad = evaluate_creative_clearance(
            {"limit_id": "l3", "scope_id": "s1", "ad_id": "a1", "reason": "The publisher has sold a maximum 4-second video slot. The played portion must fit the slot."},
            ad_meta={"media_path": "media/x.mp4"},
            video_segments_df=vsegs_bad,
        )
        self.assertEqual(res_v_bad[0].status, "fail")

    def test_multi_delivery_aggregation_across_10_scored_pairs(self):
        # case_161 has two deliveries for (scope_208, ad_173): spend 383.35 + 255.5, outcomes 30 + 83, sec 30/330 + 27/215
        ctx_161 = self._ctx("case_161")
        plan_161 = plan_request(self.data, ctx_161, media_manifest=self.manifest)
        cand_173 = next(c for c in plan_161.candidates if c.ad_id == "ad_173" and c.scope_id == "scope_208")
        self.assertEqual(len(cand_173.delivery_ids), 2)
        self.assertAlmostEqual(cand_173.spend_usd, 638.85)
        self.assertEqual(cand_173.qualifying_outcomes, 113)
        self.assertAlmostEqual(cand_173.secondary_metric["value"], round(100.0 * 57.0 / 545.0, 2))

        # case_58 has pending outcomes on both deliveries in (scope_241, ad_184) -> must not fund
        ctx_58 = self._ctx("case_58")
        plan_58 = plan_request(self.data, ctx_58, media_manifest=self.manifest)
        cand_184 = next(c for c in plan_58.candidates if c.ad_id == "ad_184" and c.scope_id == "scope_241")
        self.assertEqual(cand_184.primary_metric["status"], "pending")
        self.assertFalse(cand_184.eligible_for_funding)

    def test_ab_validity_and_peer_comparability(self):
        # Confounded vs isolated
        ab_393 = evaluate_ab_comparisons_for_request(self.data, self._ctx("case_393"))[0]
        self.assertEqual(ab_393.causal_validity, "valid_full_variant_confounded")
        self.assertFalse(ab_393.can_claim_isolated_lift)

        ab_539 = evaluate_ab_comparisons_for_request(self.data, self._ctx("case_539"))[0]
        self.assertEqual(ab_539.causal_validity, "valid_isolated")
        self.assertTrue(ab_539.can_claim_isolated_lift)

        # Contaminated cohorts
        for cid in ("case_52", "case_596", "case_541", "case_58"):
            ab = evaluate_ab_comparisons_for_request(self.data, self._ctx(cid))[0]
            self.assertEqual(ab.causal_validity, "invalid_contaminated")
            self.assertFalse(ab.can_claim_isolated_lift)

        # Cross-eligibility blocking
        ab_219 = evaluate_ab_comparisons_for_request(self.data, self._ctx("case_219"))[0]
        self.assertTrue(ab_219.has_ineligible_arm_delivery)
        self.assertFalse(ab_219.can_pool_arms)

        # Peer Meesho mismatch in case_33
        peers_33 = evaluate_peer_comparability(self.data, self._ctx("case_33"))
        self.assertTrue(peers_33)
        self.assertTrue(all(p.comparability == "not_comparable" for p in peers_33))

    def test_media_manifest_determinism(self):
        m1 = build_media_manifest(REPO_ROOT)
        m2 = build_media_manifest(REPO_ROOT)
        self.assertEqual(json.dumps(m1, sort_keys=True), json.dumps(m2, sort_keys=True))
        self.assertEqual(m1["summary"], {"total_assets": 88, "image_count": 60, "video_count": 28})
        for asset in m1["assets"].values():
            self.assertEqual(
                asset["visual_inspection"]["semantic_visual_inspection_status"],
                "not_performed_without_vlm",
            )


if __name__ == "__main__":
    unittest.main()

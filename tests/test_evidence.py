"""Unit and real-dataset regression tests for the evidence-access foundation."""
from __future__ import annotations

import unittest
from pathlib import Path

import pandas as pd

from code.data_access import ChallengeData
from code.evidence import (
    VALID_STATUSES,
    authoritative_outcome_snapshots,
    latest_reported_snapshot,
    meets_limit,
    ratio_metric,
    secondary_metric_result,
    settlement_status,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class EvidenceUnitTests(unittest.TestCase):
    def test_snapshot_filters_future_before_selecting_latest(self):
        frame = pd.DataFrame(
            [
                {"delivery_id": "d1", "event": "purchase", "reported_on": "2026-01-02", "count": 4},
                {"delivery_id": "d1", "event": "purchase", "reported_on": "2026-01-05", "count": 99},
            ]
        )
        frame["reported_on"] = pd.to_datetime(frame["reported_on"])
        result = latest_reported_snapshot(frame, ["delivery_id", "event"], pd.Timestamp("2026-01-03"))
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["count"], 4)

    def test_zero_denominator_is_not_zero_percent(self):
        self.assertEqual(ratio_metric(0, 0), {"value": None, "status": "unavailable"})

    def test_zero_numerator_with_positive_denominator_is_real_zero(self):
        self.assertEqual(ratio_metric(0, 20), {"value": 0.0, "status": "confirmed"})

    def test_ratio_metric_distinguishes_pending_from_unavailable(self):
        pending = ratio_metric(
            None,
            25,
            settles_on=pd.Timestamp("2026-06-08"),
            request_as_of=pd.Timestamp("2026-06-05"),
        )
        self.assertEqual(pending, {"value": None, "status": "pending"})

        unavail = ratio_metric(
            None,
            25,
            settles_on=pd.Timestamp("2026-06-04"),
            request_as_of=pd.Timestamp("2026-06-05"),
        )
        self.assertEqual(unavail, {"value": None, "status": "unavailable"})

    def test_limit_operators(self):
        self.assertIs(meets_limit(8, "<=", 8), True)
        self.assertIs(meets_limit(8, ">=", 8), True)
        self.assertIs(meets_limit(7, ">=", 8), False)
        self.assertIsNone(meets_limit(None, "<=", 8))

    def test_future_settlement_is_pending(self):
        row = {"count": 5, "settles_on": pd.Timestamp("2026-01-05"), "measurement_definition": "Final"}
        self.assertEqual(settlement_status(row, pd.Timestamp("2026-01-04")), "pending")

    def test_partial_window_beats_final_substring(self):
        row = {
            "count": 9492,
            "settles_on": pd.NaT,
            "measurement_definition": "Session denominator for this dashboard. The final day is incomplete.",
        }
        self.assertEqual(settlement_status(row, pd.Timestamp("2026-12-31")), "partial_window")

    def test_secondary_row_with_numerator_denominator_is_confirmed(self):
        row = {
            "numerator": 3,
            "denominator": 25,
            "settles_on": pd.NaT,
        }
        self.assertEqual(settlement_status(row, pd.Timestamp("2026-12-31")), "confirmed")
        checked = secondary_metric_result(row, pd.Timestamp("2026-12-31"), "<=", 15.0)
        self.assertEqual(checked["status"], "confirmed")
        self.assertAlmostEqual(checked["value"], 12.0)
        self.assertIs(checked["meets_limit"], True)

    def test_operational_export_does_not_override_signed_reconciliation(self):
        frame = pd.DataFrame(
            [
                {
                    "delivery_id": "d1",
                    "event": "kit",
                    "stage": "outcome",
                    "reported_on": pd.Timestamp("2026-01-26"),
                    "count": 23,
                    "measurement_definition": "Signed seven-day reconciliation. Complete cohort.",
                },
                {
                    "delivery_id": "d1",
                    "event": "kit",
                    "stage": "outcome",
                    "reported_on": pd.Timestamp("2026-01-29"),
                    "count": 27,
                    "measurement_definition": "Operational dashboard export. Rolling 14-day request submissions.",
                },
            ]
        )
        res = authoritative_outcome_snapshots(frame, pd.Timestamp("2026-01-29"))
        self.assertEqual(len(res), 1)
        self.assertEqual(int(res.iloc[0]["count"]), 23)


class RealDatasetRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = ChallengeData(REPO_ROOT)
        cls.all_requests = pd.concat(
            [cls.data.requests, cls.data.sample_requests], ignore_index=True
        )

    def _ctx(self, case_id: str):
        row = self.all_requests.loc[self.all_requests["case_id"] == case_id].iloc[0].to_dict()
        return self.data.request_context(row)

    def test_all_30_campaign_briefs_load(self):
        campaign_ids = sorted(self.all_requests["campaign_id"].unique())
        self.assertEqual(len(campaign_ids), 30)
        for cid in campaign_ids:
            brief = self.data.campaign_brief(cid)
            self.assertIn(f"`{cid}`", brief)

    def test_request_context_includes_required_fields(self):
        ctx_nv = self._ctx("case_12")
        self.assertEqual(ctx_nv.outcome_value_usd, 26.0)
        self.assertIsNone(ctx_nv.incentive_cost_usd)
        self.assertEqual(ctx_nv.decision_deadline, pd.Timestamp("2026-12-18"))
        self.assertTrue(ctx_nv.question)

        ctx_inc = self._ctx("case_59")
        self.assertIsNone(ctx_inc.outcome_value_usd)
        self.assertEqual(ctx_inc.incentive_cost_usd, 0.55)

    def test_case_164_and_case_323_authoritative_snapshots(self):
        for case_id, expected_count in (("case_164", 23), ("case_323", 13)):
            ctx = self._ctx(case_id)
            snap = self.data.authoritative_outcomes_for(ctx)
            delivery_id = "delivery_923" if case_id == "case_164" else "delivery_1061"
            row = snap.loc[snap["delivery_id"] == delivery_id].iloc[0]
            self.assertEqual(int(row["count"]), expected_count)
            self.assertEqual(settlement_status(row.to_dict(), ctx.as_of), "confirmed")

    def test_case_189_latest_secondary_snapshot_preserves_pending_notice(self):
        ctx = self._ctx("case_189")
        sec = self.data.latest_secondary_for(ctx)
        self.assertTrue((sec["metric"] == ctx.secondary_metric).all())
        row_947 = sec.loc[sec["delivery_id"] == "delivery_947"].iloc[0].to_dict()
        res = secondary_metric_result(row_947, ctx.as_of, ctx.secondary_operator, ctx.secondary_limit_pct)
        self.assertEqual(res["status"], "pending")
        self.assertIsNone(res["meets_limit"])

        row_946 = sec.loc[sec["delivery_id"] == "delivery_946"].iloc[0].to_dict()
        res_946 = secondary_metric_result(row_946, ctx.as_of, ctx.secondary_operator, ctx.secondary_limit_pct)
        self.assertEqual(res_946["status"], "confirmed")
        self.assertIs(res_946["meets_limit"], True)

    def test_case_55_confirmed_zero_outcome_vs_pending(self):
        ctx = self._ctx("case_55")
        snap = self.data.authoritative_outcomes_for(ctx)
        row = snap.loc[snap["delivery_id"] == "delivery_828"].iloc[0]
        self.assertEqual(int(row["count"]), 0)
        self.assertEqual(settlement_status(row.to_dict(), ctx.as_of), "confirmed")

    def test_peer_deliveries_and_ads_metadata_separated(self):
        ctx = self._ctx("case_33")
        campaign_delivs = self.data.deliveries_for(ctx, include_ad_metadata=True)
        peer_delivs = self.data.peer_deliveries_for(ctx)
        self.assertTrue((campaign_delivs["ad_source"] == "campaign").all())
        self.assertFalse(peer_delivs.empty)
        self.assertTrue((peer_delivs["ad_source"] == "peer").all())
        self.assertTrue(set(peer_delivs["delivery_id"]).isdisjoint(set(campaign_delivs["delivery_id"])))
        self.assertFalse(self.data.peer_outcomes_for(ctx).empty)

    def test_ab_tests_flag_ineligible_arm_deliveries(self):
        for case_id in ("case_219", "case_596", "case_52", "case_541"):
            ctx = self._ctx(case_id)
            ab = self.data.ab_tests_for(ctx, eligible_only=False)
            self.assertFalse(ab.empty)
            self.assertTrue(ab["has_ineligible_arm_delivery"].any())
            self.assertIn(0, set(ab["eligible"].dropna().astype(int)))
            ab_elig = self.data.ab_tests_for(ctx)
            self.assertTrue((ab_elig["eligible"] == 1).all())

    def test_default_eligible_only_blocks_ineligible_and_preserves_audit_opt_out(self):
        for case_id in ("case_02", "case_15", "case_46"):
            ctx = self._ctx(case_id)
            default_scopes = self.data.scopes_for(ctx)
            self.assertTrue((default_scopes["eligible"] == 1).all())
            default_delivs = self.data.deliveries_for(ctx)
            all_delivs = self.data.deliveries_for(ctx, eligible_only=False)
            audit_inelig = self.data.audit_ineligible_deliveries_for(ctx)
            self.assertFalse(audit_inelig.empty)
            self.assertTrue(set(default_delivs["delivery_id"]).isdisjoint(set(audit_inelig["delivery_id"])))
            self.assertEqual(len(default_delivs) + len(audit_inelig), len(all_delivs))

    def test_all_statuses_strictly_inside_output_contract(self):
        for _, row in self.data.tables["outcome_reports"].iterrows():
            st = settlement_status(row.to_dict(), pd.Timestamp("2026-12-31"))
            self.assertIn(st, VALID_STATUSES)
        for _, row in self.data.tables["secondary_reports"].iterrows():
            st = settlement_status(row.to_dict(), pd.Timestamp("2026-12-31"))
            self.assertIn(st, VALID_STATUSES)

    def test_all_537_requests_respect_as_of_and_accessors(self):
        self.assertEqual(len(self.all_requests), 537)
        for _, row in self.all_requests.iterrows():
            ctx = self.data.request_context(row.to_dict())
            scopes = self.data.scopes_for(ctx)
            self.assertFalse(scopes.empty, f"No scopes for {ctx.case_id}")
            elig_scopes = self.data.scopes_for(ctx, eligible_only=True)
            if not elig_scopes.empty:
                self.assertTrue((elig_scopes["eligible"] == 1).all())
            limits = self.data.limits_for(ctx, active_only=True)
            self.assertTrue((limits["effective_on"] <= ctx.as_of).all())
            self.assertTrue((limits["reported_on"] <= ctx.as_of).all())
            delivs = self.data.deliveries_for(ctx)
            self.assertTrue((delivs["delivery_date"] <= ctx.as_of).all())
            outs = self.data.authoritative_outcomes_for(ctx)
            if not outs.empty:
                self.assertTrue((outs["reported_on"] <= ctx.as_of).all())
                self.assertTrue((outs["event"] == ctx.success_event).all())
            secs = self.data.latest_secondary_for(ctx)
            if not secs.empty:
                self.assertTrue((secs["reported_on"] <= ctx.as_of).all())
                self.assertTrue((secs["metric"] == ctx.secondary_metric).all())
            ab = self.data.ab_tests_for(ctx)
            if not ab.empty:
                self.assertTrue((ab["reported_on"] <= ctx.as_of).all())
            vs = self.data.video_segments_for(ctx)
            if not vs.empty:
                self.assertTrue((vs["reported_on"] <= ctx.as_of).all())

    def test_malformed_non_null_date_raises_value_error(self):
        bad = pd.Series(["2026-01-01", "not-a-date", None])
        with self.assertRaises(ValueError):
            self.data._parse_date_series(bad, "test_table", "reported_on")


if __name__ == "__main__":
    unittest.main()

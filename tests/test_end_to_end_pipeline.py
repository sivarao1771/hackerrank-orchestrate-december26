"""End-to-end tests for code.main, code.reasoning, creative media observations, and code.evaluation.main."""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from code.allocation import plan_request
from code.data_access import ChallengeData
from code.evaluation.main import evaluate_submission
from code.main import OUTPUT_COLUMNS, run_pipeline
from code.media_index import load_media_observations, load_or_build_media_manifest

REPO_ROOT = Path(__file__).resolve().parents[1]


class EndToEndPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = ChallengeData(REPO_ROOT)
        cls.manifest = load_or_build_media_manifest(REPO_ROOT)
        cls.observations = load_media_observations(REPO_ROOT)

    def _ctx(self, case_id: str, scored: bool = True):
        df = self.data.requests if scored else self.data.sample_requests
        row = df.loc[df["case_id"] == case_id].iloc[0].to_dict()
        return self.data.request_context(row)

    def test_sample_pipeline_end_to_end_csv_and_traces(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            out_csv = tmp / "sample_out.csv"
            trace_jsonl = tmp / "sample_traces.jsonl"
            summary = run_pipeline(
                input_root=REPO_ROOT,
                output_csv_path=out_csv,
                trace_jsonl_path=trace_jsonl,
                use_sample_requests=True,
            )
            self.assertEqual(summary["total_requests"], 37)
            raw = out_csv.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertNotIn(b"\r\n", raw)

            with out_csv.open("r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                self.assertEqual(list(reader.fieldnames or []), OUTPUT_COLUMNS)
                rows = list(reader)
            self.assertEqual(len(rows), 37)

            with (REPO_ROOT / "dataset" / "sample_output.csv").open("r", encoding="utf-8-sig", newline="") as f:
                expected = {r["case_id"]: r for r in csv.DictReader(f)}

            for r in rows:
                cid = r["case_id"]
                exp = expected[cid]
                for col in (
                    "allocations_json",
                    "decision_metrics_json",
                    "creative_recommendations_json",
                    "comparisons_json",
                    "evidence_refs_json",
                ):
                    self.assertNotIn("\n", r[col])
                    parsed = json.loads(r[col])
                    self.assertIsInstance(parsed, list)
                    self.assertTrue(all(isinstance(x, dict) for x in parsed))

                got_alloc = sorted(
                    (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
                    for a in json.loads(r["allocations_json"])
                )
                exp_alloc = sorted(
                    (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
                    for a in json.loads(exp["allocations_json"])
                )
                self.assertEqual(got_alloc, exp_alloc, cid)
                self.assertAlmostEqual(
                    float(r["unallocated_budget_usd"]), float(exp["unallocated_budget_usd"]), places=5
                )

            trace_lines = [json.loads(line) for line in trace_jsonl.read_text(encoding="utf-8").splitlines() if line]
            self.assertEqual(len(trace_lines), 37)
            self.assertTrue(all(t["runtime_model_usage"]["external_api_calls"] == 0 for t in trace_lines))

    def test_verified_creative_observations_and_fail_closed_gates(self):
        # JBL opposing played-window clips: case_71 funds ad_200, case_192 funds ad_201
        p71 = plan_request(
            self.data, self._ctx("case_71"), media_manifest=self.manifest, media_observations=self.observations
        )
        self.assertEqual([(a["ad_variant_id"], a["allocation_usd"]) for a in p71.allocations], [("ad_200", 150)])

        p192 = plan_request(
            self.data, self._ctx("case_192"), media_manifest=self.manifest, media_observations=self.observations
        )
        self.assertEqual([(a["ad_variant_id"], a["allocation_usd"]) for a in p192.allocations], [("ad_201", 150)])

        # Amul uncropped photo in case_52 fails crop gate (shows Sambhajinagar banner in bottom ~24%)
        p52 = plan_request(
            self.data, self._ctx("case_52"), media_manifest=self.manifest, media_observations=self.observations
        )
        self.assertEqual(p52.allocations, [])
        self.assertTrue(
            all(
                cl.status == "fail"
                for c in p52.candidates
                for cl in c.creative_clearances
                if cl.gate_name == "cropped_storefront_top_76pct"
            )
        )

        # Starbucks live working pickup selector in case_236 & case_394 fails closed as unknown
        for cid, unknown_ad in (("case_236", "ad_13"), ("case_394", "ad_193")):
            plan = plan_request(
                self.data, self._ctx(cid), media_manifest=self.manifest, media_observations=self.observations
            )
            self.assertEqual(plan.allocations, [])
            cand = next(c for c in plan.candidates if c.ad_id == unknown_ad)
            self.assertEqual(cand.creative_clearances[0].status, "unknown")

        # Tampered SHA-256 in media_observations must fail closed as unknown
        tampered = json.loads(json.dumps(self.observations))
        tampered["assets"]["media/jbl/soundgear-sisters-training-1022795287549995.mp4"]["sha256"] = "0" * 64
        p71_bad = plan_request(
            self.data, self._ctx("case_71"), media_manifest=self.manifest, media_observations=tampered
        )
        self.assertEqual(p71_bad.allocations, [])
        self.assertTrue(all(cl.status == "unknown" for c in p71_bad.candidates for cl in c.creative_clearances))

    def test_evaluator_detects_tampered_budget_in_generated_csv(self):
        scored_csv = REPO_ROOT / "output.csv"
        self.assertTrue(scored_csv.is_file(), "Expected root output.csv to verify evaluator")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            res = evaluate_submission(REPO_ROOT, output_csv_path=scored_csv, eval_dir=tmp / "eval_ok")
            self.assertEqual(res["total_cases"], 500)
            self.assertEqual(res["passed"], 500)
            self.assertEqual(res["failed"], 0)
            self.assertEqual(res["global_issues"], [])

            # Check confirmed-zero vs pending-null serialization rules in output.csv
            with scored_csv.open("r", encoding="utf-8", newline="") as f:
                rows_by_id = {r["case_id"]: r for r in csv.DictReader(f)}
            dm_55 = json.loads(rows_by_id["case_55"]["decision_metrics_json"])
            cand_46 = next(x for x in dm_55 if x["ad_variant_id"] == "ad_46")
            self.assertEqual(cand_46["qualifying_outcomes"], 0)
            self.assertIs(type(cand_46["qualifying_outcomes"]), int)
            self.assertEqual(cand_46["primary"]["status"], "unavailable")

            dm_58 = json.loads(rows_by_id["case_58"]["decision_metrics_json"])
            cand_184 = next(x for x in dm_58 if x["ad_variant_id"] == "ad_184")
            self.assertIsNone(cand_184["qualifying_outcomes"])
            self.assertEqual(cand_184["primary"]["status"], "pending")

            # Tamper unallocated_budget_usd in a temp copy and confirm evaluator rejects it without overwriting real reports
            bad_csv = tmp / "bad_output.csv"
            with scored_csv.open("r", encoding="utf-8", newline="") as src:
                bad_rows = list(csv.DictReader(src))
            bad_rows[0]["unallocated_budget_usd"] = "999999"
            with bad_csv.open("w", encoding="utf-8", newline="") as dst:
                writer = csv.DictWriter(dst, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(bad_rows)
            bad_res = evaluate_submission(REPO_ROOT, output_csv_path=bad_csv, eval_dir=tmp / "eval_bad")
            self.assertEqual(bad_res["failed"], 1)


if __name__ == "__main__":
    unittest.main()

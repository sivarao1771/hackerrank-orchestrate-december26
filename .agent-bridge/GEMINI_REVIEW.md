# Gemini Technical Review Log

Independent technical reviews, verified bugs, risks, test audit results, and recommendations from Gemini (senior technical reviewer).

## Review Standards

Every reported issue follows this structure:
- **Task ID** (`TASK-XXX`)
- **Severity:** `Critical` | `High` | `Medium` | `Low`
- **Classification:** `Verified Bug` | `Potential Risk` | `Suggestion`
- **Location:** Exact file path and line numbers, or affected dataset records (`case_id`, `scope_id`, `delivery_id`, `report_id`, `limit_id`)
- **What is wrong**
- **Why it matters to the challenge score**
- **Supporting evidence**
- **Recommended correction**
- **Independent reproduction:** Whether reproduced locally (`Yes` / `No` + command/result)

---

## Reviews

## TASK-001: Independent Review of Evidence-Access Foundation

- **Reviewed Branch / HEAD:** `agent/development` at `8815f94` (code under review from `3c3fd8c`)
- **Files Inspected:** `code/data_access.py`, `code/evidence.py`, `code/__init__.py`, `tests/test_evidence.py`, `docs/dataset-evidence-audit.md`, `.github/workflows/validate-evidence.yml`, plus all 8 SQLite databases, CSVs, and 30 campaign briefs in `dataset/`.
- **Overall Assessment:** The temporal filtering structure (`<= request.as_of`) in `ChallengeData` is a solid start, **but there are 2 Critical and 7 High verified bugs/gaps** (plus 2 Medium and 1 Low) in `code/data_access.py`, `code/evidence.py`, `docs/dataset-evidence-audit.md`, and `tests/test_evidence.py` that will silently corrupt metric statuses, drop signed reconciliations in favor of operational dashboard exports, crash on campaign brief lookup, and omit peer/creative/request fields needed for scored cases.

---

### Prioritized Findings

#### 1. `latest_reported_snapshot` discards signed reconciliations when a newer operational dashboard export exists (`case_164`, `case_323`)
- **Task ID:** `TASK-001`
- **Severity:** `Critical`
- **Classification:** `Verified Bug`
- **Location:** `code/evidence.py:7-28`; dataset records `outcome_reports` for `case_164` (`delivery_923`) and `case_323` (`delivery_1061`).
- **What is wrong:** `latest_reported_snapshot` deduplicates purely by `sort_values([*keys, reported_column]).drop_duplicates(keys, keep="last")`. It ignores `measurement_definition` precedence.
- **Why it matters to the challenge score:** In `case_164` and `case_323` (`as_of = 2026-01-29`), an un-reconciled `Operational dashboard export` (`count = 27`) was published on `2026-01-29` *after* the authoritative `Signed seven-day reconciliation` (`2026-01-26` `count = 23` in `case_164`; `2026-01-28` `count = 13` in `case_323`). Both request prompts explicitly state that the latest *signed seven-day reconciliation* controls the decision and the operational export includes duplicate households and pending checks. Taking `keep="last"` by `reported_on` selects `27` instead of `23` / `13`.
- **Supporting evidence:**
  - `case_164` / `delivery_923`: `2026-01-26` (`count=23`, `"Signed seven-day reconciliation..."`) vs `2026-01-29` (`count=27`, `"Operational dashboard export. Rolling 14-day request submissions at refresh time. Includes repeated household submissions and pending model checks."`).
  - `case_323` / `delivery_1061`: `2026-01-26` (`count=23`) -> `2026-01-28` (`count=13`, `"Signed seven-day reconciliation... Signed review replacing the cumulative snapshot..."`) -> `2026-01-29` (`count=27`, operational export).
- **Recommended correction:** Implement an explicit outcome snapshot resolver that separates authoritative/signed/final qualifying outcome reports from rolling operational dashboard exports and placeholders (`dashboard_display_count`), selecting the latest authoritative snapshot `<= as_of` rather than blindly taking `MAX(reported_on)`.
- **Independent reproduction:** **Yes.** Executed `latest_reported_snapshot` via Python on `ChallengeData` for `case_164` and `case_323`; it returned `count = 27.0` (`Operational dashboard export`) for `delivery_923` and `delivery_1061`.

#### 2. `settlement_status` always misclassifies `secondary_reports` rows because it reads nonexistent `"count"` key
- **Task ID:** `TASK-001`
- **Severity:** `Critical`
- **Classification:** `Verified Bug`
- **Location:** `code/evidence.py:30-35` vs `dataset/secondary_reports.sqlite` schema (`numerator`, `denominator`, `window_days`, `reported_on`, `settles_on`).
- **What is wrong:** `settlement_status` executes `count = row.get("count")` (`code/evidence.py:31`). `secondary_reports` rows have `numerator` and `denominator`, not `count`. Therefore `count` is always `None` (`pd.isna(count)` is `True`), causing line 35 to return `"pending"` (when `settles_on` is `NaT` or `> as_of`) or `"unavailable"` (when `settles_on <= as_of`) for every single `secondary_reports` row — even fully settled ones.
- **Why it matters to the challenge score:** If any downstream code calls `settlement_status` on secondary metrics, every settled secondary guardrail check is falsely treated as `"pending"` or `"unavailable"`, blocking valid ad allocations across all 500 cases.
- **Supporting evidence:** `secondary_reports` columns: `['report_id', 'delivery_id', 'metric', 'numerator', 'denominator', 'window_days', 'reported_on', 'settles_on']`.
- **Recommended correction:** Split `outcome_settlement_status` and `secondary_settlement_status` (checking `numerator` and `denominator > 0` for secondary reports, and distinguishing `numerator is None` with future `settles_on` as `"pending"` vs missing/zero denominator as `"unavailable"`).
- **Independent reproduction:** **Yes.** Called `settlement_status` on `secondary-report_01` (`delivery_01`, `numerator=3.0`, `denominator=25`, `settles_on=NaT`, `as_of=2026-12-31`); it returned `"pending"`.

#### 3. `campaign_brief` fails with `KeyError` on every campaign due to escaped backticks
- **Task ID:** `TASK-001`
- **Severity:** `High`
- **Classification:** `Verified Bug`
- **Location:** `code/data_access.py:92` (`if f"\`{campaign_id}\`" in content:`).
- **What is wrong:** The format string contains literal backslash-backtick (`\`\``) instead of plain backticks (`` ` ``). Campaign brief markdown files contain ``- **Campaign ID** `campaign_01` `` (without backslashes).
- **Why it matters to the challenge score:** Any pipeline step calling `ChallengeData.campaign_brief(...)` crashes immediately for all 30 campaigns.
- **Supporting evidence:** Inspected `code/data_access.py:92` and `dataset/campaign_briefs/*.md`.
- **Recommended correction:** Replace `f"\`{campaign_id}\`"` with `` f"`{campaign_id}`" `` (and optionally index briefs once at `__init__`).
- **Independent reproduction:** **Yes.** `data.campaign_brief("campaign_01")` raised `KeyError: 'No campaign brief found for campaign_01'`.

#### 4. `settlement_status` falsely marks incomplete dashboard rows as `"confirmed"`, misses signed reconciliations, and emits non-contract `"available"` status
- **Task ID:** `TASK-001`
- **Severity:** `High`
- **Classification:** `Verified Bug`
- **Location:** `code/evidence.py:38-42`, `code/evidence.py:51`; `dataset/output_json.md:19-23`.
- **What is wrong:**
  1. Line 40 checks `any(term in definition for term in ("final", "signed review", "reconciled", "settled"))`. This matches `"final"` inside **`"Session denominator for this dashboard. The final day is incomplete."`** (19 rows) and **`"Engaged sessions. The final day is a partial export..."`** (19 rows), returning **`"confirmed"`** for incomplete/partial data.
  2. Line 40 fails to match `"Signed seven-day reconciliation..."` (because `"reconciled"` does not match `"reconciliation"` and `"signed review"` does not match `"Signed seven-day"`), returning `"available"`.
  3. All 4,049 normal settled `outcome_reports` rows (`measurement_definition=None`, `settles_on=None`, integer `count`) and `ratio_metric` (`line 51`) return `"available"`, which is **not** in `dataset/output_json.md`'s allowed status enum (`confirmed`, `pending`, `unavailable`, `partial_window`, `projected`).
- **Why it matters to the challenge score:** Emitting `"available"` in `decision_metrics_json` violates the output schema contract, and marking partial/incomplete exports as `"confirmed"` violates evidence truthfulness.
- **Supporting evidence:** Audited all 4,571 `outcome_reports` rows: `38` partial/incomplete rows returned `"confirmed"`, `4` `"Signed seven-day reconciliation..."` rows returned `"available"`, and `4,049` settled `None`-definition rows returned `"available"`.
- **Recommended correction:**
  - Check negative/partial indicators (`"incomplete"`, `"partial"`, `"still open"`, `"pending"`, `"provisional"`, `"rolling"`) **before** positive settlement indicators (`"final"`, `"signed"`, `"reconcil"`, `"settled"`).
  - Map settled records (`count` not null, `settles_on` null or `<= as_of`, no partial/pending caveat) to `"confirmed"`, not `"available"`.
- **Independent reproduction:** **Yes.** Tested on `outcome-report_4211` (`"Session denominator for this dashboard. The final day is incomplete."`) -> returned `"confirmed"`; tested on `outcome-report_1879` (`"Signed seven-day reconciliation..."`) -> returned `"available"`.

#### 5. `RequestContext` drops critical request fields (`decision_deadline`, `outcome_value_usd`, `incentive_cost_usd`, `question`)
- **Task ID:** `TASK-001`
- **Severity:** `High`
- **Classification:** `Verified Bug`
- **Location:** `code/data_access.py:27-50`.
- **What is wrong:** `RequestContext` omits `decision_deadline`, `outcome_value_usd`, `incentive_cost_usd`, and `question` present in `marketing_requests.csv` and `sample_marketing_requests.csv`.
- **Why it matters to the challenge score:**
  - `net_value` requests (52 scored cases): 36 carry `outcome_value_usd` in CSV and 10 carry `incentive_cost_usd` in CSV.
  - Proposed A/B test timing checks require `decision_deadline` (`fits_deadline` in `comparisons_json`).
  - Request-specific instructions (stress tests, reopen recommendations, peer benchmark critiques, creative tasks) live in `question`.
- **Supporting evidence:** CSV headers of `dataset/marketing_requests.csv` contain 13 columns; `RequestContext` captures 9.
- **Recommended correction:** Add `question: str`, `decision_deadline: pd.Timestamp`, `outcome_value_usd: float | None`, and `incentive_cost_usd: float | None` (converting `NaN` to `None`) to `RequestContext`, and normalize `decision_deadline` in `_normalize_dates()`.
- **Independent reproduction:** **Yes.** Inspected `code/data_access.py:27-50` and verified column counts in `marketing_requests.csv`.

#### 6. `ChallengeData` has no accessors for `ads` metadata or peer deliveries (`case_scopes.case_id IS NULL`)
- **Task ID:** `TASK-001`
- **Severity:** `High`
- **Classification:** `Verified Bug`
- **Location:** `code/data_access.py:96-167`.
- **What is wrong:** `scopes_for` filters `scopes["case_id"].astype(str) == request.case_id`, and all downstream methods (`deliveries_for`, `outcomes_for`, `secondary_for`, `ab_tests_for`, `video_segments_for`) restrict `delivery_id` via `scopes_for`. There are **no** methods to fetch `ads` rows (`ad_copy`, `cta`, `media_path`, `ad_source`, `brand`) or the **45 peer deliveries** (`case_scopes.case_id IS NULL`, `ads.ad_source == 'peer'`).
- **Why it matters to the challenge score:** At least 26 scored questions explicitly reference peer brands, peer ads, or peer deliveries (e.g., `Anker soundcore`, `Best Buy`, `Dunkin’`, `Ford Pro UK`, `Gong cha Vietnam`, `Google Pixel`, `Lindt`, `Meesho`, `New Balance`, `Square`), and creative/multimodal checks require `ads.ad_copy`, `ads.cta`, and `ads.media_path`.
- **Supporting evidence:** `case_scopes` has 45 `case_id IS NULL` rows linked to 45 `delivery_report` rows where `ads.ad_source == 'peer'`, joined to `ads.campaign_id == request.campaign_id`.
- **Recommended correction:** Add `ads_for(request)` (or `ad_by_id`) and `peer_deliveries_for(request)` (joining `case_scopes.case_id.isna()` + `ads.campaign_id == request.campaign_id` + `delivery_date <= request.as_of`) plus peer outcome/secondary accessors filtered by `reported_on <= request.as_of`.
- **Independent reproduction:** **Yes.** Inspected `code/data_access.py:96-167` and verified the 45 peer rows in `case_scopes.sqlite`, `delivery_report.sqlite`, and `ads.sqlite`.

#### 7. Scope/delivery filtering alone is insufficient for `ad_limits`, `ab_tests`, `outcome_reports`, and `secondary_reports`
- **Task ID:** `TASK-001`
- **Severity:** `High`
- **Classification:** `Verified Bug` (missing critical filtering/guardrails in the evidence layer)
- **Location:** `code/data_access.py:96-156` and `code/evidence.py`.
- **What is wrong:** Returning all rows matching `scope_id`/`delivery_id` and `<= as_of` leaves five major traps unguarded:
  1. **Ineligible scopes (`eligible == 0`):** `scopes_for` and `deliveries_for` mix `eligible == 1` and `eligible == 0` scopes (467 `eligible=0` deliveries across 332 scored cases, including 42 funnel-only historical benchmark deliveries).
  2. **Contaminated `ab_tests` arm pooling:** 4 scored A/B comparisons (`ab-test_219`, `ab-test_596`, `ab-test_52`, `ab-test_541`) include BOTH an `eligible == 1` delivery and an `eligible == 0` delivery inside `arm_02`. Calling `ab_tests_for` and aggregating by `arm_id` would pool ineligible deliveries into the arm.
  3. **Event stage/name mixing in `outcomes_for`:** Returns all `event`s (`funnel`, `dashboard_display_count`, and `outcome`), not filtered to `request.success_event`.
  4. **Metric mixing in `secondary_for`:** 20 deliveries have 2 distinct `metric` names (e.g., `delivery_946`, `delivery_947` in `case_189`); `secondary_for` does not filter by `request.secondary_metric`.
  5. **Dated `ad_limits` snapshots & `reason` constraints:** `limits_for` returns all `<= as_of` revisions (`194` `(scope_id, ad_id)` pairs have 2–3 rows) without selecting the active limit or surfacing `remaining_capacity`, indivisible block rules, per-booking finance contribution, or creative clearance rules in `reason`.
- **Why it matters to the challenge score:** Failing to isolate these in the evidence layer causes budget allocations to ineligible scopes, pooling errors in A/B comparisons, wrong denominator/metric picks, and missed cap/finance/creative rules.
- **Supporting evidence:** Direct SQLite/Python verification across all 500 scored requests (`ab-test_219` `arm_02` spans `scope_137` `eligible=1` and `scope_139` `eligible=0`; `case_189` `delivery_947` has both `workflow_verification_failure_rate` and `correct_practice_org_share_of_workflow_starts`).
- **Recommended correction:** Add explicit helper methods/filters for: `eligible_scopes_for`, `outcomes_for(..., event=request.success_event)`, `secondary_for(..., metric=request.secondary_metric)`, active `latest_limit_per_scope_ad` (using `(effective_on, reported_on)`), and A/B test arm validation joining `case_scopes.eligible` + `assignment_method` caveats.
- **Independent reproduction:** **Yes.** Reproduced the multi-metric and multi-scope A/B test records directly from `dataset/*.sqlite`.

#### 8. `ratio_metric` conflates pending secondary reports with `"unavailable"` and emits `"available"`
- **Task ID:** `TASK-001`
- **Severity:** `High`
- **Classification:** `Verified Bug`
- **Location:** `code/evidence.py:44-51`.
- **What is wrong:** `ratio_metric(numerator, denominator)` returns `{"value": None, "status": "unavailable"}` whenever `pd.isna(numerator)` — even when the secondary report is **pending** (`settles_on > request.as_of`, which `output_json.md:20` and `sample_output.csv` `case_01`–`case_05` require to be `"pending"`). It also returns `"available"` instead of `"confirmed"` when settled, and has no support for `partial_window` or `projected`.
- **Why it matters to the challenge score:** Emitting `"unavailable"` instead of `"pending"` (and `"available"` instead of `"confirmed"`) directly mismatches `dataset/output_json.md` and `sample_output.csv`.
- **Supporting evidence:** `sample_output.csv` `case_01` (`ad_12`, `scope_29`): `"value": null, "status": "pending", "meets_limit": null`.
- **Recommended correction:** Compute `secondary_metric_status(row, request_as_of)` first (handling `pending` when `numerator is None` and `settles_on > as_of` or `NaT`, `unavailable` when denominator is missing/`<=0` or report missing), then map settled valid ratios to `"confirmed"`.
- **Independent reproduction:** **Yes.** Verified against `code/evidence.py:44-51` and `sample_output.csv`.

#### 9. `tests/test_evidence.py` provides minimal synthetic coverage and misses all real-dataset failure modes
- **Task ID:** `TASK-001`
- **Severity:** `High`
- **Classification:** `Verified Bug` (test suite gap)
- **Location:** `tests/test_evidence.py:1-27`.
- **What is wrong:** The suite has only 5 toy synthetic tests totaling 27 lines. It never imports or runs `ChallengeData`, never loads `dataset/`, and does not test `campaign_brief`, `RequestContext`, `latest_reported_snapshot` vs operational exports (`case_164`/`case_323`), `secondary_reports` pending-after-settled (`case_189`), `settlement_status` on `secondary_reports` or `"final day is incomplete"`, `ad_limits` (`effective_on` + `reported_on`), or peer/A-B eligibility boundaries.
- **Why it matters to the challenge score:** Passing CI creates false confidence while critical bugs (`campaign_brief`, `settlement_status` on `secondary_reports`, `case_164`/`case_323` snapshot precedence) remain undetected.
- **Supporting evidence:** Direct execution of all 5 functions in `tests/test_evidence.py` succeeded while bugs #1–#4 above reproduced immediately on real data.
- **Recommended correction:** Add regression tests using both synthetic edge cases and real dataset fixtures (`case_01`, `case_25`, `case_55`, `case_164`, `case_189`, `case_323`, `ab-test_219`, `campaign_01`–`campaign_30`).
- **Independent reproduction:** **Yes.** Ran all 5 test functions in Python; all 5 passed despite bugs #1–#8.

#### 10. Silent `NaT` coercion on date parsing & `settlement_status` ambiguity on `settles_on <= as_of` with `count=None`
- **Task ID:** `TASK-001`
- **Severity:** `Medium`
- **Classification:** `Potential Risk`
- **Location:** `code/data_access.py:82` (`errors="coerce"`) and `code/evidence.py:34-35`.
- **What is wrong:**
  1. `pd.to_datetime(frame[column], errors="coerce")` silently converts any unexpected date format into `NaT`, which is then silently dropped by `<= request.as_of` comparisons instead of raising a data validation error.
  2. `code/evidence.py:35` returns `"unavailable"` if `count` is `None` and `settles_on <= request_as_of`. In the real dataset, 5 rows (`case_43`/`delivery_820`, `case_55`/`delivery_828`, `case_70`/`delivery_846`, `case_74`/`delivery_848`, `case_81`/`delivery_853`) have an earlier `count=None` row whose `settles_on` is `<= as_of` and is superseded on `as_of` by a final reconciled row (`count=20`, `0`, `19`, `22`, `21`). Calling `settlement_status` before snapshot selection marks those superseded rows `"unavailable"`, whereas if any future row genuinely remained `None` past `settles_on` with `"Qualification review still open"`, `"pending"` vs `"unavailable"` needs explicit handling.
- **Why it matters to the challenge score:** Silent `NaT` drops could hide valid evidence; premature status classification before snapshot deduplication produces wrong statuses.
- **Supporting evidence:** Inspected `outcome_reports` rows where `count IS NULL AND settles_on <= as_of` (`case_43`, `case_55`, `case_70`, `case_74`, `case_81`).
- **Recommended correction:** Validate that non-null date strings parse cleanly without introducing new `NaT`s; always run authoritative snapshot resolution before evaluating `settlement_status`.
- **Independent reproduction:** **Yes.** Reproduced `"unavailable"` on the superseded `2026-03-21` row of `case_43` (`delivery_820`).

#### 11. Audit discrepancies in `docs/dataset-evidence-audit.md`
- **Task ID:** `TASK-001`
- **Severity:** `Medium`
- **Classification:** `Verified Bug` (documentation inaccuracy)
- **Location:** `docs/dataset-evidence-audit.md:43-44` and `docs/dataset-evidence-audit.md:60`.
- **What is wrong:**
  1. Lines 43–44 report `11` secondary `reported_on > as_of` rows and `12` secondary `settles_on > as_of` rows. Those numbers apply **only to the 500 scored requests**, whereas Section 2 (`line 29`) reports combined counts (`537` cases). Across the combined dataset (`scored + sample`), there are **71** `reported_on > as_of` rows (11 scored + 60 sample) and **77** `settles_on > as_of` rows (12 scored + 65 sample).
  2. Line 60 cites `"incomplete identity reconciliation"` in `ab_tests`. Substring inspection across all 210 `ab_tests` rows found `0` occurrences of `"identity"` (the actual caveat wording in `ab-test_541` is `"unlinked roster"` / `"retry invitation"`).
- **Why it matters to the challenge score:** Mixing scored-only and combined counts in the audit doc can mislead test assertions; inaccurate phrasing in `ab_tests` summaries risks mismatched rule parsing.
- **Supporting evidence:** Direct pandas join across `secondary_reports`, `delivery_report`, `case_scopes`, `marketing_requests.csv`, and `sample_marketing_requests.csv`; direct SQLite scan of `ab_tests`.
- **Recommended correction:** Clarify in `docs/dataset-evidence-audit.md:43-44` that `11`/`12` are scored-only while `71`/`77` are combined, and replace `"incomplete identity reconciliation"` with the exact observed phrasing (`"unlinked roster"` / `"post-flight roster reconciliation"`).
- **Independent reproduction:** **Yes.** Reproduced exact counts (`scored_only`: 11, 12; `combined`: 71, 77; `'identity'` in `ab_tests`: 0).

#### 12. Workflow `.github/workflows/validate-evidence.yml` & package naming (`code/__init__.py`)
- **Task ID:** `TASK-001`
- **Severity:** `Low`
- **Classification:** `Suggestion` / `Potential Risk`
- **Location:** `.github/workflows/validate-evidence.yml:1-46` and `code/__init__.py`.
- **What is wrong / limited:**
  1. Workflow YAML syntax, paths, and dependencies (`pandas`, `pytest`) are valid, **no issues** with syntax. However, its inline validation only checks `data.requests.iloc[0]` (`case_36`) and only 4 of the 7 accessors (`scopes_for`, `limits_for`, `deliveries_for`, `outcomes_for`), skipping `campaign_brief`, `secondary_for`, `ab_tests_for`, `video_segments_for`, and the remaining 499+37 requests.
  2. Adding `code/__init__.py` makes `code` a top-level package when CWD is the repo root, which shadows Python's standard library `code` module (`import code`). No failure was observed in `pandas` or the test functions, but tools/debuggers importing stdlib `code` from repo root could collide.
- **Why it matters to the challenge score:** Deeper CI smoke checks across all 500+37 requests and all accessors prevent regressions from reaching `output.csv`.
- **Recommended correction:** Expand `.github/workflows/validate-evidence.yml` to run `campaign_brief` across all 30 campaigns and all `ChallengeData` accessors across all 500+37 requests. Keep package collision in mind if any dependency imports stdlib `code`.
- **Independent reproduction:** **Yes.** Executed the `.github/workflows/validate-evidence.yml` Python snippet locally on `pandas 2.3.1` (`{'scopes': 1, 'limits': 0, 'deliveries': 2, 'outcomes': 4}`) and verified all 500+37 temporal bounds.

---

### Explicit Area-by-Area Summary (per `TASK-001` Required Output)

1. **Columns & types in `data_access.py`:** Bugs #3 (`campaign_brief` escaped backticks), #5 (`RequestContext` missing fields), #6 (missing `ads` and peer accessors).
2. **Context parsing, dates, joins, `as_of` filtering:** Temporal `<= as_of` filtering on `deliveries_for`, `limits_for`, `outcomes_for`, `secondary_for`, `ab_tests_for`, `video_segments_for` verified across all 500+37 requests (**No leakage findings** on those 6 accessors); risk #10 (`errors="coerce"` silent `NaT`, missing `decision_deadline` normalization).
3. **Evidence population sufficiency:** Bug #7 (`eligible=0` mixing, `ab-test_219`/`596`/`52`/`541` cross-eligibility arm pooling, unfiltered `event`/`metric` returns, unparsed `ad_limits.reason` rules).
4. **`latest_reported_snapshot` & `settlement_status`:** Critical Bugs #1 (`case_164`/`case_323` operational export overriding signed reconciliation) and #2 (`secondary_reports` lacking `count`), plus High Bug #4 (`"final"` matching incomplete exports, missing `"Signed seven-day reconciliation"`, non-contract `"available"`).
5. **Status & zero/null semantics:** Bug #8 (`ratio_metric` conflating `pending` with `unavailable`, emitting `"available"`); `ratio_metric(0, 20)` -> `0.0` and `meets_limit` (`<=`/`>=`) verified accurate (**No findings** on zero-vs-zero-denom or operator direction).
6. **Tests & execution:** Bug #9 (minimal test suite). Local environment note: `pytest` is not installed in the local Python 3.11 runtime (`python -m pytest -q` exited with `No module named pytest`), so `tests/test_evidence.py` functions were executed directly via Python 3.11 + `pandas 2.3.1` (all 5 passed) alongside real-dataset checks.
7. **GitHub Actions workflow:** **No syntax/path/dependency bugs**; Suggestion #12 to expand coverage beyond `iloc[0]`.
8. **`docs/dataset-evidence-audit.md` audit:** Bug #11 (lines 43–44 report scored-only `11`/`12` without noting combined `71`/`77`; line 60 phrasing `"incomplete identity reconciliation"` not present verbatim in `ab_tests`).

---

## TASK-002: Evidence Foundation Remediation Summary

- **Remediation Commit:** `c5de058edd63a8f5e53acb090bc1154ef1a3b09b` (`c5de058`) on `agent/development`
- **Modified Files:** `code/evidence.py`, `code/data_access.py`, `tests/test_evidence.py`, `docs/dataset-evidence-audit.md`, `.github/workflows/validate-evidence.yml`

### Mapping of `TASK-001` Findings to Fixes & Tests

| `TASK-001` Finding | Remediation Implemented | Regression Coverage in `tests/test_evidence.py` | Status |
|---|---|---|---|
| **#1 (Critical):** `latest_reported_snapshot` overwrote signed reconciliations with operational dashboard exports (`case_164`, `case_323`) | Added `_snapshot_authority_tier` ranking and `authoritative_outcome_snapshots` (`code/evidence.py`) so non-authoritative operational/rolling/placeholder/partial rows never override signed/reconciled snapshots; preserves `["delivery_id", "event", "stage"]`. | `test_operational_export_does_not_override_signed_reconciliation`, `test_case_164_and_case_323_authoritative_snapshots` (verified counts `23` and `13`) | **Fixed & Verified** |
| **#2 (Critical):** `settlement_status` failed on `secondary_reports` (read nonexistent `count`) | Updated `settlement_status` (`code/evidence.py`) to detect `numerator`/`denominator` rows, validate `denominator > 0`, and check `numerator` settlement properly; added `secondary_metric_result`. | `test_secondary_row_with_numerator_denominator_is_confirmed`, `test_case_189_latest_secondary_snapshot_preserves_pending_notice` | **Fixed & Verified** |
| **#3 (High):** `campaign_brief` crashed with `KeyError` due to escaped backticks | Fixed `` f"`{campaign_id}`" `` matching and pre-indexed all briefs in `ChallengeData._load_briefs()` (`code/data_access.py`). | `test_all_30_campaign_briefs_load` (verified all 30 campaigns) | **Fixed & Verified** |
| **#4 (High):** `settlement_status` matched `"final"` in `"final day is incomplete"`, missed `"Signed seven-day reconciliation"`, and emitted non-contract `"available"` | Enforced negative/partial/projected checks *before* positive terms, restricted outputs to `VALID_STATUSES` (`confirmed`, `pending`, `unavailable`, `partial_window`, `projected`), and eliminated `"available"`. | `test_partial_window_beats_final_substring`, `test_all_statuses_strictly_inside_output_contract` (verified across all 4,571 outcome + 2,193 secondary rows) | **Fixed & Verified** |
| **#5 (High):** `RequestContext` dropped `decision_deadline`, `outcome_value_usd`, `incentive_cost_usd`, `question` | Added all four fields to `RequestContext` (`code/data_access.py`) with `_optional_float` and `_required_timestamp` validation, plus `decision_deadline` normalization. | `test_request_context_includes_required_fields`, `test_all_537_requests_respect_as_of_and_accessors` | **Fixed & Verified** |
| **#6 (High):** Missing `ads` metadata and peer delivery (`case_scopes.case_id IS NULL`) accessors | Added `ads_for`, `ad_metadata`, `peer_deliveries_for`, `peer_outcomes_for`, and `peer_secondary_for` (`code/data_access.py`), strictly separated from campaign deliveries. | `test_peer_deliveries_and_ads_metadata_separated` (`case_33`) | **Fixed & Verified** |
| **#7 (High):** Scope/delivery filtering alone allowed `eligible=0`, mixed A/B pooling, unfiltered `event`/`metric`, and unresolved `ad_limits` | Added `eligible_only` filtering on `scopes_for`/`deliveries_for`/`limits_for`/`outcomes_for`/`secondary_for`/`ab_tests_for`, `authoritative_outcomes_for` (`event == success_event`), `latest_secondary_for` (`metric == secondary_metric`), `limits_for(..., active_only=True)`, and `has_ineligible_arm_delivery` flagging on `ab_tests_for`. | `test_ab_tests_flag_ineligible_arm_deliveries` (`ab-test_219`, `596`, `52`, `541`), `test_case_55_confirmed_zero_outcome_vs_pending`, `test_all_537_requests_respect_as_of_and_accessors` | **Fixed & Verified** |
| **#8 (High):** `ratio_metric` conflated pending with `unavailable` and emitted `"available"` | Updated `ratio_metric` (`code/evidence.py`) to accept optional `settles_on`, `request_as_of`, and `measurement_definition`, distinguishing `pending` from `unavailable` and emitting `confirmed` for settled ratios. | `test_zero_denominator_is_not_zero_percent`, `test_zero_numerator_with_positive_denominator_is_real_zero`, `test_ratio_metric_distinguishes_pending_from_unavailable` | **Fixed & Verified** |
| **#9 (High):** Minimal synthetic tests in `tests/test_evidence.py` | Expanded `tests/test_evidence.py` to 19 unit + real-dataset regression tests (compatible with both `unittest` and `pytest`). | Full `tests/test_evidence.py` suite (19 tests) | **Fixed & Verified** |
| **#10 (Medium):** Silent `NaT` date coercion & pre-dedup settlement status | Added `_parse_date_series` raising `ValueError` on malformed non-null dates; added `authoritative_outcomes_for` to resolve snapshots before status checks. | `test_malformed_non_null_date_raises_value_error` | **Fixed & Verified** |
| **#11 (Medium):** `docs/dataset-evidence-audit.md:43-44,60` discrepancies | Clarified scored-only (`11`/`12`) vs combined (`71`/`77`) secondary timing counts and replaced `"incomplete identity reconciliation"` with source-grounded `ab_tests` phrasing. | Verified directly against SQLite tables | **Fixed & Verified** |
| **#12 (Low):** CI coverage limited to `iloc[0]`; `code/__init__.py` stdlib `code` shadowing | Expanded `.github/workflows/validate-evidence.yml` to check all 537 requests, 30 briefs, every accessor, and all status enums; verified `code/__init__.py` causes no collision with `pandas`, `sqlite3`, or `unittest` in local runs (CI `pytest` run pending push). | `.github/workflows/validate-evidence.yml` inline script executed locally | **Fixed / Verified locally** |

### Local Verification Results & Limitations
- **`python -m unittest tests/test_evidence.py -v`:** Passed (`Ran 19 tests in 9.639s`, `OK`).
- **Exact `.github/workflows/validate-evidence.yml` inline Python validation:** Passed (`{'scored': 500, 'sample': 37, 'briefs': 30}`).
- **Environment limitation:** `pytest` is not installed in the local Python 3.11 runtime (`python -m pytest -q` unavailable locally), so the `unittest`-compatible suite was executed via `python -m unittest`. GitHub Actions CI (`ubuntu-latest`, Python 3.12) installs `pytest` and runs `python -m pytest -q` upon push.
- **Unresolved / deferred to allocation phase (outside `TASK-002` scope):** Parsing `ad_limits.reason` prose (indivisible block bookings, per-booking finance contribution for `net_value`, creative/media clearance gates, test pricing/capacity/date math), A/B test confounding judgment, and multimodal `.jpg`/`.mp4` analysis remain for the downstream allocation/reasoning layers.

---

## TASK-003: Deterministic Allocation, Policy, Comparison & Media Manifest Summary

- **Implementation Commit:** `e0511d4069486bdc962a720cb663e45abc4649bb` (`e0511d4`) on `agent/development`
- **Deliverables Implemented:**
  - [`code/data_access.py`](../code/data_access.py): Switched all allocation-facing accessors (`scopes_for`, `deliveries_for`, `limits_for`, `outcomes_for`, `authoritative_outcomes_for`, `secondary_for`, `latest_secondary_for`, `ab_tests_for`, `video_segments_for`) to default `eligible_only=True`, fixed `ab_tests_for` internal scope lookup (`eligible_only=False` for mixed-arm detection), and added `audit_ineligible_deliveries_for`, `audit_ineligible_outcomes_for`, `peer_authoritative_outcomes_for`, and `peer_latest_secondary_for`.
  - [`code/media_index.py`](../code/media_index.py) + [`code/media_manifest.json`](../code/media_manifest.json): Pure-Python deterministic manifest indexing all 88 media assets (`60` JPG, `28` MP4) with SHA-256 content hashes, dimensions, MP4 container duration, ad provenance, and explicit `not_performed_without_vlm` semantic status (no fabricated visual observations).
  - [`code/policies.py`](../code/policies.py): Explicit parsers/evaluators for indivisible placements (`No partial placement`), finance contributions (from `ad_limits.reason` and dated `question` terms, ignoring `"Next-cycle finance revision"`), single-deduction `incentive_cost_usd`, test pricing/capacity/day-zero deadline math, and fail-closed creative clearance gates.
  - [`code/comparisons.py`](../code/comparisons.py): A/B test validity assessment (`valid_isolated`, `valid_full_variant_confounded`, `invalid_contaminated`, `pending_settlement`) blocking causal isolation on multi-element changes (e.g. `case_393`) and contaminated assignments (`case_52`, `596`, `541`, `58`), blocking cross-eligibility pooling (`ab-test_219`, `596`, `52`, `541`), and peer comparability evaluation (`case_33` Meesho `not_comparable`).
  - [`code/allocation.py`](../code/allocation.py): Deterministic allocation engine supporting `cost_per_outcome`, `net_value`, `max_confirmed_outcomes`, multi-delivery `(scope_id, ad_id)` aggregation, 0-1 indivisible block optimization with floor projection (`case_54`, `case_63`, `case_440`), scope + ad cap intersections, and `decision_metrics_json` / `allocations_json` / `unallocated_budget_usd` generation.
  - [`code/validate_samples.py`](../code/validate_samples.py) + [`docs/sample-validation-report.json`](../docs/sample-validation-report.json) + [`docs/sample-validation-report.md`](../docs/sample-validation-report.md): Field-by-field validator across all 37 `sample_output.csv` plans (**37/37 passed**, 0 allocation mismatches, 0 decision-metric mismatches).
  - [`tests/test_evidence.py`](../tests/test_evidence.py), [`tests/test_allocation_policies.py`](../tests/test_allocation_policies.py), and [`.github/workflows/validate-evidence.yml`](../.github/workflows/validate-evidence.yml).

### Verification Results & Remaining Limitations
- **`python -m unittest discover -s tests -v`:** Passed (`Ran 28 tests in 24.296s`, `OK`).
- **`python -m code.validate_samples`:** Passed (`Sample validation: 37/37 passed`).
- **CI inline validation script (all 500 scored + 37 sample + 30 briefs + 88 media assets):** Passed (`{'scored': 500, 'sample_passed': 37, 'briefs': 30}`, 0 budget reconciliation errors).
- **Environment & Scope Limitations:**
  - `pytest` is not installed in the local Python 3.11 environment (`unittest` ran all 28 tests locally; CI installs and runs `pytest` on push).
  - `ffmpeg`/`ffprobe` are unavailable locally; MP4 duration/dimensions are extracted deterministically from ISO BMFF `mvhd`/`tkhd` atoms.
  - Creative clearance gates requiring semantic visual/UI inspection (e.g., top 76% storefront crop/address, price + 4-line qualifier legibility, tilted dresser/open drawers, in-video pickup-time selector) deliberately return `status="unknown"` and fail closed until VLM/frame inspection is implemented in `TASK-004`.
  - `code/main.py` (500-row `output.csv`), LLM/VLM rationale/creative generation, `code/evaluation/main.py`, `evaluation/evaluation.md`, `evaluation/usage_report.md`, and packaging remain deferred to `TASK-004`.

---

## TASK-003.1: Allocation Hardening, Validation Coverage & Comparison Safety Summary

- **Hardening Commit:** `93bdce288889d7d97546a56d32b3798a3603f128` (`93bdce2`) on `agent/development`
- **Modified Files:** `code/allocation.py`, `code/comparisons.py`, `code/validate_samples.py`, `docs/sample-validation-report.json`, `docs/sample-validation-report.md`, `tests/test_allocation_policies.py`, `.github/workflows/validate-evidence.yml`

### Mapping of `TASK-003.1` Requirements to Fixes & Tests

1. **Effective Spend Ceilings & Mixed-Path Indivisible Enforcement (`code/allocation.py`):**
   - Added `_derive_effective_ad_cap` combining `max_spend_usd` and `remaining_capacity` (zero capacity -> `0.0`; positive capacity * observed unit cost -> `capacity_spend_cap_usd`), taking the strictest applicable ceiling (`effective_ad_cap_usd`).
   - Added `_indivisible_fits` enforcing `block_price_usd <= effective_ad_cap_usd`, `scope_cap_usd`, and remaining budget in divisible, indivisible-only, and mixed divisible/indivisible branches.
   - Regression coverage (`tests/test_allocation_policies.py`): verified all 17 `remaining_capacity == 0` rows block funding, positive `ad-limit_01` (`remaining_capacity=12`, `max_spend_usd=55.0`) in `case_01` derives `108.0` / `55.0`, synthetic tighter `remaining_capacity=4` binds at `$36`, mixed divisible/indivisible rejects `$131 > $100` cap, and all 537 requests respect every effective ceiling.

2. **Transparent Deterministic-Field Sample Validation (`code/validate_samples.py`, `docs/sample-validation-report.*`):**
   - Expanded checks across all 37 `sample_output.csv` plans to validate `allocations_json`, `unallocated_budget_usd`, budget conservation, cap compliance, all 270 `decision_metrics_json` rows (including `spend_usd`/`qualifying_outcomes` where present), `comparisons_json` (analyzed `comparison_id` & `arms`, proposed structural fields, test budget math), `creative_recommendations_json` (`ad_variant_id` existence + `video_segment_metrics` timestamp ranges), `evidence_refs_json` (`source_id` availability across all 752 citations), and `case_33` peer mismatch.
   - Explicitly classified generative/VLM prose fields (`DEFERRED_TO_TASK_004`: `proposed_change`, `reason`, visual references, `finding` prose, `detail` prose, `rationale`) as deferred rather than claiming full generative parity.

3. **Fail-Closed A/B Assignment Validity & All-98 Scan (`code/comparisons.py`):**
   - Removed the fail-open `else: valid_isolated` fallback; `valid_isolated` now strictly requires verified assignment integrity (`assignment_verified == True`) alongside settled outcomes and non-confounding. Unknown assignment text classifies as `inconclusive_unverified_assignment` (`can_claim_isolated_lift=False`, `can_pool_arms=False`).
   - Added contamination markers (`"automatic audience expansion"`, `"never used the"`, `"paced to"`, `"replenished"`) and verified deduplication markers (`"passed deduplication"`, `"no replacements joined"`).
   - **All-98 A/B comparison scan:** `98` unique comparisons scanned: `valid_isolated: 65`, `valid_full_variant_confounded: 17`, `pending_settlement: 11`, `invalid_contaminated: 5` (`ab-test_52`, `ab-test_58`, `ab-test_219`, `ab-test_541`, `ab-test_596`), `inconclusive_unverified_assignment: 0` on real DB (tested synthetically as well). Specifically verified `ab-test_161` -> `valid_isolated` (`assignment_verified=True`) and `ab-test_219` -> `invalid_contaminated` (`assignment_verified=False`, `can_pool_arms=False`).

4. **5-Dimension Peer Comparability (`code/comparisons.py`):**
   - `PeerBenchmarkAssessment` now evaluates explicit `dimension_checks` across `objective`, `audience`, `measurement_window`, `attribution`, and `incentive` (`match` / `mismatch` / `bounded_difference` / `unknown`), failing closed to `not_comparable` whenever any material dimension differs or is unknown (`case_33` Meesho + missing-metadata regression tests).

### Verification Commands & Results
- **`python -m code.validate_samples`:** Passed (`Sample validation (deterministic fields): 37/37 passed`).
- **`python -m unittest discover -s tests -v`:** Passed (`Ran 30 tests in 40.181s`, `OK`).
- **CI inline Python script:** Passed (`{'scored': 500, 'sample_passed': 37, 'briefs': 30, 'ab_scanned': 98}`).
- **Environment & residual notes:** `pytest` is not installed locally (`unittest` ran all 30 tests locally; CI runs `pytest -q` on push). Generative fields in `DEFERRED_TO_TASK_004` and semantic VLM creative checks (`status="unknown"` fail-closed) remain deferred to `TASK-004`.

---

## TASK-004: Multimodal Creative Analysis, End-to-End Pipeline, Evaluation & Packaging Summary

- **Deliverables Implemented & Verified:**
  - [`code/media_observations.json`](../code/media_observations.json) + [`code/media_index.py`](../code/media_index.py): Recorded genuine SHA-256-verified multimodal `read_file` inspection findings across all 32 creative-gated assets (17 images, 15 videos with millisecond segment boundaries), added `load_media_observations`, and enforced SHA-256 checksum matching against `code/media_manifest.json`.
  - [`code/policies.py`](../code/policies.py) & [`code/allocation.py`](../code/allocation.py): Wired `_lookup_visual_feature` and declarative `_VISUAL_CLEARANCE_RULES` into `evaluate_creative_clearance`, resolving 34/38 creative-gated scored requests deterministically (`pass`/`fail`), failing closed on uncropped Amul storefront photos (`case_52`, `case_457`: bottom ~24% shows non-Nashik Sambhajinagar address), and failing closed (`status="unknown"`, `missing_capability="interactive_ui_functionality_unverifiable_from_video"`) on live interactive pickup-time UI selector requests (`case_236` `ad_13`, `case_394` `ad_193`) because non-interactive video playback cannot prove live UI interactivity.
  - [`code/reasoning.py`](../code/reasoning.py): Generates grounded `creative_recommendations_json`, `comparisons_json` (analyzed AB tests preserving `assignment_method` caveats + confounders/contamination + proposed test designs with pricing/capacity/deadline math), `evidence_refs_json` (all cutoff-safe `source_id`s, distinguishing `remaining_capacity` proxy spend ceiling assumptions from direct `max_spend_usd`, keeping peer deliveries separated), and concise `rationale`. Fixed multi-snapshot peer `set_index` bug discovered on all 168 peer-benchmark cases (`peer_authoritative_outcomes_for` / `peer_latest_secondary_for`).
  - [`code/main.py`](../code/main.py), [`code/requirements.txt`](../code/requirements.txt), [`code/README.md`](../code/README.md): Generates UTF-8 LF `output.csv` with exact 8-column header and compact single-line JSON arrays across all 500 scored requests plus structured per-case execution traces in `code/evaluation/scored_traces.jsonl`. Supports both `python -m code.main` and standalone extracted execution (`python main.py --root ...`).
  - [`code/evaluation/main.py`](../code/evaluation/main.py), [`code/evaluation/evaluation.md`](../code/evaluation/evaluation.md), [`code/evaluation/usage_report.md`](../code/evaluation/usage_report.md): Independently audits all 500 `output.csv` rows and trace files across format, JSON types (`null` vs numeric `0` confirmed zero counts), budget conservation, eligibility, spend ceilings, `as_of` cutoff citations, AB/peer caveats, creative clearance, and video timestamps. Verified **500/500 passed** (including **2 fail-closed caveats**: `case_236`, `case_394`), **0 failed**, `global_issues=[]`. Documented exact `0` runtime external LLM calls / `$0.0000` runtime cost plus pre-run IDE `read_file` visual inspection provenance without fabricating token telemetry.
  - [`tests/test_end_to_end_pipeline.py`](../tests/test_end_to_end_pipeline.py) & [`.github/workflows/validate-evidence.yml`](../.github/workflows/validate-evidence.yml): Added end-to-end sample CSV/trace verification, verified creative gate + tampered-hash fail-closed tests, confirmed-zero vs pending-null serialization tests, and isolated evaluator tamper detection.

### Local Verification & Packaging Results
- **`python -m code.main`:** Passed (`Generated 500 rows -> output.csv`, `500` JSONL traces in `code/evaluation/scored_traces.jsonl`).
- **`python -m code.evaluation.main`:** Passed (`Evaluation complete: 500/500 passed (2 fail-closed caveats), 0 failed, global_issues=[]`).
- **`python -m code.validate_samples`:** Passed (`Sample validation (deterministic fields): 37/37 passed`).
- **`python -m unittest discover -s tests -v`:** Passed (`Ran 33 tests in 158.156s`, `OK`; `pytest` not installed locally — CI installs & runs `pytest -q`).
- **Packages generated locally (excluded from git commit per `SUBMISSION.md` / `AGENTS.md`):**
  - `output.csv` (500 unique scored `case_id`s, LF, UTF-8 without BOM, exact 8-column header).
  - `code.zip` (`19` files, clean ZIP `testzip=None`, extracted cleanly to temp dir and verified `python main.py --root ... --sample` exit `0`).
  - `chat_transcript.zip` (`log.txt` + `agent-trace.zip` at root; genuine Antigravity `transcript.jsonl` scanned for secrets with `0` hits).

### Unresolved Limitations (Transparently Documented)
- `case_236` (`ad_13`) and `case_394` (`ad_193`) fail closed (`status="unknown"`, `$0` allocated) because live interactive UI selector functionality cannot be verified from MP4 video frames alone.
- `case_52` and `case_457` allocate `$0` because the uncropped storefront image displays a non-Nashik (Sambhajinagar) store address in the bottom ~24%; deployment requires cropping to the top 76%.
- Positive `remaining_capacity` ceilings (`ad-limit_01`) continue to rely on observed unit CPO proxy conversion (`capacity_spend_cap_usd`), explicitly labeled in `evidence_refs_json` and `rationale`.
- `pytest` and `ffmpeg` are absent from the local Windows Python 3.11 environment; CI runs `python -m pytest -q` on Ubuntu Linux / Python 3.12.

---

## TASK-005: Claude Independent Audit Reproduction & Remediation Summary

- **Baseline Commit Audited:** `1468844dc249f8ea5460fae454b360285b90511a` (`agent/development`)
- **Phase 1 Independent Reproduction against SQLite & Media Assets:**
  - **C1 (Critical):** **Confirmed** on real DB & `output.csv`. `case_101` (funded `ad_101` two matcha cups instead of `ad_102` single Da Hong Pao cup), `case_103` (funded `ad_54` ownership card instead of `ad_55` provider/model + `Request a demo`), `case_614` (spilled `$19` onto `ad_23` animated Santa instead of capping at `ad_21` `$116` live postal booth), and `case_188` (funded `ad_33` 8-card gallery instead of `ad_34` single in-hand dark-red image); `case_162` & `case_303` had passed only by lexicographic `ad_id`. Also confirmed `case_639` request-level locked uncropped Amul storefront (`ad_limits` empty) had allocated `$150` erroneously.
  - **H1 (High):** **Confirmed**. `case_64` funded `ad_131` (`7.84%`) over tied `ad_132` (`6.35%`); `case_132` funded `ad_09` (`4.17%`) over tied `ad_11` (`2.94%`).
  - **H2 (High):** **Confirmed**. `11` A/B tests with CTA changes (`ab-test_127`, `246`, `249`, `376`, `379`, `394`, `536`, `612`, `641`) or edition+destination changes (`ab-test_241`, `579`) were mislabeled `valid_isolated`; naive substring contamination lacked negation handling (`no overlapping...`); single-arm fallback (`<2` eligible arms) lacked explicit `inconclusive_insufficient_arms`; `case_scopes.language` vs `ads.ad_copy` audit was absent.
  - **H3 (High):** **Confirmed**. `code/evaluation/main.py` imported production `plan_request` / `evaluate_candidates` circularly, compared `ad_id` against `peer_delivs` (`delivery_id`s), checked missing traces after verdict calculation, allowed `NaN`/`Infinity` in `json.loads`, and lacked raw SQLite recomputation checks.
  - **Bonus Defect Caught by New Independent H3 Evaluator (`case_63`):** `code/evidence.py::_PARTIAL_WINDOW_TERMS` matched `"incomplete"` inside `"Exclusions include duplicate line event, incomplete port..."` on `outcome-report_1682` (`count=48`), causing the cumulative un-deduplicated snapshot (`outcome-report_1679`, `count=88`) to win!
  - **H4, M1, M2, M7–M12, Low:** **Confirmed** (`market`/`status`/`outcome_event`/`metric_name`/`reporting_date` missing columns emitting literal `None`; aggregate spend repeated on multi-delivery `case_58`; `video_segment_metrics` real columns `playbacks_at_start`/`playbacks_at_end`/`cta_clicks` ignored; generic copy/test templates; missing `"what would change"` trigger; `requirements.txt` `pandas<3.0` untested in CI; `usage_report.md` omitting Gemini/Antigravity attribution; peer `\bdeal\b` regex hitting `"ideal"`; `$1,200` commas & Dec->Jan year wrap). Note on **M4** (`unavailable` vs `pending`): no real scored delivery had 0 outcome rows by `as_of`; **M3**: `1` real delivery (`delivery_211`) had multi-secondary rows, both pending.

### Remediations Implemented
- [`code/media_observations.json`](../code/media_observations.json): Inspected and SHA-256 locked all 8 DailyObjects gallery frames (`-01.jpg`..`-08.jpg`, total `40` verified assets) plus added `provider_model_dimensions` (Ramp) and `live_postal_booth_presenter_and_board` (Cadbury USPS).
- [`code/policies.py`](../code/policies.py) & [`code/media_index.py`](../code/media_index.py): Added creative rules for Chagee single-serve, Ramp provider/model + CTA, Cadbury live postal booth, Renault consideration Learn More + route copy, DailyObjects single in-hand vs swipe gallery, multi-image gallery validation, `evaluate_request_question_creative_gate` (`case_639`), `parse_question_adjudication_bounds` (`case_642` `0..2% <= 2%` -> `ad_191` vs `case_643` `1..3% > 2%` -> `ad_107`), benign operational allowlist + fail-closed `classify_limit_reason` (`0/792` unrecognised `ad_limits` rows), live SHA-256 manifest verification, comma-safe block pricing, and Dec->Jan deadline rollover.
- [`code/allocation.py`](../code/allocation.py) & [`code/evidence.py`](../code/evidence.py): Added documented deterministic H1 tie-break (`primary efficiency -> comparable settled secondary margin -> valid_isolated A/B winner -> clearances & scope-language alignment -> outcome count -> scope/ad`), wired question creative locks & cohort worst-case bounds, and tightened `_PARTIAL_WINDOW_TERMS` in `evidence.py` so `"incomplete port"` in exclusion rules never overrides signed reviews (`case_63`: `48`).
- [`code/comparisons.py`](../code/comparisons.py): Added negation-aware `_has_affirmative_pattern`, `<2` eligible arms gate (`inconclusive_insufficient_arms`), structural CTA-difference detection (`len(arm_ctas) > 1`), `"edition and destination"` confounding, explicit `scope_language` vs `copy_language` caveats, concise `_concise_summary_list` (`M12`), and word-boundary `\bdeal\b` peer regex (`M11`). All `98` A/B comparisons now scan as `54 valid_isolated`, `28 valid_full_variant_confounded`, `11 pending_settlement`, `5 invalid_contaminated`.
- [`code/reasoning.py`](../code/reasoning.py): Fixed all SQLite column names (`M1`, `0` literal `None` strings across 500 cases), reported exact per-delivery spend (`M2`), computed real video-segment drop-off % to pick the highest-leverage segment, cited which A/B arm met/missed `secondary_limit_pct`, removed `"single isolated creative variable"` boilerplate, emitted `ad_variant_id: null` brief on `case_122`, and added explicit `"What would change this decision:"` triggers (`H4`).
- [`code/evaluation/main.py`](../code/evaluation/main.py): Replaced circular imports with an independent raw-SQLite evaluator auditing JSON strictness (`NaN`/`Infinity` rejected), cutoff-safe recomputation, `ads.ad_source == 'campaign'`, creative restriction coverage, individual delivery spend, trace completeness before verdicts, dynamic trace telemetry, and transparent `Google Antigravity / Gemini` attribution (`M8`).
- [`.github/workflows/validate-evidence.yml`](../.github/workflows/validate-evidence.yml), [`code/README.md`](../code/README.md), [`tests/__init__.py`](../tests/__init__.py), [`tests/test_claude_audit_regressions.py`](../tests/test_claude_audit_regressions.py): Added Python `3.11`/`3.12` x `pandas>=2.0,<3.0` / `>=3.0,<4.0` CI matrix + `code.zip` extract-and-run job (`M7`) + regression tests covering every finding.

### Phase 8 Local Verification Results
- **`python -m code.main`:** `Generated 500 rows -> output.csv` (`500` traces).
- **`python -m code.evaluation.main` (Independent SQLite Evaluator):** `500/500 passed` (`2` fail-closed caveats on `case_236` & `case_394`, `0` failed, `global_issues=[]`).
- **`python -m code.validate_samples`:** `37/37 passed`.
- **`python -m unittest discover -s tests -v`:** `Ran 41 tests in 84.376s — OK`.

### Open Issues Preserved Transparently
- **`case_236` (`ad_13`) & `case_394` (`ad_193`):** Interactive pickup selector stays `unknown` (`$0` funded) because video frames alone cannot establish live interactive widget functionality.
- **`case_52`, `case_457`, & `case_639`:** Storefront ads fail uncropped clearance (`$0` funded) because uncropped asset displays Sambhajinagar in the bottom ~24%.
- **`capacity_spend_cap_usd` (`ad-limit_01`):** Positive `remaining_capacity=12` remains a unit-cost CPO proxy, explicitly labeled as an assumption.
- **Development-time VLM tokens:** Provider (`Google Antigravity / Gemini`) is explicitly recorded, while itemized IDE per-asset token billing remains `Unavailable` / `Unmetered`.

# Tasks for Gemini

This file is the shared task queue for the independent senior technical reviewer and implementation agent (Gemini). ChatGPT assigns sequential tasks here.

## TASK-001: Independent review of evidence-access foundation

- **Status:** completed
- **Result:** 2 Critical, 7 High, 2 Medium, 1 Low findings documented in `.agent-bridge/GEMINI_REVIEW.md`.
- **Review commits:** `6e896c7`, `df41fe4381d78db5e311d9c714e3d30d9504f8ba`.

## TASK-002: Remediate evidence foundation and add regression coverage

- **Status:** assigned
- **Assigned by:** ChatGPT
- **Target branch:** `agent/development`
- **Base:** Always pull the latest `origin/agent/development` before starting. Preserve all existing commits; do not force-push.
- **Objective:** Fix the verified TASK-001 defects in the evidence-access foundation, add regression tests using the real challenge dataset, and leave the branch in a state safe for the allocation engine to build on.

### Required implementation

1. **Authoritative outcome snapshots**
   - Replace blind `keep="last"` selection with explicit semantic precedence.
   - Prefer the latest qualifying signed/reconciled outcome snapshot available by the request's `as_of`.
   - Do not let operational dashboard exports, rolling windows, partial/incomplete exports, provisional rows, or display-only counts override signed reconciliations.
   - Preserve distinct delivery, success event, and stage dimensions. Do not sum cumulative snapshots.
   - Reproduce and test `case_164` / `delivery_923` and `case_323` / `delivery_1061`; the expected authoritative counts are 23 and 13 respectively, not the operational export count 27.

2. **Metric status contract**
   - Read `dataset/output_json.md` and implement only its allowed statuses: `confirmed`, `pending`, `unavailable`, `partial_window`, `projected`.
   - Never emit `available`.
   - Correctly support outcome rows with `count` and secondary rows with `numerator` / `denominator`.
   - Check negative/partial/provisional/rolling/incomplete language before positive signed/final/reconciled indicators. Avoid naive substring matching such as matching “final” inside “final day is incomplete”.
   - Distinguish missing values, measured zero, zero denominator, future settlement, partial windows, and settled reports. A genuine zero count with a valid settled report is confirmed; missing values are not zero.
   - Make ratio status explicit and compatible with the output contract. Preserve numerator/denominator aggregation semantics.

3. **Request context and data access**
   - Add request fields `decision_deadline`, `outcome_value_usd`, `incentive_cost_usd`, and `question`, handling nulls safely and normalizing dates.
   - Fix campaign brief lookup and test all 30 campaign IDs.
   - Add accessors for ad metadata (`ad_copy`, `cta`, `media_path`, `ad_source`, `brand`) and peer deliveries where `case_scopes.case_id IS NULL`; scope peer records to the request campaign and cutoff.
   - Exclude ineligible scopes (`eligible=0`) from allocation evidence. Treat null eligibility as not eligible unless the brief explicitly defines otherwise.
   - Filter outcome evidence to the request's `success_event`; filter secondary evidence to `secondary_metric`.
   - Prevent A/B test arm pooling across ineligible or unrelated scopes/deliveries. Preserve assignment and contamination caveats for later validity assessment.
   - Resolve ad-limit snapshots using both `effective_on` and `reported_on` cutoffs, retaining dated history and structured fields. Do not parse numeric capacity from free-text `reason`; expose the reason for explicit policy handling.

4. **Date and population correctness**
   - Do not silently coerce malformed non-null dates to `NaT`; report invalid source rows/columns clearly.
   - Preserve inclusive `as_of` boundaries and avoid future evidence leakage.
   - Keep peer data separate from campaign delivery data so peer outcomes cannot be treated as campaign spend/performance.
   - Do not discard records before applying the request-specific cutoff and semantic selection.

5. **Audit and CI**
   - Correct `docs/dataset-evidence-audit.md`: explicitly distinguish scored-only 11/12 secondary timing counts from combined 71/77 counts; replace the unsupported phrase “incomplete identity reconciliation” with source-grounded wording.
   - Expand `.github/workflows/validate-evidence.yml` to exercise all 500 scored + 37 sample requests, all 30 briefs, and every accessor. Keep CI runtime reasonable.
   - Add regression tests for every reproducible TASK-001 finding, including real-data cases and synthetic edge cases. Install/use pytest in the workflow and run the full suite.
   - Avoid introducing unnecessary dependency or package-name collisions; if retaining `code/__init__.py`, verify it causes no runtime/import problems in the actual project environment.

### Execution and deliverables

- You MAY modify production code, tests, docs, and CI files required for this task.
- Run the full test suite and dataset validation locally. Do not report a test as passed unless the command actually ran successfully.
- Record exact commands, environment, counts, and results.
- Update `.agent-bridge/GEMINI_REVIEW.md` with a TASK-002 remediation section mapping each finding to code/tests and any remaining limitations.
- Update `.agent-bridge/STATUS.md` with changed files, test results, and commit SHA.
- Append an accurate entry to `log.txt` describing the task, actions, and test results. Do not fabricate coding-agent traces or claim tool sessions that did not occur.
- Commit and push all changes to `origin/agent/development`. Do not modify `main`, do not force-push, and do not submit to HackerRank.
- After pushing, report the commit SHA, changed files, exact test commands/results, and any unresolved findings.

### Acceptance criteria

- All 12 TASK-001 findings are either fixed with regression coverage or explicitly documented as not safely resolvable in this task.
- The two critical reproductions return the authoritative signed values (23 and 13).
- No helper emits a status outside the five-value output contract.
- All 537 requests pass as-of/population smoke checks and all 30 campaign briefs resolve.
- Full tests and CI pass.

## Active Tasks

- TASK-002: Remediate evidence foundation and add regression coverage (assigned).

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


## TASK-003: Build deterministic allocation, policy, and comparison engine

- **Status:** assigned
- **Assigned by:** ChatGPT
- **Owner:** Gemini implementation agent
- **Target branch:** `agent/development`
- **Base:** Pull the latest `origin/agent/development` before starting. Preserve all existing commits; no force-push.
- **Objective:** Implement the deterministic, evidence-grounded allocation/policy/comparison layer on top of TASK-002. Validate it against every one of the 37 reference plans in `sample_output.csv` (locate and confirm the exact repository path/schema first). Do not build the end-to-end LLM/VLM generation or 500-row submission pipeline in this task.

### A. Evidence eligibility and safe defaults

1. Change allocation-facing accessors in `code/data_access.py` to default to `eligible_only=True`, including deliveries, limits, authoritative outcomes, secondary metrics, A/B evidence, and any new allocation-facing peer/evidence accessor.
2. Retain explicit `eligible_only=False` opt-outs for audit, explanation, historical benchmark, and diagnostic paths. Document the opt-out and use it deliberately for cases where excluded evidence is required (including `case_02`, `case_15`, and the 42 funnel-only historical benchmark cases).
3. Add tests proving ineligible and null-eligibility scopes cannot enter allocation evidence through default calls, while explicit audit opt-outs preserve visibility. Do not silently change the meaning of peer populations.

### B. Allocation engine and objective semantics

1. Implement a deterministic allocation engine with explicit, testable interfaces (suggested modules: `code/allocation.py`, `code/policies.py`, `code/comparisons.py`; adapt as needed).
2. Support all objectives independently:
   - `cost_per_outcome`: optimize spend against positive, confirmed, settled qualifying outcomes only; never treat clicks/funnel events or pending counts as completed outcomes.
   - `net_value`: use request/brief outcome value, signed per-booking finance contributions when request `outcome_value_usd` is blank, and subtract spend plus applicable incentive cost exactly once.
   - `max_confirmed_outcomes`: optimize confirmed qualifying outcomes subject to all hard limits; do not optimize clicks.
3. Respect request budget, decision deadline, campaign/brief constraints, eligibility, evidence cutoffs, scope/ad limits, and all output metric statuses. Unallocated budget is valid and preferred over unsupported or infeasible spend.
4. Aggregate spend and outcomes across valid deliveries sharing the same `(scope_id, ad_id)` before computing performance; do not double-count cumulative snapshots or combine unrelated scopes. Add regression tests for the 10 scored multi-delivery pairs.

### C. Exact `ad_limits.reason` policy interpretation

Implement explicit, explainable parsers/rules for the actual reason text. Do not infer structured numeric capacity from arbitrary prose when a structured column exists. Cover at minimum:

1. **Indivisible placements:** `No partial placement` means all-or-nothing booking. For the verified $131 placement, allocate exactly $131 or $0; never a partial amount.
2. **Finance contribution / net value:** Extract signed per-booking contribution terms when request-level `outcome_value_usd` is blank (16 scored net-value cases). Ignore unapproved/future terms such as `Next-cycle finance revision`. Apply `incentive_cost_usd` for the 10 relevant scored cases exactly once, with explicit tests for sign and double deduction.
3. **Test pricing, capacity, and timing:** Calculate exact `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, and `fits_deadline`. Deadline math must use day zero + full delivery days + full review days; test boundary and insufficient-day cases.
4. **Creative/media clearance gates:** Represent each applicable gate as a named, machine-testable policy with evidence and pass/fail/unknown state. Include the source-grounded cases: top 76% photo crop / excluded address; price plus four-line qualifier legibility; tilted dresser and open drawers; video slot played for `<= 4s`; and working pickup-time selector. Unknown clearance must not be treated as pass. Preserve evidence references for every decision.

### D. A/B test validity and peer comparisons

1. Add explicit A/B validity assessment. Inspect `assignment_method`, `changed_element`, and caveat text. Block causal-lift claims for repeat shoppers, unlinked retry rosters, overlapping households, post-flight roster reconciliation, and other documented contamination. Treat multi-element changes as confounded; the known 58 of 96 scored tests with multi-element `changed_element` must not be reported as isolated single-variable lift. Verified mutually exclusive assignment may support stronger claims only when all other validity checks pass.
2. Keep cross-eligibility arm pooling blocked (including `ab-test_219`, `596`, `52`, `541`). Do not pool unrelated scopes or deliveries.
3. Resolve peer evidence against the request's `success_event` and `secondary_metric`, with as-of and semantic snapshot rules. Keep peer data separate from campaign spend/performance.
4. Block direct peer benchmarking when objectives, audiences, measurement windows, attribution definitions, or bundled incentives materially differ. Explicitly handle the Meesho `case_33` mismatch. Return a reasoned comparability state (comparable / qualified / not_comparable), not an unsupported numeric ranking.

### E. Media asset indexing and reproducibility

1. Inventory all 88 assets (60 JPG, 28 MP4) and build a deterministic, reusable asset manifest/cache keyed by stable relative path plus content hash. Avoid repeated full-media processing per request.
2. Define a reproducible media-evidence record for relevant visible facts, crop/legibility checks, video duration/slot checks, selector/functionality checks, and provenance. Keep visual observations separate from performance evidence; appearance alone is not proof of conversion.
3. Apply the manifest/evidence to the named creative clearance gates above. If a gate requires actual visual or interaction inspection that cannot be performed in the current environment, mark it unknown and document the exact missing capability; do not fabricate observations or mark it passed. Keep any VLM/LLM-driven end-to-end generation for TASK-004.

### F. Reference-plan validation and tests

1. Validate against **all 37 plans in `sample_output.csv`**. Compare allocation amounts, `unallocated_budget_usd`, `decision_metrics_json` values and statuses, and relevant policy/creative/comparison decisions. Do not just assert row counts.
2. Include exact boundary tests for `>=` and `<=` rules (especially `case_25`) and efficiency-ordered multi-scope booking (especially `case_12`).
3. Add tests for every policy above, multi-delivery aggregation, A/B validity, peer comparability, media cache determinism, and unknown clearance behavior.
4. Produce a machine-readable and human-readable sample validation report listing every case, expected vs actual fields, pass/fail, and explained deviations. If any reference output appears ambiguous or inconsistent with source evidence, document it; do not silently force a match.
5. Run full existing tests plus the new suite and the all-37 reference validation. Record exact commands, environment, and results. CI must run these checks.

### G. Scope boundary and prohibited actions

- In scope: deterministic allocation/policy/comparison engine, evidence accessor default safety, media manifest/evidence cache, tests, sample-plan validator/reports, relevant docs and CI.
- Explicitly out of scope for TASK-003: `code/main.py` end-to-end 500-row runner, LLM/VLM orchestration/generation, `code/evaluation/main.py`, `evaluation/evaluation.md`, `evaluation/usage_report.md`, final `output.csv`, `code.zip`, and `chat_transcript.zip`. These belong to TASK-004 unless ChatGPT explicitly reassigns them.
- Do not submit to HackerRank, modify `main`, force-push, fabricate coding traces, or claim unperformed media inspection.
- Update `.agent-bridge/GEMINI_REVIEW.md` with TASK-003 findings/limitations; update `.agent-bridge/STATUS.md`; append an accurate `log.txt` entry. Do not edit `.agent-bridge/CHATGPT_ANALYSIS.md`.
- Commit and push to `origin/agent/development`. Report commit SHA, changed files, test commands/results, sample-plan validation summary, and unresolved limitations.

### Acceptance criteria

- Allocation-facing evidence defaults to eligible-only; explicit audit opt-outs are tested.
- All three objective functions and hard constraints have deterministic regression coverage.
- All listed reason-text policies are represented, tested, and fail closed on unknown policy/clearance.
- A/B and peer claims are appropriately qualified or blocked.
- All 37 sample plans are validated field-by-field with deviations explained.
- Media manifest is deterministic and no unsupported visual claims are made.
- Full tests and CI pass.

## Active Tasks

- TASK-003: Build deterministic allocation, policy, and comparison engine (assigned).

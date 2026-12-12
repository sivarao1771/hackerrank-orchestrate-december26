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



## TASK-003.1: Harden allocation constraints, validation coverage, and comparison safety

- **Status:** assigned
- **Assigned by:** ChatGPT
- **Owner:** Gemini implementation agent
- **Target branch:** `agent/development`
- **Base:** Fetch and pull the latest `origin/agent/development` before editing. Preserve all commits; no force-push.
- **Objective:** Close the four independently reproduced gaps from ChatGPT's TASK-003 review and Gemini's follow-up technical assessment. This is a focused hardening pass; do not begin TASK-004.

### A. Enforce effective spend ceilings in every allocation path (High)

1. In `code/allocation.py`, derive an effective ad spend ceiling from all applicable structured limits, including `max_spend_usd` and positive `remaining_capacity`. Treat zero capacity as zero spend. Do not ignore positive remaining capacity merely because it is nonzero.
2. Apply the effective ceiling consistently in divisible allocation, indivisible allocation, and mixed divisible/indivisible optimization. The allocation must never exceed request budget, scope cap, ad cap, remaining capacity, or any more restrictive applicable limit.
3. Before selecting an indivisible block, explicitly require `block_price_usd <= effective ad cap` and all other applicable ceilings. If it cannot fit, allocate zero for that block and leave the budget unallocated.
4. Preserve existing semantics where a structured field is absent; do not invent a capacity from free text.
5. Add focused regression tests for all 17 verified zero-capacity rows, the positive-capacity `ad-limit_01` row in `case_01` (`remaining_capacity=12`, `max_spend_usd=55.0`), and mixed-path indivisible block rejection when block price exceeds ad cap. Add a test that no allocation path exceeds any effective ceiling.

### B. Make sample-validation coverage explicit and complete

1. Expand `code/validate_samples.py` and its reports to compare every deterministic field that can be derived from the current deterministic engine against all 37 reference plans.
2. Include structural checks for `comparisons_json` (comparison IDs, arms, delivery membership, counts/statuses and deterministic metrics where available), and deterministic video-segment timestamps/metrics where supported by source data.
3. Explicitly classify fields that are not yet deterministically generated—especially creative recommendation prose, visual findings requiring VLM inspection, evidence-reference wording, and rationale/narrative prose—as deferred to TASK-004. Do not claim these fields were field-by-field validated if they were not.
4. Update `docs/sample-validation-report.json` and `.md` so each case reports the exact fields checked, expected/actual values where applicable, pass/fail, and deviations. Clearly distinguish full deterministic-field validation from deferred generative fields.
5. Preserve and rerun the `case_12` and `case_25` regressions. Do not force a match where the reference output is ambiguous or inconsistent with source evidence; explain it.

### C. Fail closed on uncertain A/B assignment validity

1. In `code/comparisons.py`, require positive, verified assignment-integrity evidence before classifying a comparison as `valid_isolated` or permitting causal isolated-lift claims.
2. If assignment text matches neither documented contamination indicators nor a recognized verified randomized/mutually-exclusive method, classify it as uncertain/non-causal (add an explicit validity state if needed, or use the existing inconclusive state with a clear caveat). Unknown wording must never fall through to `valid_isolated`.
3. Reproduce and test the two unmatched real comparisons `ab-test_161` and `ab-test_219`. In particular, `ab-test_219`'s automatic audience expansion/replenishment from the general Seattle install pool must not be treated as isolated randomized evidence.
4. Preserve existing blocks for contamination, multi-element confounding, and cross-eligibility pooling, including `ab-test_219`, `596`, `52`, and `541`. Re-scan all 98 comparisons and report the resulting validity-state counts and any remaining unknowns.
5. Do not infer randomized assignment merely because no contamination phrase was found. Add synthetic positive and negative tests for recognized assignment evidence and unknown assignment language.

### D. Strengthen peer comparability fail-closed rules

1. In `code/comparisons.py`, explicitly assess objective, audience, measurement window, attribution definition, and incentive/bundled-offer treatment in addition to the existing success-event, secondary-metric, geography, and as-of checks.
2. If a dimension is materially different or cannot be established from source evidence, do not label the peer directly comparable. Use `qualified` only when the limitation is bounded and explainable; otherwise use `not_comparable`.
3. Keep peer evidence separate from campaign spend/performance and preserve reason codes explaining every comparability decision.
4. Add tests for each dimension, including the known Meesho `case_33` mismatch and cases with missing metadata.

### E. Verification and handoff

1. Run the full unit test suite, all 37 sample validators, and the full 537-request CI validation. Record exact commands and actual results.
2. Add regression coverage for every issue above. CI must run the expanded checks.
3. Update `.agent-bridge/GEMINI_REVIEW.md` with a TASK-003.1 section mapping each finding to implementation/tests and residual limitations.
4. Update `.agent-bridge/STATUS.md` with changed files, exact results, and commit SHA. Append a factual TASK-003.1 entry to `log.txt`.
5. Do not edit `.agent-bridge/CHATGPT_ANALYSIS.md`; it is ChatGPT-owned.
6. Commit and push to `origin/agent/development`. Report commit SHA, changed files, exact test commands/results, 37-plan validation coverage (including deferred fields), all-98 A/B validity scan, and unresolved issues.
7. Do not modify `main`, force-push, fabricate traces/visual inspection, start TASK-004, or submit to HackerRank.

### Acceptance criteria

- Every allocation path respects effective scope/ad/remaining-capacity ceilings and indivisible block price.
- Regression tests cover zero/positive remaining capacity and mixed-path cap enforcement.
- Sample validation accurately reports all deterministic fields checked and explicitly identifies generative/deferred fields; no overclaim of full output-field parity.
- Unknown A/B assignment integrity cannot produce `valid_isolated` or a causal-lift claim.
- All 98 A/B comparisons are scanned and summarized; the two unmatched comparisons are handled fail-closed.
- Peer comparability explicitly handles objective, audience, window, attribution, and incentives, failing closed on unknown material dimensions.
- Full tests, 37-plan validation, 537-request validation, and CI pass.

## Active Tasks

- TASK-003: Build deterministic allocation, policy, and comparison engine (implementation complete; hardening follow-up assigned).
- TASK-003.1: Harden allocation constraints, validation coverage, and comparison safety (assigned).


## TASK-004: End-to-End Agent, Multimodal Reasoning, Evaluation & Submission Artifacts

- **Status:** assigned
- **Assigned by:** ChatGPT
- **Owner:** Gemini / Antigravity implementation agent
- **Target branch:** `agent/development`
- **Base:** Pull the latest `origin/agent/development` before editing. Preserve history; no force-push.
- **Prerequisite:** TASK-003.1 accepted. GitHub Actions run `49001933419` completed successfully: `pytest -q` and the full 37-sample / 537-request validation steps both passed.
- **Objective:** Complete the runnable end-to-end campaign analyst, produce and validate the exact 500-row submission output, evaluation artifacts, and reproducible packages. Do not submit to HackerRank.

### A. Preserve TASK-003.1 safeguards

1. Preserve effective ad ceilings and distinguish direct monetary `max_spend_usd` from the historical unit-cost proxy `capacity_spend_cap_usd`. When explaining a capacity-derived ceiling, cite `remaining_capacity` as capacity units; never describe the proxy as a supplied USD cap. State the unit-cost assumption and its limitations in rationale/evidence details when material.
2. Keep peer incentive/bundled-offer matching conservative and fail-closed. Explain the specific mismatch dimension (e.g. incentive treatment) rather than presenting a peer as a fair cost benchmark. Preserve Meesho `case_33` and Dunkin’ `delivery_724` safeguards.
3. Preserve A/B assignment caveats. In `comparisons_json.finding`, describe the actual `assignment_method` basis (e.g. randomized split, deduplicated roster, returns adjustment for `ab-test_161`) and relevant contamination/confounding limits. Do not convert an internal validity label into an unconditional causal claim. No isolated-lift claim without verified assignment integrity and all other validity checks passing.
4. Preserve cutoff-safe snapshots, confirmed-settled outcome semantics, eligibility, event/metric filters, scope/ad limits, objective-specific calculations, and budget reconciliation from TASK-003.1.

### B. Implement multimodal evidence and creative reasoning

1. Inspect the 88 indexed media assets (60 JPG, 28 MP4) where supported. Use actual visual/frame evidence for crop, address, price/qualifier legibility, product appearance, and in-video selector/message checks. Record asset path/hash, image dimensions or video timestamps, and the exact observed fact. Keep visual evidence separate from performance evidence.
2. For video, use reproducible frame extraction or an available vision-capable model/tool. For interactive UI/selector claims, do not infer functionality from a still image; require appropriate interaction evidence or mark unknown.
3. If the environment cannot genuinely inspect an asset or verify a visual/UI condition, preserve `unknown` and fail closed. Never fabricate visual observations, frame timestamps, VLM outputs, or tool traces.
4. Produce concise, evidence-grounded `creative_recommendations_json` fields: proposed change, reason, source reference, and any visual reference. Recommendations must respect creative clearance, campaign/brief constraints, and asset identity. Do not infer performance from appearance alone.

### C. Generate all required output fields

1. Implement `code/main.py` as a reproducible end-to-end runner over all 500 scored requests, producing root `output.csv` with exactly 500 data rows and this exact header/order:
   `case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale`
2. Every `_json` cell must contain valid JSON of the required type (arrays of objects; use `[]` when empty). Escape CSV correctly. Preserve exact case IDs, no duplicates, no missing or extra rows, no extra columns, and no debug text in the CSV.
3. Generate every field, not just allocations: objective metrics and statuses, grounded creative recommendations, A/B findings and proposed tests where justified, peer comparison explanations, evidence references with source IDs/details, and concise case-specific rationale.
4. Evidence references must resolve to actual cutoff-safe source records. Clearly distinguish observed facts, derived calculations, policy constraints, assumptions, and unknowns. Do not cite future evidence or unsupported claims.
5. Deterministic allocation remains the source of truth for amounts. The LLM/VLM layer may explain and recommend; it must not silently alter allocations, budget totals, eligibility, or hard constraints.

### D. Evaluation and quality gates

1. Implement `code/evaluation/main.py` and produce `evaluation/evaluation.md` plus `evaluation/usage_report.md`. Evaluate all 500 scored outputs for schema, row coverage, JSON validity, budget conservation, allocation caps, eligibility, cutoff safety, metric correctness/status, evidence-reference validity, comparison validity, and creative clearance. Report exact counts and representative failure cases.
2. Run the 37 sample-plan validation and preserve its deterministic-vs-generative scope distinction. For generative fields, report grounded qualitative review and limitations; do not claim reference parity where no deterministic oracle exists.
3. Add automated tests for output schema/row count, JSON parsing, deterministic allocation parity, no budget/cap violations, source-reference resolution, A/B/peer caveats, and graceful unknown VLM handling.
4. Validate every scored request independently; one malformed case must not silently truncate the run. Fail visibly with case ID and diagnostic, or produce an explicitly documented safe fallback that still conforms to schema.
5. Record model/tool usage, token/call counts when actually available, and cost estimates with their source. Never invent usage or claim a model/tool was used if it was not.

### E. Packaging and transcript artifacts

1. Produce `code.zip` with runnable source, evaluator, tools, prompts, dependencies, configuration templates, README, scored agent traces actually exported from coding sessions, and required reports. Files must be at zip root (no enclosing project folder). Exclude dataset, generated submissions, virtual environments, `node_modules`, caches/build output, `.git`, and credentials.
2. Produce `chat_transcript.zip` with root `log.txt` and `agent-trace.zip`. Keep `log.txt` append-only and factual, recording User Prompt, Agent Response Summary, Actions, and Context for each turn. Include raw traces only when genuinely exported by the coding agent. If trace export is unavailable, state that explicitly and include a representative campaign-agent interaction; do not fabricate coding-agent traces.
3. Verify zip contents, root layout, reproducibility instructions, and that no dataset or secret is packaged. Keep generated `output.csv`, reports, and packages outside `code.zip` unless the challenge's README explicitly requires otherwise.

### F. Verification, coordination, and handoff

1. Run the full test suite, `python -m code.validate_samples`, `python -m code.main`, and the evaluator. Record exact commands, environment, exit status, and counts. Confirm exactly 500 rows and exact header.
2. Run CI and inspect the actual completed GitHub Actions result; do not report a run as passed while it is pending.
3. Update `.agent-bridge/GEMINI_REVIEW.md`, `.agent-bridge/STATUS.md`, and append an accurate entry to `log.txt`. Do not edit ChatGPT-owned `.agent-bridge/CHATGPT_ANALYSIS.md`.
4. Commit and push all work to `origin/agent/development`. Report commit SHA, changed files, test/evaluation results, row/schema checks, package contents, and limitations.
5. Do not modify the upstream/main branch, force-push, fabricate traces or visual inspection, or submit anything to HackerRank. Submission and any final contest action require explicit user approval.

### Acceptance criteria

- TASK-003.1 safeguards remain intact and regression-tested.
- All 500 scored requests produce exactly one valid output row with the exact schema.
- All JSON cells parse and all budget, cap, eligibility, cutoff, and metric invariants pass.
- Generative fields are evidence-grounded; uncertain visual/UI checks remain unknown and fail closed.
- A/B and peer findings preserve assignment, confounding, objective, audience, window, attribution, and incentive caveats.
- Evaluator and reports provide exact reproducible metrics and limitations.
- Both packages are reproducible, correctly structured, and free of dataset/secrets; traces are genuine or explicitly unavailable.
- Full tests, sample validation, output generation, evaluator, and CI pass.
- No HackerRank submission is made.

## Active Tasks

- TASK-003: Deterministic allocation, policy, comparison, and media-manifest engine (implemented).
- TASK-003.1: Allocation ceilings, validation, A/B and peer-comparability hardening (accepted; CI run `49001933419` green).
- TASK-004: End-to-end multimodal agent, 500-row output, evaluation, and packaging (assigned).

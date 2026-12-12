# Dataset and Evidence Audit

Audit date: 2026-12-12
Branch: agent/development
Source: repository dataset files exported read-only by GitHub Actions; 8 SQLite databases, CSV inputs, 30 campaign briefs, 88 media files.

## 1. Dataset inventory (verified)

| Asset | Records |
|---|---:|
| scored marketing_requests.csv | 500 |
| sample_marketing_requests.csv | 37 |
| sample_output.csv | 37 |
| campaign briefs | 30 |
| media files | 88 (60 JPG, 28 MP4) |
| ab_tests.sqlite / ab_tests | 210 |
| ad_limits.sqlite / ad_limits | 792 |
| ads.sqlite / ads | 221 |
| case_scopes.sqlite / case_scopes | 1,239 |
| delivery_report.sqlite / delivery_report | 2,155 |
| outcome_reports.sqlite / outcome_reports | 4,571 |
| secondary_reports.sqlite / secondary_reports | 2,193 |
| video_segment_metrics.sqlite / video_segment_metrics | 594 |

The 500 scored requests cover 30 campaigns. Their objectives are cost_per_outcome (418), net_value (52), and max_confirmed_outcomes (30). Most secondary limits use <= (490 requests); 10 use >=. The secondary metric names vary by campaign and must be taken from each request rather than hardcoded.

## 2. Verified relational structure

- marketing request.case_id -> case_scopes.case_id (one case can have 1-4 scope rows; observed distribution 1:50, 2:356, 3:92, 4:39 in the combined scope dataset).
- case_scopes.scope_id -> delivery_report.scope_id and ad_limits.scope_id.
- ads.ad_id -> delivery_report.ad_id and ad_limits.ad_id; ads.campaign_id maps campaign briefs and request.campaign_id.
- delivery_report.delivery_id -> outcome_reports.delivery_id, secondary_reports.delivery_id, ab_tests.delivery_id, video_segment_metrics.delivery_id.
- All observed delivery->scope/ad, limit->scope/ad, and evidence->delivery references resolved (zero missing references in the audited tables).
- Primary identifiers are unique in their tables except ab_tests.comparison_id, which intentionally repeats by arm/delivery (98 comparison IDs across 210 rows; 84 have 2 rows and 14 have 3 rows).

## 3. Temporal integrity: mandatory implementation rules

The request.as_of cutoff is per case. The joined data contains records after a request's cutoff (counts below are for the 500 scored requests in `marketing_requests.csv`, with combined `scored + sample` counts noted where they differ):
- 184 scope-linked ad-limit rows have effective_on later than at least one joined request's as_of (184 scored; 184 combined).
- 116 scope-linked ad-limit rows have reported_on later than at least one joined request's as_of (116 scored; 116 combined).
- 54 joined outcome-report rows have reported_on later than the request cutoff (54 scored; 54 combined).
- 32 joined outcome-report rows have settles_on later than the request cutoff (32 scored; 32 combined).
- 11 joined secondary-report rows in the scored requests (71 combined: 11 scored + 60 sample) have reported_on later than the request cutoff.
- 12 joined secondary-report rows in the scored requests (77 combined: 12 scored + 65 sample) have settles_on later than the request cutoff.
- Delivery dates in the audited request/scope join were not after as_of.

Implementation must apply temporal predicates before choosing a snapshot. For ad limits, both effective_on and reported_on must be <= as_of before selecting the applicable record; future revisions must not leak into an earlier decision. For outcome and secondary evidence, reported_on must be <= as_of. A record whose settlement/review date is after as_of must not be represented as a settled/confirmed outcome at that cutoff; preserve pending/unsettled semantics where the data indicates them.

Do not select latest snapshots globally. Select latest eligible snapshot only within the request's as_of boundary, and preserve the report's measurement_definition. If multiple eligible records for the same delivery/event/stage or delivery/metric remain, investigate their definitions before aggregating; a signed/final reconciliation can replace a cumulative or provisional snapshot, but the replacement rule must be explicit and evidence-backed.

## 4. Important edge cases found

- ad_limits contains 792 records but only 424 distinct scope_id/ad_id pairs; 194 pairs have multiple dated snapshots (20 pairs have 2 records, 174 have 3). A single current-value lookup is unsafe.
- ad_limits.reason contains operational and legal context, not just a numeric cap: signed/provisional/revised approvals, stock and appointment availability, talent/creative clearance, zero remaining capacity, and experiment-specific constraints. Do not blindly parse dollar amounts from prose. Use structured max_spend_usd and remaining_capacity first; interpret reason text as additional eligibility/approval conditions only with explicit parsing and validation.
- case_scopes.eligible has 726 eligible, 468 ineligible, and 45 null records. Ineligible and unknown eligibility must not be treated as eligible. Enforce exact scope matching across country/region/audience/platform/channel/device/OS/language/age band where relevant.
- outcome_reports has 4,571 rows, 82 event labels, and two stages: funnel and outcome. A request's success_event must match the qualifying outcome event; funnel events are not interchangeable with completed business outcomes.
- outcome reports can have multiple rows for a delivery/event/stage (165 combinations have 2 records and 2 combinations have 3). Some later records explicitly say "Signed review replacing the cumulative snapshot" or "Final unique qualifying outcomes after reconciliation"; preserve these definitions and do not sum snapshots as independent outcomes.
- pending reports can have null counts and future settles_on dates; null is not zero. A later final report may appear after the as_of cutoff and must remain unavailable to that request.
- secondary_reports contains numerator, denominator and window_days. Calculate the metric from eligible numerator/denominator with the requested metric and the correct window; do not average already-computed percentages across deliveries. Zero or missing denominators require an explicit undefined/pending status, not a fabricated 0%.
- A/B test comparisons have multiple deliveries per arm in some cases. assignment_method and changed_element contain important caveats: repeat shoppers, unlinked retry rosters (`"A retry invitation used an unlinked roster of returning practice workspaces"`), overlapping households, post-flight roster reconciliation (`"The independent post-flight roster reconciliation..."`), multiple changed creative elements, or verified mutually-exclusive assignments. Comparison validity cannot be inferred from arm labels alone.
- video_segment_metrics is a separate evidence source; inspect segment timing and playback/CTA counts for the specific ad/delivery. It is not a substitute for downstream success outcomes.

## 5. Request objective and metric handling

- cost_per_outcome: compute spend / qualifying confirmed outcomes only when the qualifying outcome count is positive and sufficiently settled; if count is zero, avoid division by zero and mark the result appropriately.
- net_value: use the request's outcome_value_usd and incentive_cost_usd only as defined by the brief and task contract; do not equate gross attributed revenue with net value. Deduct incentive cost and media spend according to the stated formula and units.
- max_confirmed_outcomes: maximize confirmed qualifying outcomes under constraints; do not optimize clicks, impressions, funnel events, or projected outcomes as if confirmed.
- Enforce each request's secondary_metric, secondary_operator, and secondary_limit_pct. Do not fund a placement that violates a hard secondary guardrail merely because its primary metric is attractive. For >= constraints, apply the direction correctly.
- Keep unallocated budget when no eligible, cleared, supported allocation is justified.

## 6. Scope, capacity, and approval constraints

- Each case has multiple scope candidates, but not every scope is eligible. Evaluate scope eligibility and all targeting attributes.
- Intersect case scope eligibility, campaign brief restrictions, dated ad limits, creative clearance, inventory/operational capacity, and the request's budget.
- Use structured scope and limit caps; never transfer local stock/appointments/capacity across scopes.
- A zero cap or zero remaining capacity blocks allocation.
- Distinguish provisional approval from signed/current approval using explicit reason semantics and effective/report dates; do not assume provisional is equivalent to signed approval.
- Do not infer approval for a creative overlay, talent, claim, market, or placement from another asset or geography.

## 7. A/B test review policy

A comparison is analyzed only when:
- both arms are identifiable and have compatible outcome/secondary measurement windows;
- assignment_method establishes valid randomized or otherwise credible mutually exclusive assignment;
- treatment and control cohorts are not contaminated by repeat users, overlapping rosters, unlinked retries, or duplicate exposure;
- changed_element isolates the variable claimed to have changed;
- held_fixed supports comparability of audience, placement, timing, offer, media, CTA, spend, and other relevant factors;
- outcome and secondary evidence is available by as_of and has appropriate settlement status.

Aggregate multiple delivery rows at the arm level using deduplicated/eligible subjects where the records support it. If the assignment or reconciliation caveat prevents reliable aggregation, mark the comparison inconclusive or propose a future test. Never claim causal lift from a confounded test.

## 8. Media audit

There are 60 JPG and 28 MP4 assets. Media is tied to ads.media_path. A media contact sheet was generated for review. For video, inspect relevant frames/segments and timing; for images, record only visible features. Do not infer performance from creative appearance alone and do not invent text or visual details.

## 9. Implementation architecture recommended

1. Load and validate the 500 requests and all SQLite tables with explicit schemas.
2. Build indexed in-memory maps keyed by case_id, scope_id, ad_id, delivery_id, comparison_id.
3. Implement temporal evidence selectors with request-specific as_of predicates before snapshot resolution.
4. Implement campaign-specific success-event and secondary-metric matching from brief/request definitions.
5. Implement evidence normalization with statuses: confirmed, pending, unavailable, partial_window, projected; null remains distinct from zero.
6. Implement eligibility, approval, cap, inventory, and capacity validation as deterministic rules.
7. Implement primary/secondary metric calculation and candidate ranking with deterministic arithmetic.
8. Use an LLM only for creative interpretation, grounded rationale, and proposing controlled future tests; validate all numeric claims against structured evidence.
9. Generate exact-schema output.csv, evaluator verdicts, traces, and usage report from the same reproducible run.
10. Test sample cases against sample_output.csv as behavioral references, then run all 500 scored requests and audit case coverage, schema, budget conservation, and temporal integrity.

## 10. Open questions requiring exact brief/spec interpretation before coding

- The exact settlement rule for each outcome event and whether a given report's measurement_definition supersedes an earlier snapshot.
- Whether a provisional limit record can ever support a limited allocation before a signed approval; decide per explicit challenge rules and reason semantics.
- The exact business-value formula for each net_value campaign, grounded in the relevant brief and request fields.
- How to handle secondary metrics with multiple window lengths or denominator definitions across the same delivery.
- Whether the challenge expects all proposed A/B tests to include full cost/timing feasibility when relevant, and the exact output schema fields for such tests.

No unresolved question above should be silently filled with a generic marketing assumption.

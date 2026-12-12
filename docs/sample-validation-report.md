# Sample Output Validation Report (All 37 Worked Plans)

- **Validation Scope:** `deterministic_fields_only` (deterministic fields verified; generative/VLM prose fields deferred to `TASK-004`)
- **Total sample cases:** 37
- **Passed (deterministic fields):** 37
- **Failed:** 0

## Fields Checked Deterministically
- `allocations_json` (`ad_variant_id`, `scope.scope_id`, `allocation_usd`), `unallocated_budget_usd`, budget conservation, and cap compliance
- `decision_metrics_json` (all keys, `spend_usd` & `qualifying_outcomes` where present in reference, `primary` & `secondary` name/value/unit/status/operator/limit/meets_limit)
- `comparisons_json` (analyzed `comparison_id`, exact `arms`, proposed structural fields, test budget feasibility)
- `creative_recommendations_json` (`ad_variant_id` existence and `video_segment_metrics` timestamp bounds)
- `evidence_refs_json` (`source_id` availability in cutoff-safe evidence accessors)

## Fields Deferred to TASK-004 (Not Compared Field-by-Field Here)
- `creative_recommendations_json.proposed_change`, `.reason`, and VLM/visual prose references
- `comparisons_json.finding` and proposed test prose (`arms`/`varied`/`held_fixed`/`decision_rule` phrasing)
- `evidence_refs_json.detail` prose and `rationale` narrative

| Case ID | Objective | Alloc/Unalloc | DM Mismatches | EvRefs Checked (Missing) | Comp/Creative Notes | Result |
|---|---|---|---:|---|---|---|
| `case_01` | `cost_per_outcome` | PASS | 0 | 13 (0) | ab-test_01: arms=['arm_01', 'arm_02'], validity=valid_isolated; video-segment_02: 3000-4000ms verified; ('ad_12', 'scope_110'): reference omits spend_usd/qualifying_outcomes (engine includes them); ('ad_12', 'scope_29'): reference omits spend_usd/qualifying_outcomes (engine includes them); ('ad_13', 'scope_110'): reference omits spend_usd/qualifying_outcomes (engine includes them); ('ad_13', 'scope_29'): reference omits spend_usd/qualifying_outcomes (engine includes them) | PASS |
| `case_02` | `cost_per_outcome` | PASS | 0 | 26 (0) | - | PASS |
| `case_03` | `max_confirmed_outcomes` | PASS | 0 | 25 (0) | - | PASS |
| `case_04` | `cost_per_outcome` | PASS | 0 | 25 (0) | - | PASS |
| `case_05` | `cost_per_outcome` | PASS | 0 | 25 (0) | - | PASS |
| `case_06` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_07` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_08` | `cost_per_outcome` | PASS | 0 | 24 (0) | - | PASS |
| `case_09` | `cost_per_outcome` | PASS | 0 | 23 (0) | - | PASS |
| `case_10` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_11` | `cost_per_outcome` | PASS | 0 | 22 (0) | - | PASS |
| `case_12` | `net_value` | PASS | 0 | 21 (0) | - | PASS |
| `case_13` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_14` | `cost_per_outcome` | PASS | 0 | 26 (0) | - | PASS |
| `case_15` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_16` | `cost_per_outcome` | PASS | 0 | 23 (0) | - | PASS |
| `case_17` | `cost_per_outcome` | PASS | 0 | 27 (0) | - | PASS |
| `case_18` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_19` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_20` | `cost_per_outcome` | PASS | 0 | 25 (0) | - | PASS |
| `case_21` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_22` | `cost_per_outcome` | PASS | 0 | 23 (0) | - | PASS |
| `case_23` | `cost_per_outcome` | PASS | 0 | 25 (0) | - | PASS |
| `case_24` | `cost_per_outcome` | PASS | 0 | 22 (0) | - | PASS |
| `case_25` | `cost_per_outcome` | PASS | 0 | 20 (0) | - | PASS |
| `case_26` | `cost_per_outcome` | PASS | 0 | 23 (0) | - | PASS |
| `case_27` | `net_value` | PASS | 0 | 21 (0) | - | PASS |
| `case_28` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_29` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_30` | `cost_per_outcome` | PASS | 0 | 23 (0) | - | PASS |
| `case_31` | `cost_per_outcome` | PASS | 0 | 21 (0) | - | PASS |
| `case_32` | `cost_per_outcome` | PASS | 0 | 11 (0) | ab-test_32: arms=['arm_01', 'arm_02'], validity=valid_full_variant_confounded | PASS |
| `case_33` | `cost_per_outcome` | PASS | 0 | 8 (0) | case_33 peer Meesho flagged not_comparable | PASS |
| `case_34` | `cost_per_outcome` | PASS | 0 | 8 (0) | video-segment_473: 4000-7800ms verified | PASS |
| `case_35` | `cost_per_outcome` | PASS | 0 | 12 (0) | - | PASS |
| `case_636` | `cost_per_outcome` | PASS | 0 | 10 (0) | proposed_test: avail=60.0, est=50.0, fits_budget=True | PASS |
| `case_637` | `cost_per_outcome` | PASS | 0 | 10 (0) | proposed_test: avail=30.0, est=50.0, fits_budget=False | PASS |

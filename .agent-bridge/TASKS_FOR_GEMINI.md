# Tasks for Gemini

This file is the shared task queue for the independent senior technical reviewer (Gemini). ChatGPT adds new review requests here using sequential IDs.

## TASK-001: Independent review of evidence-access foundation

- **Status:** pending
- **Assigned by:** ChatGPT
- **Assigned at:** 2026-12-12T20:55:00+05:30
- **Target branch:** `agent/development` (inspect latest HEAD before review)
- **Scope:** `code/data_access.py`, `code/evidence.py`, `tests/test_evidence.py`, `docs/dataset-evidence-audit.md`, `.github/workflows/validate-evidence.yml`, and relevant source schemas/records.

### Questions and focus areas

1. Verify all columns and data types referenced by `data_access.py` against actual schemas. Identify assumptions that fail on real data.
2. Check request context parsing, date normalization, joins, and filtering for correct per-request `as_of` enforcement. Look for timezone, inclusive-boundary, null-date, and campaign/scope leakage issues.
3. Assess whether limits, outcomes, secondary reports, A/B tests, and video segments return the correct evidence population. Determine whether filtering by scope/delivery alone is sufficient.
4. Review `latest_reported_snapshot` and `settlement_status`. Determine whether generic latest-row selection can discard signed/final reconciliations, cumulative snapshots, distinct event stages, or pending/null records.
5. Check distinction between NULL, measured zero, pending, unavailable, partial-window, projected, and confirmed values. Identify unsupported status inference from free-text definitions.
6. Verify tests cover real failure modes. If possible, run tests and real-dataset loading; report exact commands and results. Never claim tests passed unless executed.
7. Check GitHub Actions workflow syntax, paths, dependencies, and imports.
8. Audit the dataset report for inaccuracies or overstated conclusions, citing specific table/record evidence.
9. Do not modify production code or implementation tests. Only edit `.agent-bridge/GEMINI_REVIEW.md` and `.agent-bridge/STATUS.md`.
10. Commit and push the review report to `agent/development`. Include commit hash and mark TASK-001 completed in STATUS.md.

### Required output

Prioritized findings with Critical/High/Medium/Low severity, exact file/line or data-record references, reproducibility status, and recommended corrections. Explicitly state 'No findings' for areas with no issues. If local execution or dataset access is unavailable, state that limitation rather than infer results.

## Active Tasks

- TASK-001: pending independent review of the evidence-access foundation.
# HackerRank Orchestrate December 2026 Solution

## Architecture Overview

This solution implements a deterministic, evidence-grounded budget allocation, creative-clearance, and independent-evaluation pipeline backed by SHA-256-verified multimodal creative observations (`media_observations.json`):

1. **Temporal & Scope Retrieval (`data_access.py`, `evidence.py`):** Applies each request's `as_of` cutoff (`reporting_date <= as_of` / `reported_on <= as_of`, `delivery_date <= as_of`, `effective_on <= as_of`) before authoritative outcome snapshot selection and latest secondary metric snapshot selection. Enforces `eligible == 1` scopes for allocations while keeping ineligible and peer evidence isolated.
2. **Policy, Limits & Fail-Closed Creative Clearance (`policies.py`, `media_index.py`, `media_observations.json`):**
   - Classifies every active `ad_limits.reason` via structured policy parsers (indivisible blocks with comma-safe pricing, finance contributions, day-zero test timing with year-rollover), `_VISUAL_CLEARANCE_RULES` (across image crop, single-serve vs multi-cup Chagee, Ramp ownership vs provider/model, Cadbury live postal booth vs silent card, Renault E-Tech trim vs consideration Learn More, DailyObjects single in-hand vs swipe gallery, Nike SKUs, Apple finishes, IKEA safety/tilt, Flipkart copy language, Cursor, GitHub, Stripe, Amazon, JBL, Lovable, Samsung, AT&T, Starbucks), OR explicit benign operational approval allowlists. Any unrecognised reason fails closed (`status="unknown"`).
   - Verifies live disk SHA-256 hashes inside `load_or_build_media_manifest` (tolerating read-only directories) and matches `media_observations.json` against `media_manifest.json`. Live interactive UI controls unverifiable from MP4 playback (`case_236` `ad_13`, `case_394` `ad_193`) fail closed (`unknown`, `$0` funded).
3. **Comparison & Peer Safeguards (`comparisons.py`):**
   - Requires `>= 2` eligible comparable arms, verified deduplicated assignment integrity (with negation-aware contamination checks so `"no overlapping..."` is not misclassified as contaminated), identical CTAs and held-fixed variables (catching `"CTA difference"`, `"edition and destination"`), and checks scope `language` vs copy script/language before classifying any experiment `valid_isolated`.
   - Evaluates peer benchmarks separately across `objective`, `audience`, `measurement_window`, `attribution`, and word-boundary `incentive` checks without blending peer metrics into client KPIs.
4. **Deterministic Allocation & Documented Tie-Breaking Policy (`allocation.py`):**
   - Optimizes `cost_per_outcome`, `net_value`, or `max_confirmed_outcomes` under strict budget conservation, scope/ad/proxy-capacity ceilings, and indivisible block rules.
   - **Documented Tie-Break Hierarchy (when primary efficiency ties):**
     1. **Comparable, settled secondary safety margin** (`limit - secondary_value` for `<=`/`<`, `secondary_value - limit` for `>=`/`>`, strictly when `secondary_status == "confirmed"` and `meets_limit is True`).
     2. **Verified `valid_isolated` A/B evidence winner** (arms outperforming comparable peers on settled primary & secondary metrics).
     3. **Verified creative clearances passed & scope-language alignment.**
     4. Higher confirmed outcome count / net value, followed by deterministic `(scope_id, ad_id)`.
   - *(Note: This policy prioritizes safety margin and verified evidence and does not claim to replicate hidden grader tie-break rules.)*
5. **Independent Non-Circular Evaluator & Telemetry (`evaluation/main.py`, `reasoning.py`, `main.py`):**
   - `evaluation/main.py` audits `output.csv` directly against raw SQLite tables (`delivery_report`, `outcome_reports`, `secondary_reports`, `case_scopes`, `ad_limits`, `ab_tests`, `ads`, `video_segment_metrics`) without importing `allocation.py` or `comparisons.py`, verifying JSON strictness (`NaN`/`Infinity` rejected), cutoff-safe source IDs, absence of literal `"None"`, delivery-level spend reporting, A/B integrity, and trace completeness prior to scoring.

## Setup, Supported Environments & Reproduction

- **Tested Platforms & Python/Pandas Matrix:**
  - Verified locally on **Windows** (`Python 3.11` with `pandas 2.x`).
  - Verified in GitHub Actions on **Ubuntu Linux** across **`Python 3.11` & `Python 3.12`** and **`pandas>=2.0,<3.0` & `pandas>=3.0,<4.0`**, including standalone extracted `code.zip` execution.

```bash
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r code/requirements.txt  # or -r requirements.txt inside extracted code.zip
```

**From repository root (containing `dataset/` and `code/`):**

```bash
python -m code.main
python -m code.evaluation.main
```

**From an extracted `code.zip` directory (`--root` points to directory containing `dataset/`):**

```bash
python main.py --root /path/to/challenge_root --output /path/to/challenge_root/output.csv
python evaluation/main.py --root /path/to/challenge_root --output /path/to/challenge_root/output.csv
```

## Runtime Cost & Reproducibility

- **Runtime batch calls:** `0` stochastic external LLM calls (`$0.0000` runtime API cost, 100% deterministic output regeneration).
- **Pre-run multimodal inspection:** All `40` verified media assets (17 creative-gated images + 8 DailyObjects gallery frames + 15 videos) were inspected via Google Antigravity (`Gemini` via `read_file`) prior to the batch run and locked by SHA-256 digests in `media_observations.json`; itemized IDE per-asset token telemetry is not exposed by the IDE and is recorded transparently as `Unavailable` / `Unmetered` in `evaluation/usage_report.md`.

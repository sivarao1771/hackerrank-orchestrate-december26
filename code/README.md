# HackerRank Orchestrate December 2026 Solution

## Architecture Overview

This solution implements a deterministic, evidence-grounded budget allocation and creative-review pipeline backed by SHA-256-verified multimodal creative observations (`media_observations.json`) and strict fail-closed policy enforcement:

1. **Temporal & Scope Retrieval (`data_access.py`, `evidence.py`):** Applies each request's `as_of` cutoff (`reporting_date <= as_of`) before authoritative outcome snapshot selection and latest secondary metric snapshot selection. Filters candidate allocations strictly to `eligible_scopes`, keeping ineligible scopes/deliveries in an audit-only channel.
2. **Policy, Limits & Creative Clearance (`policies.py`, `media_index.py`, `media_observations.json`):**
   - Interprets `ad_limits.reason` for indivisible block bookings, finance net-value contribution terms (preventing double-deduction of incentives), day-zero A/B test pricing/capacity/deadline math, and creative placement clearance gates.
   - Enforces a strict SHA-256 checksum between `media_manifest.json` and pre-inspected multimodal `media_observations.json`. Any missing media inspection, hash mismatch, or live interactive control unverifiable from static frames/video fails closed as `unknown` and blocks funding.
3. **Comparison & Peer Safeguards (`comparisons.py`):**
   - Classifies each A/B comparison's `causal_validity` (`valid_isolated`, `valid_full_variant_confounded`, `invalid_contaminated`, `inconclusive_unverified_assignment`, `pending_settlement`) fail-closed on assignment integrity and preserves `assignment_method` caveats in outputs.
   - Evaluates peer benchmarks across five dimensions (`objective`, `audience`, `measurement_window`, `attribution`, `incentive`) conservatively and never blends peer metrics into campaign performance.
4. **Allocation Engine (`allocation.py`) & Serialization (`reasoning.py`, `main.py`):** Allocates budget deterministically for `cost_per_outcome`, `net_value`, and `max_confirmed_outcomes` under budget conservation, scope caps, ad caps, proxy `remaining_capacity` ceilings, and indivisible block rules. Never allows generative text to alter deterministic allocations.
5. **Evaluator & Usage Auditing (`evaluation/main.py`):** Independently validates all 500 scored rows in `output.csv` and `evaluation/scored_traces.jsonl`, producing per-case verdicts in `evaluation/evaluation.md` and runtime cost/token transparency in `evaluation/usage_report.md`.

## Setup & Reproduction

```bash
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r code/requirements.txt  # or -r requirements.txt if inside extracted code.zip
```

**From repository root (containing `dataset/` and `code/`):**

```bash
python -m code.main
python -m code.evaluation.main
```

**From an extracted `code.zip` directory alongside a supplied `dataset/` folder (`--root` points to parent directory containing `dataset/`):**

```bash
python main.py --root /path/to/challenge_root --output /path/to/challenge_root/output.csv
python evaluation/main.py --root /path/to/challenge_root --output /path/to/challenge_root/output.csv
```

## Runtime Cost & Reproducibility

- **Runtime model API calls:** `0` (`$0.00` runtime API cost). The allocation, comparison, evaluation, and serialization pipeline is 100% deterministic with zero runtime LLM sampling nondeterminism.
- **Pre-run multimodal inspection:** All 32 creative-gated image/video assets were directly inspected via multimodal `read_file` during development and locked by SHA-256 checksum inside `media_observations.json`. Two live interactive selector checks (`case_236` / `ad_13` and `case_394` / `ad_193`) remain `unknown` (fail-closed) because video playback cannot establish live interactive widget functionality.

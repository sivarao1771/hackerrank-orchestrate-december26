# Evidence-Grounded Marketing Campaign Allocator

A deterministic Python decision-support pipeline built for the December 2026 HackerRank Orchestrate challenge, **“Are the Campaigns Working?”** The project evaluates campaign evidence at a request-specific cutoff, checks operational and creative constraints, allocates remaining budget, and independently evaluates the generated plans.

> **Project status:** Development is complete and archived for now. The HackerRank submission window closed before a submission was made. This repository is a completed, non-submitted project; it is not represented as an official entry or a winning solution.

## What it does

For each campaign request, the pipeline:

1. Retrieves campaign, scope, delivery, outcome, secondary-metric, ad-limit, A/B-test, and video-segment evidence.
2. Applies the request's `as_of` cutoff before selecting eligible evidence snapshots.
3. Enforces scope eligibility, dated ad limits, capacity constraints, creative clearance, and the client's secondary-metric guardrail.
4. Evaluates primary objectives such as cost per qualifying outcome, net value, and confirmed outcomes.
5. Uses completed A/B comparisons only when assignment, arm count, audience, language, CTA, and other held-fixed conditions support the stated conclusion.
6. Produces deterministic allocations, grounded creative recommendations, comparison findings or test proposals, evidence references, and a rationale explaining what could change the decision.
7. Runs an independent evaluator against the underlying SQLite evidence rather than reusing the production allocation logic.

Unsupported spend is left unallocated. Unknown creative clearance fails closed rather than being treated as approved.

## Architecture

| Area | Main modules | Responsibility |
| --- | --- | --- |
| Data access | `code/data_access.py` | Loads source CSVs and SQLite tables; builds request-scoped evidence context. |
| Evidence normalization | `code/evidence.py` | Applies temporal cutoffs, snapshot authority, settlement status, and denominator-safe metric calculations. |
| Policy and creative clearance | `code/policies.py`, `code/media_index.py`, `code/media_observations.json` | Parses spend/fulfillment rules, verifies media hashes, and applies explicit fail-closed creative rules. |
| Comparisons | `code/comparisons.py` | Checks A/B assignment integrity, eligible arms, confounders, language, and peer comparability. |
| Allocation | `code/allocation.py` | Deterministic budget allocation under objective, eligibility, spend, capacity, and secondary-metric constraints. |
| Reasoning and output | `code/reasoning.py`, `code/main.py` | Builds evidence-linked explanations and writes the scored CSV and traces. |
| Independent evaluation | `code/evaluation/main.py` | Recomputes decision checks from source tables and validates the generated output. |

See [the solution implementation guide](code/README.md), [the dataset evidence audit](docs/dataset-evidence-audit.md), and [the project handoff](docs/PROJECT_HANDOFF.md) for details.

## Repository layout

```text
.
├── code/                  # Allocation engine, evidence, policies, comparisons, evaluator
├── tests/                 # Unit and regression tests
├── docs/                  # Dataset audit and project handoff
├── .agent-bridge/         # Agent review and development status records
├── .github/workflows/     # Automated validation matrix
├── problem_statement.md   # Original challenge problem statement
├── dataset/               # Challenge input pack, where present in this checkout
└── log.txt                # Append-only development activity log
```

## Reproduce locally

Use Python 3.11 or 3.12. The CI matrix covers pandas 2.x and 3.x.

From the repository root:

```bash
python -m venv .venv
# Windows PowerShell:
.venv\\Scripts\\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r code/requirements.txt
python -m code.main
python -m code.evaluation.main
python -m code.validate_samples
python -m unittest discover -s tests -v
```

The challenge input data must be present in `dataset/`. The generation command writes `output.csv` and scored traces to the locations configured by the implementation. See [code/README.md](code/README.md) for standalone archive execution instructions.

## Validation record

The final TASK-005 development report and GitHub Actions run recorded:

- 500 scored requests generated and independently evaluated: **500 passed, 0 failed**.
- 37 sample plans validated.
- 41 unit and regression tests passed locally.
- Four CI matrix jobs passed: Python 3.11 and 3.12, each with pandas 2.x and 3.x.
- The independent evaluator caught and prompted correction of a real outcome-snapshot authority bug in `case_63`.
- Runtime batch generation used zero external LLM API calls; runtime API cost was reported as $0. Development-time IDE model token telemetry was unavailable and is explicitly marked unmetered.

These are the recorded development/CI results, not a claim of an official HackerRank score. See [the CI workflow](.github/workflows/validate-evidence.yml), [evaluation report](code/evaluation/evaluation.md), and [usage report](code/evaluation/usage_report.md).

## Known limitations

The implementation deliberately preserves conservative outcomes in unresolved cases:

- Some interactive selector behavior cannot be verified from static video playback and remains blocked.
- Certain storefront creatives remain blocked pending a suitable crop/clearance.
- Historical unit-cost capacity is a proxy where the source does not provide a direct monetary cap.
- Missing or incomplete reports are handled conservatively; pending, unavailable, and measured-zero values are not interchangeable.
- Development-time IDE token counts are unavailable; they are not estimated or fabricated.

The exact case-level caveats and audit history are documented in [docs/PROJECT_HANDOFF.md](docs/PROJECT_HANDOFF.md) and [docs/dataset-evidence-audit.md](docs/dataset-evidence-audit.md).

## Development history

The implementation progressed through five tracked work phases:

- **TASK-001:** Dataset and evidence audit.
- **TASK-002:** Temporal evidence access and snapshot normalization.
- **TASK-003:** Deterministic allocation, policy parsing, comparisons, and media indexing.
- **TASK-003.1:** Capacity, A/B validity, and peer-comparability hardening.
- **TASK-004:** Full scored output pipeline, creative observations, evaluator, and packaging workflow.
- **TASK-005:** Independent Claude audit remediation, additional regression tests, independent SQLite evaluation, and CI matrix hardening.

The latest development commit at the time of project closure is [`b39719d`](https://github.com/sivarao1771/hackerrank-orchestrate-december26/commit/b39719d2ad672a7515c44b5d451b1ce64f4ce57a).

## Scope and future work

The repository is being left in a stable, reproducible state. No new challenge submission will be attempted. If development resumes later, start with the open caveats in [docs/PROJECT_HANDOFF.md](docs/PROJECT_HANDOFF.md), verify the current data and outputs, and rerun the full test/evaluation pipeline before changing allocation behavior.

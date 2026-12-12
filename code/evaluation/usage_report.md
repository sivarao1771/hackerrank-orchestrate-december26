# Token Usage and Cost Analysis

## Runtime Execution Summary (Full 500-Request Run Producing `output.csv`)

- **Scored requests processed:** 500
- **Scored runtime traces recorded (`evaluation/scored_traces.jsonl`):** 500
- **Runtime nondeterminism:** None (`0` stochastic LLM calls executed at pipeline runtime; allocation, metrics, comparisons, citations, and rationale are 100% deterministic).

| Provider | Model / Mechanism | Model Calls | Input Tokens | Output Tokens | Total Tokens | Avg Tokens / Request | Estimated Total Cost (USD) | Estimated Cost / Request (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| None (Deterministic Python Pipeline) | `code/main.py` + `media_observations.json` | 0 | 0 | 0 | 0 | 0.00 | $0.0000 | $0.0000 |
| **Runtime Total** | **All Runtime Calls** | **0** | **0** | **0** | **0** | **0.00** | **$0.0000** | **$0.0000** |

## Pre-Run Multimodal Media Inspection Provenance

- Prior to the scored batch run, all 32 unique creative-gated media assets (17 images, 15 videos) under `dataset/media/` were inspected directly using Antigravity's multimodal `read_file` tool during development, with verified visual features and video segment boundaries serialized to `media_observations.json` and locked by SHA-256 checksums against `media_manifest.json`.
- Because interactive IDE session turns do not expose separate per-asset token billing telemetry in tool output, exact per-image/per-video VLM token counts from that development-time inspection step are **not metered separately** (`unknown`/unavailable to runtime code) and are intentionally NOT fabricated here.
- Two cases (`case_236` / `ad_13` and `case_394` / `ad_193`) require verifying a live working interactive pickup-time selector inside the Starbucks video placement; because non-interactive video playback frames cannot prove live selector interactivity, both remain marked `unknown` (fail-closed) rather than assumed.

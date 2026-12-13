# Token Usage and Cost Analysis

## Runtime Execution Summary (Full 500-Request Run Producing `output.csv`)

- **Scored requests processed:** 500
- **Scored runtime traces audited (`evaluation/scored_traces.jsonl`):** 500
- **Runtime nondeterminism:** None (`0` external stochastic LLM API calls executed at pipeline runtime; allocation, comparison checks, citations, and prose are 100% deterministic).

| Provider | Model / Mechanism | Model Calls | Input Tokens | Output Tokens | Total Tokens | Avg Tokens / Request | Estimated Total Cost (USD) | Estimated Cost / Request (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| None (Deterministic Python Pipeline) | `code/main.py` + `media_observations.json` | 0 | 0 | 0 | 0 | 0.00 | $0.0000 | $0.0000 |
| Google Antigravity (Pre-run IDE Multimodal Inspection) | Gemini (`read_file` visual inspection across 40 creative-gated assets) | Unmetered in IDE session | Unavailable | Unavailable | Unavailable | Unavailable | Unmetered | Unmetered |
| **Runtime Batch Total** | **Deterministic Batch Pipeline (`output.csv`)** | **0** | **0** | **0** | **0** | **0.00** | **$0.0000** | **$0.0000** |

## Telemetry Transparency Note

- During development (prior to running the deterministic batch pipeline), all 40 unique creative-gated media assets under `dataset/media/` were directly inspected via Antigravity (`Gemini` model via interactive `read_file`) and locked with SHA-256 digests in `media_observations.json`.
- Because interactive Antigravity IDE sessions do not export itemized per-asset input/output token billing logs, those development-time token counts and dollar costs are reported explicitly as `Unavailable` / `Unmetered` rather than fabricated.
- Fail-closed interactive gates (`case_236` `ad_13` and `case_394` `ad_193`) remain marked `unknown` (`$0` funded) because non-interactive MP4 video playback frames cannot verify live interactive widget behavior.

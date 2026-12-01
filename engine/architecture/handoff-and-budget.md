# Handoff contract (learn → decide) + total_weekly_budget

Pinned 2026-11-29. learn writes to these exact locations; decide reads from them. Do not
change one without the other.

## Model artifact (GCS)
- Bucket: `gs://darpa-mmm-artifacts`  (create on first learn run if absent)
- Artifact: `gs://darpa-mmm-artifacts/mmm/artifacts/<run_id>/model.pkl` (+ trace files beside it)
- Latest pointer: `gs://darpa-mmm-artifacts/mmm/latest`  — a one-line file containing `<run_id>`
- `run_id` = UTC timestamp, e.g. `2026-11-29T000000Z`

## model_artifacts table (BigQuery `darpa.model_artifacts`)
One row per (run, channel) — the training summary `train` writes and `decide`/humans read.

| column | type | meaning |
|---|---|---|
| run_id | STRING (REQUIRED) | the artifact run_id |
| trained_at | TIMESTAMP (REQUIRED) | when the fit completed |
| channel | STRING (REQUIRED) | campaign_id, or `meta` |
| coefficient | FLOAT64 | fitted channel coefficient (posterior mean) |
| ci_low / ci_high | FLOAT64 | 95% credible interval |
| saturation | FLOAT64 | logistic saturation parameter |
| adstock | FLOAT64 | geometric adstock decay |

Natural key = `(run_id, channel)`.

## total_weekly_budget (decide input)
Default derivation = `SUM(current daily budget over the 8 writable campaigns) × 7`.
Overridable by a `control_flags` row: `flag_name = 'total_weekly_budget_override'`,
`flag_value = <dollars>` — if present, decide uses that value instead of the default.

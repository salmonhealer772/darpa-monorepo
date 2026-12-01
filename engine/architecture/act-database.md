# `darpa-mmm-act` — database hookup

**Date: 2026-11-29** · **Companion:** `act-SDD.md` (this doc is the data-plumbing half; the SDD is the logic half)
**All schemas below were read live from `darpa-pipeline.darpa` on 2026-11-29**, not from the tbls docs (which are stale).

The act job is **read-write**: its `builder` step writes the profit ledger, `decide` reads it back plus the model, `apply` writes decisions, `eval` writes outcomes. It is the only job that mutates the `decisions` / `budget_history` / `decision_outcomes` tables (and, eventually, Google Ads).

---

## Reads (inputs)

### 1. `darpa.daily_contribution_margin` — the profit ledger

**Written by this job's own `builder` step, then read by `decide`.** Key columns: `date` (DATE), `contribution_margin` (FLOAT64), `booking_number` (STRING), `booking_created_at_source` (STRING). The builder must not write `derived_min_ingested_at` rows — only real sources (`clientcoSearchBookings` for clientco, `close_won_date` for Close).

### 2. `darpa.daily_google_ads` + `darpa.daily_meta` — spend

`daily_google_ads`: `date`, `campaign_id` (STRING), `spend` (FLOAT64). `daily_meta`: `date`, `spend` (FLOAT64). Used to know the current/historical spend per channel (the allocation is a *delta* against live budgets).

### 3. `darpa.clientco_booking_google_ads_attribution` — the fresh weekly check

`campaign_id` (STRING), `booking_number` (STRING), `attribution_status` (STRING, filter `'attributed'`). `decide` joins it to `daily_contribution_margin` on `booking_number` to compute fresh per-campaign profit-per-dollar, and freezes any channel whose fresh number drifted >2× from the model.

### 4. `darpa.model_artifacts` — the fitted model (from `learn`)

`coefficient`, `coefficient_ci_low/high`, `saturation_param`, `adstock_param`, `attribution_n`, `bias_direction`, `identifiable`. Read from the latest run (via the GCS `latest` pointer). **TO BUILD** — created by the learn job's first run.

### 5. `darpa.control_flags` — the kill switch

| column | type | use |
|---|---|---|
| `flag_name` | STRING | `'kill_switch'` (and ceiling overrides) |
| `flag_value` | STRING | `'true'` / `'false'` — `true` blocks all writes |
| `updated_at`, `updated_by`, `note` | — | audit |

**Grain:** one row per `flag_name` (newest row wins). `apply` reads `kill_switch` at runtime — never baked into the image.

### 6. `darpa.budget_history` — live budget state + rollback

`history_id`, `decision_id`, `campaign_id`, `field`, `prior_value`, `prior_status`, `new_value`, `new_status`, `recorded_at`, `outcome`, `error`, `reverted_at`, `reverted_by_decision_id`. Used to know the current budget (latest row per campaign) and to replay rollbacks.

---

## Writes (outputs)

### 1. `darpa.decisions` — **exists** (currently 0 rows)

One row per proposed change. The engine→apply contract.

| column | type | written by |
|---|---|---|
| `decision_id` | STRING (PK) | decide |
| `campaign_id` | STRING | decide |
| `campaign_name` | STRING | decide |
| `action` | STRING (`set_budget`/`pause`/`enable`) | decide |
| `current_value` | FLOAT64 | decide |
| `proposed_value` | FLOAT64 | decide (what the optimizer wanted) |
| `approved_value` | FLOAT64 | decide (what survived the guardrails) |
| `reason` | STRING | decide |
| `guardrail_applied` | STRING | decide (which rule moved it, or none) |
| `status` | STRING (`approved`→`applied`/`shadowed`/`failed`/`rejected`) | decide → apply |
| `claimed_at` / `applied_at` | TIMESTAMP | apply |
| `error` | STRING | apply |
| `revert_of` / `reverted_by` | STRING | apply (rollback) |

### 2. `darpa.decision_outcomes` — **TO BUILD** (does not exist yet)

One scored row per decision (the eval scoreboard). Planned schema (the `act-SDD.md` §8 contract):

| column | meaning |
|---|---|
| `decision_id` | the decision being scored |
| `campaign_id`, `action` | what was changed |
| `applied_at` | when it landed |
| `pre_window_start/end`, `post_window_start/end` | the before/after windows |
| `spend`, `contribution_margin`, `contribution_margin_per_dollar` | per arm |
| `control_campaigns`, `counterfactual` | the DiD control |
| `lift_estimate` (DiD), `lift_naive` | the effect |
| `incremental_contribution_margin` | dollars, not just percent |
| `sufficient_data`, `verdict` | honest thin-data flag |
| `shadow`, `would_be_budget`, `projected_lift` | shadow projections |
| `evaluated_at`, `evaluator_version` | audit |

### 3. `darpa.budget_history` — written **before** every mutation

`apply` records the prior value before it changes anything, so `apply.revert()` can replay it.

---

## Data-flow summary

```
                         builder ──► daily_contribution_margin
                                          │ (read back)
daily_google_ads + daily_meta + model_artifacts + attribution ─┐
                                                               ▼
                                          decide ──► decisions (approved)
                                                       │
                                          apply ──► budget_history + Google Ads (shadow)
                                                       │
                                          eval  ──► decision_outcomes
```

**What does NOT exist yet, and where it comes from:**
- `model_artifacts` — created by the `learn` job.
- `decision_outcomes` — created by this job's `eval` step (CREATE TABLE IF NOT EXISTS).
- `decisions` + `budget_history` + `control_flags` — already exist (live, empty or seeded).

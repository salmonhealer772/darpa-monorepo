# SDD — `darpa-mmm-act` (the "act" job)

**Date: 2026-11-29** · **Status: design complete; code not built** (`decide.py` is the missing file)
**Companion:** `engine/architecture/learn-SDD.md` — the bi-weekly job that produces the model this job reads.
**This doc is self-contained** and consistent with the master SDD (`system-design-doc-v1.md` §6). Where they disagree, the code in `engine/src/` is the authority.

---

## 0. What exists today vs what we build

| Piece | Where | Status |
|---|---|---|
| `contribution_margin_builder.py` (step 1) | `src/` | ✅ exists |
| `apply.py` (step 3) | `src/` | ✅ exists |
| `eval.py` (step 4) | `src/` | ✅ exists |
| `optimize_budget()`, `budget_bounds()`, `campaign_daily_ceiling()`, `resolve_writable_channels()` | `src/module.py` | ✅ exists |
| `clamp_budget()`, `company_projection_ok()`, `rebaseline()`, `Policy` | `src/guardrails.py` | ✅ exists |
| `decide.py` (step 2 — this job's core) | `src/decide.py` | ❌ **TO BUILD** |
| profit-maximizing total scan + drift freeze (§6) | `src/decide.py` | ❌ **TO BUILD** (thin wrappers over `optimize_budget`) |

## 1. What it does, one line

Every week it refreshes the profit ledger, re-solves next week's budget split across the campaigns — **anchored on the direct attribution table, with conservative, bounded reallocation** — clamps every move through the safety guardrails, writes the changes to Google Ads, and grades whether last week's moves worked.

## 2. The layman's story

This is the job that **moves the money** — via **conservative reallocation**: small, bounded, regularized budget shifts. Once a week it: (1) rebuilds the profit ledger, (2) **decides** the new budget split, (3) **applies** it, (4) **grades** the result.

Three principles govern it, all from "we are deploying v1 of a complex system, so be cautious":

1. **It maximizes profit, not spend.** The objective is `total_contribution_margin − total_spend`, so it stops adding spend where the next dollar stops earning — it has no reason to drive the total to the ceiling or the floor.
2. **It reallocates conservatively.** Weakly-informative priors (set in `learn`) plus conservative per-channel bounds and move limits keep the recommendation near the historical mix; it moves only when the data justifies it.
3. **It uses direct attribution as a *weakly-informative prior*, not a hard constraint.** The attribution table is baked into the model's coefficients (by `learn`), so budget moves favor what the evidence says earns — through a smoothed model, not a single week's noisy estimate.

## 3. Cadence, size, trigger

| | |
|---|---|
| Job | `darpa-mmm-act` |
| Cadence | **weekly** |
| Resources | 512 MiB / 1 CPU (no sampling — it reads a pre-fitted model) |
| Runs in | Cloud Run job, `darpa-pipeline` / `us-west1` |
| Mode | **autonomous** — no human approval per move; currently shadow because `kill_switch = true` (§9) |

## 4. The four steps (in order, one container)

```
step 1  builder   →   daily_contribution_margin          (refresh the profit ledger)
step 2  decide    →   decisions (status = approved)       (the budget plan — §6)
step 3  apply     →   Google Ads (shadow)                 (execute the plan — §7)
step 4  eval      →   decision_outcomes                   (grade the outcome — §8)
```

Each step is a function in `engine/src/` (`contribution_margin_builder.py`, `decide.py`, `apply.py`, `eval.py`). `main.py` calls them in order; a failure in an earlier step stops the run.

## 5. Inputs

| Input | Table | Used by |
|---|---|---|
| Profit target | `darpa.daily_contribution_margin` | builder (writes it), decide (reads it) |
| Google Ads spend | `darpa.daily_google_ads` | decide |
| Meta spend | `darpa.daily_meta` | decide (read-only) |
| Fitted model | GCS `latest` pointer + `model_artifacts` | decide (from `learn`) |
| **Direct attribution** | `darpa.clientco_booking_google_ads_attribution` | **decide (fresh weekly check — §6)** |
| Live budgets | Google Ads snapshot / `budget_history` | decide (the plan is a *delta*) |
| Total budget | `total_weekly_budget` (from `handoff-and-budget.md`: summed current daily budgets × 7, overridable by a `control_flags` row) | decide (the starting point) |
| Kill switch | `darpa.control_flags` | apply (blocks writes while on) |

**Database hookup.** The exact schemas of every table above — column names, types, grain, and the join logic — are documented in [`act-database.md`](act-database.md), the data-plumbing companion to this SDD, read live from BigQuery on 2026-11-29. The `decisions` (exists) and `decision_outcomes` (TO BUILD) write schemas are specified there too.

## 6. The core — how funds get distributed (profit-max, conservative, attribution-anchored)

The allocation is `module.optimize_budget()` — **already written for fixed-total reallocation**. We wrap it in two thin pieces (`TO BUILD`), both loops over the existing allocator, not modifications of PyMC-Marketing:

```python
# STEP 2 (decide.py) — profit-maximizing total (TO BUILD: a thin loop, not a new solver)
#   optimize_budget() reallocates a FIXED total. To flex the total, scan a grid of candidate
#   totals in [total_floor, total_ceiling]; at each, call optimize_budget(total) and score the
#   plan by  total_contribution_margin - total_spend. Return the profit-maximizing total + split.

total_floor   = 0.8 * total_weekly_budget       # do-not-starve floor; total_weekly_budget = summed current
                                               # daily budgets x 7 (from handoff-and-budget.md, §5 inputs)
total_ceiling = campaign_daily_ceiling() * 7    # the hard weekly ceiling (§7)
candidate_totals = linspace(total_floor, total_ceiling, 21)   # 21 evenly-spaced candidates

best = None
for total in candidate_totals:
    budgets, result = module.optimize_budget(model, total_budget=total, start_date=..., end_date=...)
    predicted_margin = result.total_response    # total predicted contribution margin at this allocation
    #   (if the pinned version does not expose .total_response, use -result.scipy_result.fun —
    #    scipy_result.fun is the minimized objective, which is the NEGATIVE total response)
    profit = predicted_margin - total           # profit = margin - spend
    best = max(best, (profit, budgets), key=profit)
```

**The three mechanisms that limit budget volatility, in order of importance:**

1. **Profit objective (TO BUILD — the loop above).** `optimize_budget` reallocates a fixed total; the wrapper scans candidate totals and picks the one that maximizes `contribution_margin − spend`. Marginal return falls as a channel saturates, so the total only grows when a channel has headroom and only shrinks when a channel is underwater. It never drives the total to the ceiling or the floor.

2. **Conservative reallocation.** Weakly-informative priors (from `learn` — the Bayesian fit shrinks coefficients toward their prior, hence the allocation toward historical) plus the §7 bounds and move limits. There is no separate "mROI prior" — PyMC-Marketing has no such feature; the stability effect comes from the priors + bounds + limits together.

3. **Attribution anchor (set in `learn`).** The channel coefficients are anchored to the direct attribution table (per-channel, where the evidence is strong — the 4 usable channels). So when the optimizer *does* move money, it moves toward the campaigns the direct evidence says earn.

**The weekly fresh check — and what it does.** `decide.py` reads the *latest* attribution table (refreshed daily by CK's job) and reconciles it against the model. When it diverges, it **freezes** that channel — not merely logs:

```python
# STEP 2 (decide.py) — fresh attribution reconciliation (TO BUILD)
fresh = read_attribution(status="attributed")          # latest attributed bookings
fresh_roas = fresh.attributed_margin / fresh.spend     # per-campaign, as of this week
model_roas = model_artifacts.coefficient               # what the model believes

THRESHOLD = 1.0     # freeze when the fresh number is >2x the model (relative drift > 100%)
for c in channels_where(abs(fresh_roas - model_roas) / model_roas > THRESHOLD):
    freeze(c)       # write a control_flags row: flag_name = 'freeze_campaign_<id>', flag_value = 'true'
#   decide.py reads all freeze_* flags at run start and sets those channels' shift cap to 0;
#   the flag persists (weekly) until the next learn re-anchors and clears it.
```

The freeze is the conservative, bounded action for the 1–2 week gap before the next re-fit: a channel whose story changed stops being moved, rather than being moved on a stale coefficient. It does **not** override the model with the fresh number (that would be the aggressive path).

**The four low-data channels (Wine Tours, Winery Tour, CTB, Outdoor Ed).** These have ≤7 attributed bookings (or zero) and, for CTB/Outdoor Ed, revenue that comes from Close/quote flows. They are **kept in the system** — their bookings and margin are still tracked in `daily_contribution_margin` — and the `learn` job treats them with no (or near-default) attribution prior. In `act`, their budget moves get **extra-tight shift caps** (§7) because we have less evidence to justify moving them. If `learn`'s identifiability diagnostic flags a channel as unidentifiable, `act` treats it as **read-only (tracked, not optimized)** that week.

## 7. Guardrails (every move is clamped — `guardrails.clamp_budget`)

The optimizer proposes; the guardrails dispose. Every campaign's number passes through, using the measured `Policy` fields (all derived from live spend by `rebaseline()`, never guessed):

- `max_shift_pct` = **±10%** max shift per move (vs the campaign's current budget).
- `max_cumulative_shift_pct_7d` = **±30%** max cumulative drift over any rolling 7 days.
- `max_daily_budget_campaign` = **$68.93** per campaign per day (= 1.5 × measured busiest campaign-day $45.96).
- `max_daily_budget_company` = **$143.82** per day summed across campaigns (= 1.3 × measured busiest company-day $110.63). **This is the hard total ceiling.**
- `max_rolling_spend_company_7d` = the 7-day rolling company-spend ceiling.
- Floor $1.00 per campaign per day.
- **Conservative per-channel bounds (TO BUILD):** each campaign's proposed budget is bounded to **0.75×–1.5× its historical spend**, so no single channel is yanked to zero or doubled. The low-data channels get **tighter** bounds (0.9×–1.1×) — or **0.0** (frozen) if the weekly check or the identifiability diagnostic flags them.
- **Total flex range (TO BUILD):** the profit objective may move the *total* within **[~0.8× historical total, `max_daily_budget_company`]**.
- **Interaction note:** the ±10% `max_shift_pct` binds first for a single move (10% < 25% down, 10% < 50% up), so the 0.75×–1.5× bounds mainly govern *cumulative* drift across weeks; both are applied, the tighter one wins.
- `kill_switch` in `darpa.control_flags` — while `true` (it is, pre-live), `apply` is blocked outright.

## 8. Outputs

- **`decisions`** table — one row per change, `status='approved'`:

| Column | Meaning |
|---|---|
| `decision_id` | stable id (idempotency key for `apply`) |
| `campaign_id` | the campaign being changed |
| `action` | `set_budget` / `pause` / `enable` |
| `proposed_value` | what the optimizer wanted |
| `approved_value` | what survived the guardrails |
| `reason` / `guardrail_applied` | which rule moved the number (or none) |

- **`decision_outcomes`** table — one scored row per decision (`eval`): lift estimate (difference-in-differences), win/loss, and the scoreboard inputs.

```sql
CREATE TABLE IF NOT EXISTS `darpa-pipeline.darpa.decision_outcomes` (
  decision_id STRING NOT NULL,
  campaign_id STRING,
  action STRING,
  applied_at TIMESTAMP,
  pre_window_start DATE,
  pre_window_end DATE,
  post_window_start DATE,
  post_window_end DATE,
  spend FLOAT64,
  contribution_margin FLOAT64,
  contribution_margin_per_dollar FLOAT64,
  control_campaigns ARRAY<STRING>,
  counterfactual FLOAT64,
  lift_estimate FLOAT64,
  lift_naive FLOAT64,
  incremental_contribution_margin FLOAT64,
  sufficient_data BOOL,
  verdict STRING,
  shadow BOOL,
  would_be_budget FLOAT64,
  projected_lift FLOAT64,
  evaluated_at TIMESTAMP,
  evaluator_version STRING
) PARTITION BY DATE(applied_at) CLUSTER BY decision_id;
```

## 9. Autonomous reallocation — with a one-time go-live gate

**There is no human approval step for reallocating ad spend.** Once live, the system re-solves and writes the budget split every week, on its own. The only two human actions that ever exist are *before* live, and neither approves an individual move:

1. **The one-time go-live gate** — leaving shadow mode requires the code's `LiveAuthorization`: a **named human** (`--approved-by`) **plus** a passing `eval.promotion_ready` (the measured evidence). This is the *turn-on* decision, not a per-move approval.
2. **The `kill_switch`** (`darpa.control_flags`) — the emergency stop: `true` blocks all writes, `false` lets it run. Flipping it is the only ongoing manual control, and it is a stop, not an approval.

**Per-move safety is fully automatic** — the §7 guardrails (ceilings, move limits, drift bounds) clamp every move, and `eval` scores every decision into `decision_outcomes` as a **scoreboard** (monitoring, not a gate). **Pre-launch:** `kill_switch = true`, so the system is still in shadow (computes + records, never writes); after the one-time go-live gate, it reallocates weekly on its own.

## 10. Gotchas

- **Units trap:** `total_budget` is per-period in PyMC-Marketing — `optimize_budget` already divides by window-days internally; don't pre-divide again.
- **Fake timestamps:** `builder` must not materialize `derived_min_ingested_at` rows — only real sources (`clientcoSearchBookings` for clientco, `close_won_date` for Close). `features.py` also defensively excludes `derived_min_ingested_at` at train time.
- **Small-sample attribution:** don't let a 7-booking channel dominate the allocation — allocation goes through the smoothed model + conservative bounds, not `fresh_roas` directly.
- **`meta` is read-only:** it is a model channel but excluded from `budgets_to_optimize` — the plan allocates it $0, and no code path funds it.

## 11. What it does NOT do

- Does **not** write to Google Ads while `kill_switch = true` (current pre-launch state).
- Does **not** optimize `meta`; does **not** touch Meta at all (read-only input in v1).
- Does **not** change tracking, campaigns, keywords, or bids — v1 knobs are **budget + on/off only**.
- Does **not** make large, sudden moves — the profit objective + conservative bounds + move limits are the volatility-limit guarantee.

## 12. Dependencies

- **Upstream:** `darpa-mmm-learn` must have produced a `latest` model artifact; `daily_contribution_margin` must exist (this job's own `builder` step makes it).
- **Downstream:** the dashboard reads `decisions` + `decision_outcomes` read-only; the shadow→live promotion is the only downstream of `eval`.

## 13. How we know it works

- `tests/test_optimizer.py` — `meta` excluded, bounds hold, seasonality beats channel (offline, no ads).
- `tests/test_safety.py` — ceilings, kill-switch, idempotency (one decision = at most one write), rollback.
- `tests/test_eval.py` — the eval scoreboard + lift computation.
- **End-to-end, in shadow:** a weekly run produces `decisions` that move budget toward the high-coefficient (attribution-anchored) campaigns, **never** exceed a guardrail or a conservative bound, and keep the total near historical unless the profit signal clearly justifies a shift; the fresh-attribution check freezes (never overrides) a drifted channel; no Google Ads call is made while `kill_switch = true`.

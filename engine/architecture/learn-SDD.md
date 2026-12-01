# SDD — `darpa-mmm-learn` (the "learn" job)

**Date: 2026-11-29** · **Status: design complete; code not built** (`learn.py` and `add_attribution_calibration()` are the two missing pieces)
**Companion:** `engine/architecture/act-SDD.md` — the weekly job that consumes this job's output.
**This doc is self-contained** and consistent with the master SDD (`system-design-doc-v1.md` §6). Where they disagree, the code in `engine/src/module.py` is the authority.

---

## 0. What exists today vs what we build (the honest map)

| Piece | Where | Status |
|---|---|---|
| `build_mmm()` — the MMM constructor | `src/module.py` | ✅ exists |
| `optimize_budget()` — the fixed-total allocator | `src/module.py` | ✅ exists |
| `campaign_daily_ceiling()`, `resolve_writable_channels()`, `writable_channel_mask()`, `budget_bounds()` | `src/module.py` | ✅ exists |
| `Policy` / `rebaseline()` / `clamp_budget()` / `company_projection_ok()` | `src/guardrails.py` | ✅ exists |
| `features.py` — builds `X`, `y` | `src/features.py` | ✅ exists |
| `learn.py` — this job's entry logic | `src/learn.py` | ❌ **TO BUILD** |
| `add_attribution_calibration()` — the attribution anchor (§6) | `src/module.py` | ❌ **TO BUILD** (specified here) |
| `diagnose_channel_identifiability()` — the blind-channel check (§6) | `src/module.py` | ❌ **TO BUILD** (specified here) |

## 1. What it does, one line

Fits a Marketing Mix Model (MMM) on ~3 years of "ad spend per campaign" vs "profit per day," **anchored to the direct attribution table where the evidence is strong enough to matter**, and saves the fitted model so the weekly `act` job has response curves to distribute budget against.

## 2. The layman's story

Every two weeks this job studies the history and answers: **"which of our ad campaigns actually earns us money, per dollar?"** It learns three things you can't eyeball — **carry-over** (an ad keeps paying for ~2 weeks after you stop spending), **saturation** (the first dollar does more than the fifth), and **seasonality** (strip out the summer rush so "it's July" isn't mistaken for "this ad is great").

It does **not** learn blind. We have a table that directly says "booking #12345 came from campaign X" (`clientco_booking_google_ads_attribution`). Where that evidence is strong (hundreds of attributed bookings), this job uses it to **anchor** the model's answer; where it's thin or absent, it leaves the model to infer from aggregate data. It writes down what it learned and stops — it never touches money (that's `act`).

## 3. Cadence, size, trigger

| | |
|---|---|
| Job | `darpa-mmm-learn` |
| Cadence | **bi-weekly** (every 2 weeks) |
| Resources | **4 GiB / 4 CPU** (MCMC sampling is heavy) |
| Task timeout | 3600s |
| Runs in | Cloud Run job, `darpa-pipeline` / `us-west1` |

Why bi-weekly: the model needs the full 3-year history, and re-fitting is expensive (Markov-Chain Monte-Carlo). Fresh data lands daily but the *model* moves slowly.

## 4. Inputs

| Input | Table | Columns | Purpose |
|---|---|---|---|
| Google Ads spend | `darpa.daily_google_ads` | `campaign_id`, `date`, `spend` | `X` — spend/campaign/day |
| Meta spend | `darpa.daily_meta` | `date`, `spend` | one read-only channel (`meta`) |
| Profit target | `darpa.daily_contribution_margin` | `date`, `contribution_margin`, `booking_created_at_source` | `y` — profit/day |
| **Direct attribution** | `darpa.clientco_booking_google_ads_attribution` | `campaign_id`, `booking_number`, `attribution_status` | the anchor (§6) |

`features.py` turns the first three into `X` (9 columns = 8 writable campaigns + `meta`, one row/day, ~1,100 days) and `y` (profit/day, excluding the `derived_min_ingested_at` backfill rows).

**Window note:** the attribution table spans **2024-01 → 2026-11** (~2 years) while the model fits ~3 years. The attribution prior is therefore built on a 2-year window; it is a *current-state* anchor, not a full-history one. This is acceptable — the prior only needs to be right about the *recent* relationship — but it is stated, not hidden.

**Database hookup.** The exact schemas of these four tables — column names, types, grain, and the join logic — are documented in [`learn-database.md`](learn-database.md), the data-plumbing companion to this SDD, read live from BigQuery on 2026-11-29. The `model_artifacts` output table (TO BUILD) is specified there too.

## 5. The model (fixed in `build_mmm()`, do not rebuild)

The constructor lives in `module.build_mmm()` and uses **named constants**, not magic numbers:

```python
# MODEL_SPEC  (module.build_mmm — already written; do not re-invent it)
mmm = module.build_mmm()
#   channel_columns      = CAMPAIGN_IDS + READ_ONLY_CHANNELS   (8 writable + "meta")
#   adstock             = GeometricAdstock(l_max=LMAX_DAYS)     LMAX_DAYS = 14 (measured, §7)
#   saturation          = LogisticSaturation()
#   yearly_seasonality  = SEASONALITY_FOURIER_MODES            = 2 (required, see below)
#   target_column       = "contribution_margin"
```

- **8 channels** = the 8 writable Google Ads campaigns. **`meta`** = a 9th channel that explains variance but is **never optimized** (read-only).
- **`yearly_seasonality = 2`** Fourier modes is **required** — without it the summer peak is credited to whichever ad spend rose with it (a test proves the channel coefficient inflates **12×**).
- **`LMAX_DAYS = 14`** is a *measured* carry-over, not a guess (§7).

The 8 model channels, grouped by how much direct evidence we have (measured 2026-11-29):

| campaign_id | campaign | attributed bookings |
|---|---|---|
| 21366937104 | clientco_Website traffic-Performance (PMax) | 784 — usable |
| 12143548 | Activities and Tours | 397 — usable |
| 21434214431 | Website traffic-Search-clientco | 196 — usable |
| 1001110748 | clientco Tour Center | 88 — usable |
| 806052465 | Wine Tours | 7 — trace (effectively blind) |
| 9222446295 | clientco Winery Tour | 2 — trace (effectively blind) |
| 19760378769 | clientco.com | 0 — blind |
| 51897508 | Outdoor Ed | 0 — blind |

**So it is 4 usable + 4 blind-ish, not "6 of 8".** The prior strength is graded by sample size (§6), so only the 4 usable channels get a meaningful anchor; Wine Tours (7) and Winery Tour (2) get a near-default prior, and CTB/Outdoor Ed (0) get the default.

## 6. The attribution anchor + the stability story (two priors, one honest mechanism)

A pure MMM infers each channel's effect from **correlation** (spend vs total profit), which is fragile when campaigns spend in lockstep. We also hold **direct evidence**: `clientco_booking_google_ads_attribution` links ~1,850 bookings to the campaign that drove them (GA4 `gclid` → campaign → clientco `booking_number`).

`learn.py` consumes it through one function we are building — **`module.add_attribution_calibration(mmm, X, attributed)`** — a thin wrapper over PyMC-Marketing's **native** calibration method:

```python
# CALIBRATION (learn.py — add_attribution_calibration() is TO BUILD, specified here)
attributed = join(attribution_table, daily_contribution_margin, on="booking_number", status="attributed")
#   attributed_profit_per_dollar[channel] = SUM(contribution_margin) / SUM(spend)  (profit per $1, direct)
#   attributed_booking_count[channel]     = number of attributed bookings  (the evidence weight)

# Per-channel ROAS uncertainty (log-scale): systematic bias (constant) + sampling error (shrinks with n)
sigma[channel] = sqrt( SYSTEMATIC_SIGMA**2 + (SAMPLING_SIGMA / sqrt(attributed_booking_count[channel]))**2 )
#   SYSTEMATIC_SIGMA = 0.5   # unmeasured over-credit / under-count bias; does NOT shrink with sample size
#   SAMPLING_SIGMA   = 1.0   # per-booking noise; shrinks with sqrt(n)

module.add_attribution_calibration(mmm, X, attributed)
#   builds a calibration DataFrame with columns channel, cost_per_target, sigma, and calls:
#     mmm.add_cost_per_target_calibration(
#         data=X,                       # the spend frame (same layout as X — must be MONEY spend)
#         calibration_data=df,          # DataFrame: channel, cost_per_target (=profit-per-dollar), sigma
#         target_per_cost=True,         # the value is outcome-per-cost (ROAS-like), not cost-per-outcome
#     )
#   the method attaches an observed Normal likelihood (default) to the model's implied ratio;
#   a LogNormal likelihood is an option for log-scale relative error — verify at build-start.
#   channels with attributed_booking_count == 0 are OMITTED (the model infers them).
```

**Why this mechanism, not a custom prior.** PyMC-Marketing max-absolute-scales the channels and target before fitting, so `saturation_beta` lives on a *scaled* scale — there is no clean "center the prior on the raw profit-per-dollar." PyMC-Marketing's documented way to inject a known ROAS is **`add_cost_per_target_calibration()`**, which adds the ROAS as **extra data with a likelihood** (a soft constraint, not a hard prior): the model is pulled toward the attributed number, and `sigma` sets how hard. This is the library's "calibrating an MMM with ROAS estimates" pattern. The method exists in pymc-marketing >= 1.1.0 (our pin is >=1.5,<2), and the default likelihood is an observed `Normal` on the implied ratio; `sigma` is the accepted deviation (larger = weaker pull).

**`sigma` is the trust knob — it shrinks with evidence but floors at the systematic bias.** `sigma[channel] = sqrt(0.5² + (1.0/sqrt(attributed_booking_count[channel]))²)`:

- PMax (784 bookings) → `sigma ≈ 0.50` — a meaningful pull toward its measured ROAS, but floored at 0.5 by the unmeasured selection-bias / coverage-gap.
- Wine Tours (7) → `sigma ≈ 0.63` — a weak pull.
- CTB / Outdoor Ed (0) → **omitted** — inferred from aggregate data alone.

This single formula is the answer to "how much do we trust attribution vs. the data," graded by sample size with a systematic-bias floor — not a hand-tuned knob. **Where the two constants come from** (so they are not magic numbers):

- `SAMPLING_SIGMA = 1.0` (log-scale) — the per-booking sampling error. A single attributed booking's profit-per-dollar is uncertain to roughly ±100% (bookings range from a $50 to a $500 margin), and the standard error of a mean shrinks as `1/sqrt(n)`. So one booking → ~1.0, and it decays with the square root of the booking count.
- `SYSTEMATIC_SIGMA = 0.5` (log-scale) — the unmeasured *systematic* bias, which does NOT shrink with sample size. The published MTA bias is that click-based attribution **over-credits by 2–3×** (selection bias), while our `gclid`-loss under-counts; `ln(2) ≈ 0.7` to `ln(3) ≈ 1.1`, and 0.5 is the conservative floor for the *net* direction once both biases are in play. The first fit's bias probe measures the direction; if it shows a consistent over- or under-count, `SYSTEMATIC_SIGMA` is the knob to raise or lower on the next fit.

**Why the anchor is deliberately loose (the honesty part).** Direct attribution is biased in *both* directions — it **over-credits** (selection bias: the whole booking is credited to the click even when the customer would have booked anyway) and **under-counts** (the `gclid` drops at the clientco checkout hop; offline/quote bookings never appear). The net direction is **unmeasured** — so the first fit doubles as a **bias probe**:

```python
# BIAS PROBE (TO BUILD, in learn.py — runs after the first fit, before saving)
#   ratio = attributed_profit_per_dollar / model_coefficient   (for the 4 usable channels)
#   if     ratio > 1.5  -> selection bias dominates (attribution over-credits); WIDEN calibration
#   elif   ratio < 0.67 -> coverage gap dominates (attribution under-counts); TIGHTEN calibration
#   else                -> roughly consistent; leave SYSTEMATIC_SIGMA as-is
#   the direction (over_credit / under_count / consistent) is recorded in model_artifacts and applied next fit.
```

Until that direction is measured, `SYSTEMATIC_SIGMA = 0.5` is the deliberately wide default and the calibration is centered on the raw `attributed_profit_per_dollar`.

**Stability is not a separate "mROI prior" — PyMC-Marketing has no such thing.** The stability the `act` job relies on comes from three concrete, already-specified mechanisms, not a special prior: (1) the **weakly-informative priors** above (the Bayesian fit naturally shrinks coefficients toward their prior, hence the allocation toward historical), (2) the **conservative per-channel bounds** and (3) the **move limits**, both in `act-SDD.md` §7. This reproduces Meridian's "shrink toward the historical mix" effect without a feature PyMC-Marketing does not have.

**The blind-channel diagnostic.** CTB and Outdoor Ed have zero attribution *and* their revenue comes from Close/quote flows — so their spend→margin signal may be spurious (a real risk of contaminating the whole fit). `learn.py` therefore runs a **`diagnose_channel_identifiability()`** check on them, with a concrete rule: flag a channel as **unidentifiable** if (a) its spend has **< 5 distinct non-zero values** (no variance to learn from), or (b) its coefficient's **95% credible interval spans zero** (can't be distinguished from "no effect"). A flagged channel is recorded in `model_artifacts` as `identifiable = false`, and `act` treats it as read-only (tracked, not optimized) rather than letting a nonsense coefficient drive budget moves.

## 7. The fit + the gotchas

```python
# FIT
mmm.fit(X, y)   # MCMC, 3 years — the heavy step that justifies 4Gi/4CPU
```

**Gotcha 1 — filter fake timestamps.** `daily_contribution_margin.date` is dated on booking-created time, but ~97 rows carry `booking_created_at_source = 'derived_min_ingested_at'` (a backfill floor, not the real booking time). Exclude `booking_created_at_source = 'derived_min_ingested_at'`, else those backfill rows collapse onto one day. (The backfill completed 2026-11-29, so zero such rows remain — the filter is a defensive blacklist, not a whitelist that would also drop Close margin.)

**Gotcha 2 — `LMAX_DAYS` is measured, not copied.** From the GA4 raw export (the only click-level window): of 300 `gclid` users, the 22 who converted did so with a click→booking lag of **p90 = 5.09 days**. Right-censored at 8 days and no `gclid` on clientco bookings yet → this is a **lower bound** → `LMAX_DAYS = ceil(2 × p90) = 11`, rounded to **14**. Re-measure as the raw export matures; never re-copy a number from a notebook.

**Gotcha 3 — units trap (belongs to `act`, recorded here).** PyMC-Marketing ≥1.5 takes `total_budget` **per period** — the weekly total is divided by window-days inside `optimize_budget`, else it over-allocates 7×. (`module.optimize_budget` already does this division.)

## 8. Outputs

1. **Fitted model + trace** → GCS `gs://darpa-mmm-artifacts/mmm/artifacts/<run_id>/`.
2. **`latest` pointer** → GCS, so `act` reads the current model without knowing the run id.
3. **`model_artifacts` table** — one summary row per channel:

| Column | Meaning |
|---|---|
| `run_id` | which fit produced this row |
| `channel` | campaign_id (or `meta`) |
| `coefficient` | posterior mean of the channel effect |
| `coefficient_ci_low` / `coefficient_ci_high` | credible interval |
| `saturation_param` | diminishing-returns curvature |
| `adstock_param` | carry-over decay |
| `attribution_n` | attributed bookings used for the anchor (0 = default prior) |
| `bias_direction` | over-credit / under-count / unmeasured (from §6's probe) |
| `identifiable` | TRUE/FALSE (from the blind-channel diagnostic) |
| `trained_at` | when the fit completed |

```sql
CREATE TABLE IF NOT EXISTS `darpa-pipeline.darpa.model_artifacts` (
  run_id STRING NOT NULL,
  channel STRING NOT NULL,
  coefficient FLOAT64,
  coefficient_ci_low FLOAT64,
  coefficient_ci_high FLOAT64,
  saturation_param FLOAT64,
  adstock_param FLOAT64,
  attribution_n INT64,
  bias_direction STRING,
  identifiable BOOL,
  trained_at TIMESTAMP
) PARTITION BY DATE(trained_at) CLUSTER BY run_id, channel;
```

## 9. What it does NOT do

- Does **not** move money, write to Google Ads, or touch budgets (that is `act`).
- Does **not** optimize `meta` (read-only in v1).
- Does **not** re-verify predictions against future actuals (that is `act`'s `eval` step).

## 10. Dependencies

- **Upstream:** `daily_contribution_margin` must exist (the `act` job's `builder` step materializes it). No table → no `y` → no fit.
- **Downstream:** `darpa-mmm-act` reads the `latest` artifact + `model_artifacts` weekly.

## 11. How we know it works

- `tests/test_optimizer.py` — seasonality matters (12× inflation without it), `meta` excluded, bounds hold.
- **Fit is garbage if:** the summer peak is credited to a channel (missing seasonality), or a zero-variance channel gets a confident coefficient.
- **The anchor is working if:** the posterior lands near `attributed_profit_per_dollar` for the 4 usable channels (PMax, Activities and Tours, Search-clientco, Tour Center) and stays near the default prior for the 4 blind-ish channels (Wine Tours, Winery Tour, CTB, Outdoor Ed).
- **The bias probe is working if:** `bias_direction` is recorded after the first fit and applied to the next prior.

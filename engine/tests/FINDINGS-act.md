# FINDINGS — the act job (`darpa-mmm-act`, step 2: `decide`)

Tested at commit `2023d7e` (HEAD of `main`) by `clientco-hermes4`, 2026-11-30.
Offline only: no deploy, no BigQuery write, no Google Ads call, no live table
touched. Everything below is reproducible from a clean clone with the engine's
own requirements (`numpy`, `pandas`, `scipy`, `xarray`, `pytest`).

**Verdict: the act job WORKS.** 63 of 63 `test_decide.py` tests pass, 17 of 17
new offline end-to-end tests pass, and the offline run produces an interior
profit-max total, clamps every move inside the guardrails, writes
`status='approved'` decision rows and freezes a drifted channel. Three real
bugs were found and fixed — one of them would have frozen the entire account
every week in production.

---

## (a) Bugs found and fixed

Commit **`0171828`** — `test: fix act job (decide.py) — freeze units, freeze
timing, own entry point` (`engine/src/decide.py`,
`engine/jobs/mmm-act/main.py`, `engine/tests/test_decide.py`, new
`engine/tests/test_decide_e2e.py`).

### BUG 1 — the freeze compared dollars/dollar against a scaled coefficient (critical)

`decide.reconcile_fresh_attribution` compared the fresh attributed
`margin / spend` (a dollars-per-dollar number, order 1–6) with
`darpa.model_artifacts.coefficient`. That column is written by
`learn.posterior_channel_stats` as the posterior mean of **`saturation_beta`**,
which lives on PyMC-Marketing's max-abs-scaled space. `learn.py` says so in
`model_profit_per_dollar`'s own docstring:

> "`saturation_beta` lives on PyMC-Marketing's max-abs-scaled space where a
> 'per dollar' reading is meaningless, so a ratio against it would flag every
> channel over-credited forever."

`act-SDD.md` §6 names `model_roas = model_artifacts.coefficient`, so the spec
itself is what is wrong here, not the code's obedience to it. The effect:
|fresh − coeff| / |coeff| is several multiples (e.g. 2.5 vs 0.42 → drift 4.9)
on **every** channel, so the >100% threshold fires for all 8 campaigns every
week and the account is frozen flat until the next `learn` — a money step that
stops moving money.

Fix (in `decide.py`, since `learn`'s schema is T1's half and out of scope):

* new `decide.model_profit_per_dollar(model)` — the same call `learn` makes for
  its bias probe (`mmm.incrementality.contribution_over_spend(frequency="all_time")`),
  guarded so a model without the evaluator yields `{}` instead of killing the run;
* `LoadedModel` carries it as `profit_per_dollar`, populated by `GcsModelSource.load()`;
* `decide()` compares the fresh number against **that**, and only falls back to
  `coefficients` when the model cannot produce it — with an explicit warning
  that the drift is then indicative only.

If `learn` instead starts persisting `model_profit_per_dollar()` (e.g. a
`profit_per_dollar` column in `model_artifacts`), `decide` should read that and
drop the model-side evaluation. That is T1's call; it is flagged, not done.

### BUG 2 — the freeze took effect one week late, and frozen money was still allocated

The fresh check ran **after** the clamp. So the run that detected a drift wrote
`freeze_campaign_<id>` and then still moved that channel on the very
coefficient the freeze exists to disbelieve; the freeze only ever applied from
the next weekly run — one extra week of exactly the move §6 says must stop
("a channel whose story changed stops being moved, rather than being moved on
a stale coefficient").

Second half: a channel already frozen by a flag was still handed to the
optimiser, its share of the scanned total was computed, and then `clamp_plan`
held it flat — so that money was silently never spent anywhere (the other
campaigns never saw it).

Fix: the fresh check runs **before** the scan and the clamp; a frozen channel
(existing flag or newly detected) is held at its current budget, kept out of
`optimised` (exactly like an unidentifiable channel), given no decision row,
and still counted in the company-sum view. `freeze_flags` rows for
non-writable ids (e.g. an operator typo `freeze_campaign_meta`) are ignored by
the plan instead of `KeyError`-ing.

### BUG 3 — `decide.py` had no `main()`; the job wrapper never called the step's entry point

Criterion 8. Every other step module (`apply.main`, `eval.main`,
`contribution_margin_builder.main`, `learn.main`) owns its CLI; `decide.py` had
none, and `engine/jobs/mmm-act/main.py` carried a private copy of the parser,
the wiring, the summary and the exit code. No `NotImplementedError` was left
anywhere (`grep` across `engine/src` + `engine/jobs`), but the shape did not
match the job contract.

Fix: the CLI (`build_parser`, `build_model_source`, `build_repository`, `run`,
`summarize`, `main`) now lives in `decide.py`; `engine/jobs/mmm-act/main.py`
only locates `src/`, imports `decide` and forwards to `decide.main()` —
the same shape `mmm-learn` uses — keeping its `build_parser` / `run_decide` /
`summarize` / `main` / `_engine` / `SRC_DIR` names as thin pass-throughs so no
existing caller or test had to change.

---

## (b) What passed

### 1. Unit tests

```
$ python -m pytest engine/tests/test_decide.py -q
...............................................................          [100%]
63 passed in 0.17s
```
(54 at HEAD; 54 still pass unchanged, +9 covering the three fixes.)

Full engine suite, before and after, for honesty:

```
# pristine clone @ 2023d7e:  6 failed, 179 passed, 10 skipped
# after these commits:       6 failed, 205 passed, 10 skipped
```
The same 6 failures exist on the untouched commit: `test_grain.py` ×2 and
`test_safety.py` ×4 read `engine/system-design-doc-v1.md`, but the master SDD
lives at the repo root (`system-design-doc-v1.md`). Pre-existing, outside the
act job, untouched.

### 2. `decide.py` imports cleanly

Imports with the bare system interpreter (no pandas, no PyMC, no google-cloud
installed), because BigQuery/GCS/`pymc_marketing` are all behind lazy imports:
```
$ python3 -c "import sys;sys.path.insert(0,'engine/src');import decide;print(decide.__file__, callable(decide.main))"
engine/src/decide.py True
```

### 3–4. Offline end-to-end (`engine/tests/test_decide_e2e.py`, 17 tests)

A mock MMM whose `budget_optimizer` speaks pymc-marketing 1.5.0's **real**
allocator contract (per-period `allocate_budget`, `scipy_result.fun` = negated
utility), driven through the **real** `module.optimize_budget` (channel mask,
per-channel bounds, window↔period conversion), the real
`guardrails.clamp_budget` and the real `decide.clamp_plan`. Synthetic truth:
`marginal(b) = A·(1−e^(−b/K))` with `A = K·e` per campaign, so the profit peak
is `b* = K` per channel and the true weekly optimum is `7·Σb* = $364`.

```
campaign_daily_ceiling: 68.93 | weekly ceiling: 482.51

=== scenario A: current 4.00/day per campaign ===
total_weekly_budget (summed daily x7): 224.0
scanned totals: [179.2, 194.37, 209.53, 224.7, 239.86, 255.03, 270.19, 285.36,
                 300.52, 315.69, 330.86, 346.02, 361.19, 376.35, 391.52, 406.68,
                 421.85, 437.01, 452.18, 467.34, 482.51]      # 21 candidates
winning total: 361.19   predicted margin: 622.63   profit: 261.44
plan daily budgets: {12143548: 2.98, 806052465: 3.97, 1001110748: 4.96,
                     9222446295: 5.95, 21434214431: 6.95, 21366937104: 7.94,
                     19760378769: 8.93, 51897508: 9.92, meta: 0.0}
meta allocated: 0.0

campaign      current proposed approved  guardrail
12143548         4.00     2.98     3.60  max_shift_pct 10% (down)
806052465        4.00     3.97     3.97  none
1001110748       4.00     4.96     4.40  max_shift_pct 10% (up)
9222446295       4.00     5.95     4.40  max_shift_pct 10% (up)
21434214431      4.00     6.95     4.40  max_shift_pct 10% (up)
21366937104      4.00     7.94     4.40  max_shift_pct 10% (up)
19760378769      4.00     8.93     4.40  max_shift_pct 10% (up)
51897508         4.00     9.92     4.40  max_shift_pct 10% (up)
company daily sum after approval: 33.97  (ceiling 143.82)
8 decision rows, all status='approved', written: 8

=== scenario B: 51897508 fresh margin/dollar 6.00 vs model 2.00 (drift 2.0) ===
FREEZE: freeze_campaign_51897508 = true | drift 2.00 vs model 2.00
control_flags rows written: [('freeze_campaign_51897508', 'true')]
51897508 got a decision row? False
decisions: [12143548 3.60, 806052465 4.09, 1001110748 4.40, 9222446295 4.40,
            21434214431 4.40, 21366937104 4.40, 19760378769 4.40]

=== scenario C: cumulative 7-day drift (was 4.00 three days ago, now 5.00) ===
51897508 current 5.00 proposed 10.06 approved 5.20 |
  max_shift_pct 10% (up); max_cumulative_shift_pct_7d 30% over 7d (up, ceiling 5.20)

=== scenario D: company ceiling ($143.82/day) ===
wanted 149.60/day -> approved 143.82/day (ceiling 143.82, over 0.00)
```

Criterion-by-criterion:

| # | Criterion | Result |
|---|---|---|
| 1 | `pytest engine/tests/test_decide.py -q` | **PASS** — 63 passed |
| 2 | `decide.py` imports cleanly | **PASS** — even with no pandas/PyMC installed |
| 3 | offline E2E: interior total, per-channel clamps, freeze row, approved rows | **PASS** — 361.19/week interior (of 179.20–482.51), profit +261.44; every approved move inside ±10%, ≤$68.93, ≥$1.00; `freeze_campaign_51897508=true` written and the channel held flat; 8 rows `status='approved'` |
| 4 | contracts: `total_response` else `−scipy_result.fun`; meta read-only at 0; 21 candidates from `0.8·total` to `campaign_daily_ceiling()·7` | **PASS** — `predicted_margin()` implements both paths (both covered by tests); `meta` is $0 in the plan and in no row (`resolve_writable_channels` refuses it as writable); grid is 21 points, 179.20 → 482.51 |
| 5 | `decision_outcomes` DDL valid, columns match SDD §8 | **PASS** — parses with `sqlglot` (bigquery dialect), 23 columns, exact SDD order and types, `PARTITION BY DATE(applied_at) CLUSTER BY decision_id` survives round-trip |
| 6 | `total_weekly_budget` = Σ current daily × 7, overridable by a `control_flags` row | **PASS** — derived 224.0 for 8×$4.00; `total_weekly_budget_override` honoured (and a non-numeric override raises) |
| 7 | full guardrail set: ±10% per move, ±30% cumulative 7-day, $143.82/company/day | **PASS** — each verified independently (scenarios A, C, D); the tighter rule wins and the reason string names it |
| 8 | entrypoint imports `decide` and calls its `main()`; no `NotImplementedError` | **PASS (after fix)** — `decide.main()` exists; `jobs/mmm-act/main.py` forwards to it; no `NotImplementedError` anywhere in `engine/` |
| 9 | handoff: reads `model_artifacts` + the GCS latest pointer in learn's format | **PASS on names/layout, field-unit bug found & fixed** — `learn.LATEST_POINTER == decide.GcsArtifactStore.POINTER` (`mmm/latest.json`); model URI `…/mmm/artifacts/<run_id>/model.nc` matches; `learn.make_run_id()` passes decide's run-id regex; every column decide selects (`channel, coefficient, identifiable, attribution_n, trained_at`) is written by `learn.artifact_rows`, whose key set equals `learn.MODEL_ARTIFACTS_COLUMNS`. A test loads the model `learn` publishes and plans against it. Unit mismatch → BUG 1 |

---

## (c) What I could NOT verify

* **A real fitted MMM.** No PyMC / `pymc_marketing` in this environment and no
  network to fit one. The allocator contract was verified against the pinned
  1.5.0 wheel's source (`allocate_budget` takes **per-period** money, `budgets`
  are per-period, `scipy_result.fun == objective == −utility`), and the mock
  enforces that contract, but `mmm.incrementality.contribution_over_spend`
  returning a sane posterior ratio is only exercised on a stub.
* **`−scipy_result.fun` equals dollars of contribution margin** on a real fit.
  It is what the SDD says and what the library documents ("utility", a
  response), but the magnitude/units of the utility cannot be confirmed here.
  If the objective is expressed in the same max-abs-scaled space as the target,
  `profit = margin − spend` compares unlike units — check the first live
  `learn` output's margin against `daily_contribution_margin` before trusting
  the scan's absolute level (the *ranking* of totals is unaffected).
* **BigQuery behaviour**: no query was executed. `fresh_attribution_sql` is
  string-tested only; the join `daily_contribution_margin.booking_number =
  attribution.booking_number` and the `LOWER(attribution_status)='attributed'`
  filter are checked against `act-database.md`, not against live rows.
* **`budget_history` history depth.** The ±30% cumulative rule needs
  observations inside the trailing 7 days; with an empty mirror it is silently
  inert (correctly — there is nothing to bound against).
* **GCS** (`google.cloud.storage`) — the store is driven by a fake client with
  the real 404 shape.

---

## (d) Knowledge learned

1. **The spec, not the code, was wrong about the freeze's comparison.**
   `act-SDD.md` §6 says compare fresh `margin/spend` to
   `model_artifacts.coefficient`; `learn.py` writes `saturation_beta` there and
   says in its own docstring that a per-dollar reading of it is meaningless.
   Any future "the spec says X" on this job: read what the producer actually
   writes. The doc should be amended to say "the model's profit per dollar
   (incrementality), or a `profit_per_dollar` column once T1 adds one".
2. **`decide`'s scan ceiling is `campaign_daily_ceiling() × 7` = $482.51/week =
   $68.93/day across the whole account**, which is *half* the company ceiling
   ($143.82/day). Consequence: the company-sum ceiling can never bind through
   the decide path (the ±10% per-move cap always binds first) — it is enforced
   and tested in `clamp_plan`, but it is dead code unless someone implements
   §7's "total flex range up to `max_daily_budget_company`", which contradicts
   §6's `campaign_daily_ceiling() × 7` (and acceptance criterion 4). §7 vs §6
   is an unresolved spec conflict; the code follows §6.
3. **Order matters and the SDD says both things.** "decide.py reads all
   `freeze_*` flags at run start" and "a channel whose story changed stops
   being moved" are only consistent if the fresh check runs before the clamp.
   It now does.
4. **Frozen ≠ merely logged**: a frozen/unidentifiable channel must also leave
   `optimised`, otherwise the optimiser gives it a share of the total that the
   clamp then throws away. Same class of bug as the unidentifiable path, which
   already did it correctly.
5. **`module.optimize_budget` is right about units and its own docstring is
   easy to misread**: it divides the window total by `num_periods` because
   pymc-marketing 1.5.0's `allocate_budget(total_budget=…)` is per-period, then
   multiplies the returned per-period budgets back to window totals. `decide`
   therefore receives window totals and divides by `window_days` only at the
   clamp. If the model is ever re-fitted on non-daily grain, `num_periods` ≠ 7
   and `decide`'s `/window_days` divisor becomes wrong — it should divide by
   the window's period count, not by 7. (Not changed: daily grain is the
   documented input.)
6. **`decide` plans against `DEFAULT_POLICY`**, ignoring the operator's
   `max_daily_budget_company` / `max_daily_budget_campaign` `control_flags`
   overrides (`guardrails.apply_runtime_overrides`). Safe — `apply` re-clamps
   with them — but the plan shown in `decisions` can be looser than what
   `apply` will write. Worth wiring if operators are expected to tighten
   ceilings without a redeploy.
7. **Running the suite**: `python -m pytest engine/tests/test_decide.py -q`
   from the repo root works; running from `engine/` makes 6 unrelated doc-path
   tests fail (`engine/system-design-doc-v1.md` does not exist — the master SDD
   is at the repo root). Those 6 fail identically on the untouched commit.
8. **Harness that paid for itself**: a mock `MMM` implementing only
   `channel_columns`, `budget_optimizer(...).num_periods` and
   `allocate_budget(total_budget, budget_bounds, minimize_kwargs)` is enough to
   drive the *real* `module.optimize_budget` offline. That is how
   `tests/test_decide_e2e.py` proves the whole step without PyMC, BigQuery or
   Google Ads.

# FINDINGS — `darpa-mmm-learn` (the learn job)

**Tested:** 2026-11-30 · commit `2023d7e` (HEAD of `main`) + my fixes in **`310b27a`**.
**Verdict:** the learn job **WORKS**. Two production-blocking packaging bugs were found and
fixed; the modelling logic needed no change (it was exercised against the real
`pymc-marketing` 1.5.0 MMM, not just the fakes).

Everything below was run offline against synthetic data. No BigQuery, no GCS, no
Google Ads, no deploy, no live sheet — the running pipeline was not touched.

---

## (a) Bugs found and fixed — commit `310b27a`

### BUG 1 (fatal, would have failed every execution) — the job could not import in its own image

`engine/jobs/mmm-learn/main.py` built its source-path candidates **eagerly, at module
import**:

```python
_SRC_CANDIDATES = (
    Path(__file__).resolve().parent / "src",
    Path(__file__).resolve().parents[2] / "src",   # ← evaluated at import
)
```

In the image the entry point is `/app/main.py`, which has **two** ancestors (`/app`, `/`),
so `parents[2]` raised `IndexError` while the module was being imported — before
`engine_src()`, before `learn.main()`, before any log line. The Cloud Run execution would
have failed instantly with a traceback that has nothing to do with the model.

Why the tests missed it: `test_learn.py` loads `main.py` from the checkout
(`engine/jobs/mmm-learn/main.py`, depth 3), where `parents[2]` happens to be `engine/`.
The bug only exists in the layout the container actually uses.

Proof (first image built from the unmodified tree):

```
$ docker run --rm --entrypoint python darpa-mmm-learn:testonly -c "import sys; sys.path.insert(0,'/app'); import main"
  File "/app/main.py", line 33, in <module>
    Path(__file__).resolve().parents[2] / "src",
  File "/usr/local/lib/python3.12/pathlib.py", line 282, in __getitem__
    raise IndexError(idx)
IndexError: 2
```

**Fix:** candidates are resolved defensively (checkout depths 1 and 2, `IndexError`
tolerated), so the module imports under *any* layout:

```python
def _src_candidates() -> tuple[Path, ...]:
    here = Path(__file__).resolve().parent
    candidates = [here / "src"]
    for depth in (1, 2):
        try:
            candidates.append(here.parents[depth] / "src")
        except IndexError:
            break
    return tuple(candidates)

_SRC_CANDIDATES = _src_candidates()
```

**Regression test:** `test_job_entry_point_imports_from_the_flat_container_layout`
compiles `main.py` under the container's real path (`/app/main.py`) so the depth is
reproduced without needing `/app` to exist. It fails on the old code
(`IndexError: 2`) and passes on the fix.

### BUG 2 — the Dockerfile could not build under any build context

`engine/jobs/mmm-learn/Dockerfile` COPYs three things that never co-exist:

| COPY | needs the context to be | exists there? |
|---|---|---|
| `requirements.txt` | `engine/` | ✅ (not in the job dir) |
| `src/` | `engine/` | ✅ (not in the job dir) |
| `main.py` | the job dir | ❌ (`main.py` is in `jobs/mmm-learn/`, not `engine/`) |

Both readings were tried and both failed:

```
$ docker build -f engine/jobs/mmm-learn/Dockerfile engine/jobs/mmm-learn
COPY failed: file not found in build context ... stat requirements.txt: file does not exist

$ cd engine && docker build -f jobs/mmm-learn/Dockerfile .
COPY failed: file not found in build context ... stat main.py: file does not exist
```

**Fix:** keep `engine/` as the context (it is the only directory holding `src/` and
`requirements.txt`) and copy the entry point from where it lives, with the build command
recorded in the file:

```dockerfile
COPY src/ src/
COPY jobs/mmm-learn/main.py ./main.py
# build from engine/:  cd engine && docker build -f jobs/mmm-learn/Dockerfile -t darpa-mmm-learn .
```

**Proof it now builds and runs:**

```
$ cd engine && docker build -f jobs/mmm-learn/Dockerfile -t darpa-mmm-learn:testonly .
Successfully tagged darpa-mmm-learn:testonly

$ docker run --rm --entrypoint python darpa-mmm-learn:testonly -c "..."
engine_src -> /app/src
learn.MODEL_ARTIFACTS_TABLE = darpa-pipeline.darpa.model_artifacts
LMAX_DAYS = 14  FOURIER_MODES = 2
MMM built: channels = 8  yearly_seasonality = 2
pymc-marketing = 1.5.0

$ docker run --rm --network=none darpa-mmm-learn:testonly      # the real ENTRYPOINT, no creds
INFO darpa.mmm-learn mmm-learn starting from /app/src
ERROR darpa.learn learn run failed
container exit code = 1
```

The last line is the *correct* behaviour: a fit that cannot land is a **failed** execution,
not a silent success (nothing was touched — `--network=none` and no ADC).

### BUG 3 (docs) — the job README described a stub

`engine/jobs/mmm-learn/README.md` still said *"STUB — scaffolded 2026-11-29. Logic not yet
implemented"* and listed the shared modules as `module.py, guardrails.py, campaigns.py,
ads.py, bq.py` — i.e. it omitted `learn.py` and `features.py`, the two files that hold the
job. A reader would have concluded the job was unbuilt. It now records the build context,
the two test commands and the real status.

### Coverage gaps closed (tests that would have caught more of the above)

`test_learn.py` was green while the container could not start, because every test entered
the code from the checkout layout and no test exercised the *happy* path of the bias
probe's model side. Five tests added:

| test | why |
|---|---|
| `test_job_entry_point_imports_from_the_flat_container_layout` | the container path depth (BUG 1) |
| `test_model_profit_per_dollar_reads_the_incrementality_ratio` | only the *failure* returns of the probe were covered — it could have returned `{}` forever and every channel would read `unmeasured` |
| `test_calibration_refuses_evidence_outside_the_spend_frame` | the "does not overlap" guard had no test |
| `test_attribution_counts_tolerate_a_frame_without_a_campaign_column` | empty/odd anchor frames |
| `test_run_finishes_uncalibrated_when_the_anchor_has_no_evidence` | an empty attribution table must still save a model (§6 omits zero-evidence channels) |
| `test_learn_offline_fit.py::test_offline_fit_…` | the whole `learn.run()` against the **real** MMM — see (b) 3 |

---

## (b) What passed

### 1. Unit suite — `python -m pytest engine/tests/test_learn.py -q`

```
$ /path/to/venv/bin/python -m pytest engine/tests/test_learn.py -q
.....................................................                    [100%]
53 passed in 1.84s
```

48 tests existed before; 53 with my five. Run in two environments — a light one
(pandas/numpy/xarray only: 53 passed) and the **job image's** (pymc-marketing 1.5.0
installed: 53 passed) — so the fakes are not hiding a library import.

### 2. Imports

```
$ python -c "import learn, module"     # engine/src on sys.path
```
Both import cleanly with no pandas/pymc installed at import time (`module` imports
`pymc_marketing` only inside `build_mmm`), which is why the unit tests need no MCMC stack.

### 3. Offline end-to-end against the REAL MMM — the core proof

Synthetic 8 channels + `meta`, 200 days of spend, a contribution margin built from
**known profit-per-dollar per channel** (`y = 600 + seasonality + Σ k_c·adstock(spend_c)`),
plus 1,474 attributed bookings whose implied profit-per-dollar equals the same truth.
`learn.run()` was called unchanged (real `features`-shaped X/y, real `module.build_mmm`,
real calibration, real `fit`, fake BigQuery + fake GCS) with the **MAP sampler**
(`fit_kwargs={"method": "map"}`, one optimisation, ~10 s — no MCMC, per the brief):

| channel | injected truth | recovered `model_profit_per_dollar` | ratio |
|---|---|---|---|
| `21366937104` PMax | 1.60 | **1.674** | 1.05 |
| `12143548` Activities and Tours | 1.20 | **1.470** | 1.22 |
| `21434214431` Search-clientco | 0.80 | **0.996** | 1.25 |
| `1001110748` clientco Tour Center | 0.55 | **0.534** | 0.97 |
| `806052465` Wine Tours | 0.30 | 0.585 | 1.95 |
| `9222446295` clientco Winery Tour | 0.10 | 0.762 | 7.62 |
| `51897508` Outdoor Ed | 0.18 | 0.177 | 0.98 |
| `meta` | 0.25 | 0.358 | 1.43 |
| `19760378769` CTB (constant spend) | 0.00 | 2.415 | — *flagged unidentifiable* |

* **Ordering:** Spearman(truth, recovered) = **0.738** over the eight varying channels;
  restricting to the four with real attribution evidence (n ≥ 88) the order is **exactly**
  the injected order (PMax > Activities > clientco > TourCenter) and every ratio is within
  0.97–1.25. The two trace channels (Wine Tours n=7, Winery n=2) are noisy, as §6 predicts
  ("near-default prior"), and the zero-variance channel is nonsense *and flagged*.
* **Coefficients exist** for all 9 channels with CIs, `saturation_param`, `adstock_param`
  (with MAP the interval is degenerate — one draw — which is why the MCMC run below matters).
* **Calibration attached** on exactly the six channels with attributed bookings; the three
  with none (CTB, Outdoor Ed, meta) were omitted, exactly as §6 requires.
* **Diagnostic:** flagged `19760378769` (CTB, spend constant at $120 every day) and did
  **not** flag Outdoor Ed (`51897508`, real variance) nor any of the other seven.
* **Bias probe:** `bias_direction` = `consistent` for PMax/Activities/clientco/TourCenter,
  `under_count` for the two trace channels, `unmeasured` for the unanchored three.
* **Artifacts:** `mmm/artifacts/<run_id>/{model.nc, trace.nc, metadata.json}` +
  `mmm/latest.json`, `model_artifacts` insert of 9 rows, DDL issued first.

This is now a test in the repo:
`engine/tests/test_learn_offline_fit.py` (1 passed in 16.7 s with pymc-marketing installed;
`1 skipped` in the light env). It asserts the ordering, the scale, the anchor set, the
identifiability verdict, the artifact set and the probe directions.

### 4. A short **real MCMC** run (not just MAP) — 150 days, `draws=150, tune=150, chains=2`

Ran to prove the posterior reader works on real draws and that the intervals are real:

```
saturation_beta dims/shape: ('chain','draw','channel') (2, 150, 9)
min posterior value of saturation_beta: 2.74e-04
saturation_beta CI widths: 0.058 … 0.899   (i.e. not degenerate)
diagnose_channel_identifiability -> ['19760378769']   (only the constant-spend channel)
recovered ppd: PMax 1.83 (truth 1.60), Activities 1.44 (1.20), clientco 1.00 (0.80),
               TourCenter 0.44 (0.55), Outdoor 0.16 (0.18), meta 0.33 (0.25)
```

Sampling itself was 17 s for 300 draws on 9 channels (this box, 14 cores) — the 4 GiB /
4 CPU sizing is generous, not tight.

### 5. The anchor actually reaches the posterior (the ordering claim in `learn.py`'s docstring)

`build_model` → `add_cost_per_target_calibration` → `fit` is only correct if `fit` reuses
the built graph instead of rebuilding it (`pymc-marketing`'s `fit` *does* reuse it —
`MMM._prepare_fit` even refuses fit data whose date labels differ from the calibrated
graph's). Proven behaviourally by moving the anchor and watching the posterior follow,
same data, three MAP fits:

| channel | no calibration | anchor = truth | anchor = 4× truth |
|---|---|---|---|
| PMax | 1.703 | 1.674 | **2.485** |
| Activities | 1.637 | 1.470 | **4.472** |
| Search-clientco | 1.057 | 0.996 | **1.325** |
| Tour Center | 0.560 | 0.534 | **0.991** |
| Wine Tours | 0.620 | 0.585 | **0.948** |

5 of 6 anchored channels moved ≥ 5 % when the anchor was raised 4× — the calibration is
live, not silently dropped. A bonus signal for the diagnostic's value: the constant-spend
channel's own estimate wandered 0.37 → 2.42 across fits, which is exactly why it is held
read-only.

### 6. Contracts (§6–§8), checked against the code and the installed library

* **sigma** — `sqrt(SYSTEMATIC_SIGMA² + (SAMPLING_SIGMA/√n)²)` = `sqrt(0.5² + (1/√n)²)`
  (`module.add_attribution_calibration`). n=784 → 0.5013, n=88 → 0.5112, n=7 → 0.6268,
  n=2 → 0.8660, n=1 → 1.1180. `n == 0` → the channel is **omitted** (`continue`, no row).
* **y filter is a blacklist** — `features.build_features`:
  `WHERE booking_created_at_source != 'derived_min_ingested_at'` with **no** whitelist, so
  both `clientcoSearchBookings` and `close_won_date` margin survive. (Asserted by
  `test_features_keeps_the_fake_timestamp_blacklist_not_a_whitelist`.)
* **model_artifacts rows** carry exactly `run_id, channel, coefficient,
  coefficient_ci_low, coefficient_ci_high, saturation_param, adstock_param, attribution_n,
  bias_direction, identifiable, trained_at` — one tuple (`MODEL_ARTIFACTS_COLUMNS`) is read
  by the DDL, `artifact_rows()` and the tests, so the three cannot drift.
* **Bias probe bands** — `> 1.5` → `over_credit`, `< 0.67` → `under_count`, else
  `consistent`; measured values above are sane.
* **Constants** — `learn.py` contains no literal `14`/`2` (comments only); both flow from
  `module.LMAX_DAYS` / `module.SEASONALITY_FOURIER_MODES` via `build_mmm()`'s defaults. The
  built model reports `yearly_seasonality = 2` and `GeometricAdstock(l_max=14)`.

### 7. DDL parses and matches the SDD

Parsed with `sqlglot` (BigQuery dialect): one `CREATE` statement, 11 columns, names **and**
types in the SDD's order (`STRING, STRING, FLOAT64 ×5, INT64, STRING, BOOL, TIMESTAMP`),
`PARTITION BY DATE(trained_at)`, `CLUSTER BY run_id, channel`,
`CREATE TABLE IF NOT EXISTS` so the first run bootstraps itself.

`ATTRIBUTION_SQL` also parses as BigQuery and references only columns that
`learn-database.md` says exist (`attribution_status, campaign_id, booking_number, date,
contribution_margin, booking_created_at_source`), with `DISTINCT` on both the CTE and the
projection so one booking cannot be counted twice.

### 8. Entry point

`engine/jobs/mmm-learn/main.py` imports `learn` after putting `engine/src` on `sys.path`
and calls `learn.main()`; it contains no `NotImplementedError` (`grep -rn NotImplementedError
engine/` → none). `learn.main()` converts any exception into exit code 1. Verified in the
built image (see BUG 1/2 proofs).

### 9. Empty / degenerate anchor

`learn.run()` with an **empty** attribution table completes: 0 calibration rows, all 9
rows `attribution_n = 0`, `bias_direction = unmeasured`, model + trace + metadata +
`latest.json` all written, exit 0. So an upstream attribution outage does not stop the
model from landing (it just loses the anchor). Covered by
`test_run_finishes_uncalibrated_when_the_anchor_has_no_evidence`.

---

## (c) What I could NOT verify

1. **Nothing against live BigQuery or GCS.** Test mode: no project access was used, no table
   read, no object written. `load_attribution`, `write_model_artifacts` and
   `save_artifacts` were exercised with fakes (and a binary-safe fake for `model.nc`), plus
   static SQL parsing. In particular **`INSERT INTO model_artifacts` was never executed**:
   the DDL parses and the payload is JSON-safe (no numpy scalars — asserted by
   `json.dumps(rows)`), but BigQuery's streaming insert and the `TIMESTAMP`-as-string
   conversion are unproven end to end.
2. **A production-sized MCMC fit** (≈1,100 days × 9 channels, default `draws=1000,
   tune=1000, chains=4`) was **not** run — that is the ≥1 h, 4 GiB/4 CPU case the SDD sizes
   for. I ran 150 days / 300 draws and MAP fits; convergence diagnostics (`rhat`, ESS) on
   the real data are still unknown.
3. **Real attribution data.** The 3 `attributed_profit_per_dollar` values, the real
   `sigma` spread and hence the real `bias_direction` are unmeasured here. The probe
   *mechanism* works; its *verdict* is a fact about the business, not a fact about the code.
4. **The `sigma` ↔ likelihood scale.** `SYSTEMATIC_SIGMA`/`SAMPLING_SIGMA` are defined on a
   **log** scale, but `add_attribution_calibration` hands them to the library's default
   **Normal-on-ratio** likelihood. With `sigma ≈ 0.50` and `cost_per_target ≈ 1.6`, a
   3σ band is ±1.5 ratio units, i.e. it permits negative ROAS — the library's own docs call
   a Normal on a ratio "a floor, not a ceiling". The SDD says a `LogNormal` is "an option
   for log-scale relative error — verify at build-start"; passing `sigma = s·t` (log-scale
   SE × the target) is the documented conversion. **I did not change this** — it alters the
   fit's semantics and is the SDD owner's call, not a defect I can call on my own.
5. **`mmm-act`'s Dockerfile and entry point** have the same two packaging defects
   (identical Dockerfile; `main.py`'s `here.parents[2]` is inside a function, so it raises
   `IndexError` when called from `/app`). That is the act job — reported, not touched.
6. **Six pre-existing failures elsewhere in `engine/tests`** (`test_grain.py` ×2,
   `test_safety.py` ×4) are unrelated to the learn job: they read
   `REPO_ROOT/"system-design-doc-v1.md"` where `REPO_ROOT` is `engine/`, but the SDD lives
   at the repo root, so they die with `FileNotFoundError`. Same 6 fail on an untouched
   clone; left for their owners.

```
$ python -m pytest engine/tests -q
6 failed, 184 passed, 11 skipped in 3.10s
# before my changes: 6 failed, 179 passed, 10 skipped  ← identical 6
```

---

## (d) Knowledge learned (gotchas for the next engineer)

* **Test the layout production runs in, not the layout the checkout has.** Two of the three
  bugs here were invisible to a green suite because every test imported `main.py` from
  `engine/jobs/mmm-learn/`. If you add a job, add one test that compiles/imports its
  entry point under the *container's* path.
* **`pymc-marketing` ≥1.5 differences that bite (all already handled in the code — do not
  "simplify" them away):**
  * `fit` **reuses** the built graph; that is the only reason a calibration added before
    `fit` survives. `build_model` must come first — `add_cost_per_target_calibration`
    raises `RuntimeError("Model must be built before adding calibration")` otherwise, and
    `MMM._prepare_fit` refuses fit data whose `date` labels differ from the calibrated
    graph's.
  * the saturation curvature is **`saturation_lam`** (older: `saturation_lambda`) — reading
    the wrong name silently NULLs `saturation_param` on every row (the reader probes both).
  * `mmm.incrementality` is a **property**: a failing evaluator raises from the `getattr`,
    not from the call, so the probe guards both (otherwise a fit dies in the bias probe).
  * `fit(method="map")` returns a chain-but-one-draw posterior: `coefficient_ci_low ==
    coefficient_ci_high`. Good for a fast test, useless as a credible interval — use
    `method="mcmc"` with small draws when you want intervals.
  * `MMM.save()`/`load()` are **netCDF only** in 1.5 (no `.json` sidecar any more);
    `pymc-marketing` hard-depends on `h5netcdf`, so `model.nc` writes even without
    `netCDF4`. The model file for 9 channels / 200 days is ~150 KB.
* **The blind-channel rule (b) can never fire with the real model.** `diagnose_channel_
  identifiability` flags a channel whose 95 % CI of `saturation_beta` spans zero, but
  `saturation_beta` has a **positive-support prior** (min posterior value observed:
  2.7e-4), so the interval cannot include zero. In practice the diagnostic is carried
  entirely by the spend-variance rule (< 5 distinct non-zero values). If you want rule (b)
  to bite, test the original-scale contribution (`channel_contribution_original_scale`)
  instead — that one can span zero. Not changed here: the code implements the SDD as
  written and the inert rule does no harm.
* **A zero-variance channel gets a wild coefficient** (CTB recovered "7×" its truth in one
  MCMC run, "2.4 ppd" in a MAP run, and swung 0.37 → 2.42 between fits). It is *always*
  flagged, so `act` holds it — but do not read a CTB coefficient as information, ever.
* **Trace channels are noisy, and that is by design.** With n = 2 attributed bookings the
  anchor is a near-no-op (`sigma = 0.87`); Wine Tours/Winery Tour came out 2–7× off under
  MAP and settled under MCMC. Judge the fit on the four channels with ≥ 88 bookings.
* **`trained_at` is the run's *start* time** (taken from `now` at the top of `run()`), while
  SDD §8 says "when the fit completed". Harmless in practice (minutes to an hour on a
  bi-weekly job, and `DATE(trained_at)` partitioning only shifts at a midnight boundary),
  but it is a doc/code nuance, not a measurement — left as-is.
* **Attribution SQL is `DISTINCT` twice on purpose** (one row per GA4 transaction, a booking
  can carry several): without it a booking's margin is counted twice and every
  `cost_per_target` inflates.
* **`attribution_n` counts joined rows, not distinct bookings** (`int(len(bookings))`). If a
  booking ever produces two rows in `daily_contribution_margin` (its grain includes
  `brand_id`), `n` over-counts slightly and `sigma` is marginally tighter than the evidence
  warrants. Not worth a change today; worth remembering if multi-brand bookings appear.
* **The `test_learn.py` fakes are text-only.** `FakeStorage`/`FakeBlob` read uploaded files
  with `read_text()`, so a *real* `model.nc` raises `UnicodeDecodeError` — that is why
  `test_learn_offline_fit.py` carries its own binary-safe fake. Keep that in mind before
  assuming the fake storage exercises the upload.

---

## Handoff to `act` / T2 (learn-SDD §8, "half 1")

`learn` writes, in this order — **artifacts → `model_artifacts` rows → pointer last**, so
`act` can never see a pointer naming a run whose record is missing:

1. **GCS objects** under `gs://darpa-mmm-artifacts/` (bucket `DARPA_ARTIFACT_BUCKET`):
   | object | content |
   |---|---|
   | `mmm/artifacts/<run_id>/model.nc` | `bytes` — the fitted MMM, written by `MMM.save` (netCDF/DataTree) |
   | `mmm/artifacts/<run_id>/trace.nc` | `bytes` — `mmm.idata.to_netcdf`; upload failure is a warning, never a failed run |
   | `mmm/artifacts/<run_id>/metadata.json` | JSON `{run_id:str, trained_at:str, channels:[str], channel_stats:{channel:{coefficient, coefficient_ci_low, coefficient_ci_high, saturation_param, adstock_param}}, model_artifacts:[row]}` |
   | `mmm/latest.json` | the pointer — see below |
2. **`latest` pointer** (`mmm/latest.json`, `application/json`):
   ```json
   {"run_id": "mmm-20261130T080000Z", "trained_at": "2026-11-30T08:00:00Z",
    "model": "gs://…/mmm/artifacts/<run_id>/model.nc", "trace": "…/trace.nc",
    "metadata": "…/metadata.json", "prefix": "gs://…/mmm/artifacts/<run_id>"}
   ```
   `run_id` is `mmm-YYYYMMDDTHHMMSSZ` (`make_run_id`); it matches `decide._RUN_ID_RE`
   (`^[A-Za-z0-9][A-Za-z0-9._:-]*$`) and `decide._parse_pointer` accepts the document
   verbatim (checked). `decide.GcsArtifactStore` looks for `mmm/latest.json` (then
   `mmm/latest`), and for `model.nc` (then `model.pkl`) under the same prefix — all agree.
3. **`darpa-pipeline.darpa.model_artifacts`**, 9 rows per run (one per channel), 11 columns:
   `run_id STRING, channel STRING, coefficient FLOAT64, coefficient_ci_low FLOAT64,
   coefficient_ci_high FLOAT64, saturation_param FLOAT64, adstock_param FLOAT64,
   attribution_n INT64, bias_direction STRING, identifiable BOOL, trained_at TIMESTAMP`.
   `decide.BigQueryModelArtifacts.channel_summary()` selects exactly
   `channel, coefficient, identifiable, attribution_n, trained_at` for `run_id` — all
   present. Values are JSON-safe (Python floats/ints/bools; NaN → `None`).
   `bias_direction ∈ {consistent, over_credit, under_count, unmeasured}` (the SDD's prose
   wrote them hyphenated; the code uses underscores — no consumer reads them).

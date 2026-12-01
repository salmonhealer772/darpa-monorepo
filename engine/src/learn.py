"""learn.py — the ``darpa-mmm-learn`` job: fit the MMM and record what it learned.

One run does exactly this, in this order:

    X, y  = features.build_features()            # spend/day + margin/day
    y     = align_target(y, X)                   # fit() refuses a mismatched index
    mmm   = module.build_mmm()                   # adstock 14d, seasonality 2, 9 channels
    mmm.build_model(X, y)                        # the graph a calibration attaches to
    cal   = module.add_attribution_calibration(mmm, X, attributed)
    mmm.fit(X, y)                                # MCMC — the 4 GiB / 4 CPU step
    blind = module.diagnose_channel_identifiability(mmm, X)
    ...   save model + trace to GCS, write ``model_artifacts`` one row per channel

``build_model`` sits between ``build_mmm`` and the calibration because
PyMC-Marketing's ``add_cost_per_target_calibration`` *adds a likelihood to an
existing graph* — it raises ``RuntimeError("Model must be built before adding
calibration")`` otherwise. ``fit`` then reuses that built model (it only builds
when ``self.model`` is missing), so the calibration survives into the fit
instead of being thrown away by a rebuild.

This job never touches money, Google Ads, or any source table. It reads four
BigQuery tables, writes GCS artifacts + the ``latest`` pointer, and appends
``darpa.model_artifacts``. Moving budget is ``act``'s job.

Contracts this file implements (``engine/architecture/learn-SDD.md`` §6–§8):

  * ``calibration = (channel, cost_per_target, sigma)`` where ``cost_per_target``
    is attributed profit-per-dollar and ``sigma`` floors at the systematic bias.
  * ``bias_direction`` per channel from the probe, measured against the model's
    own profit-per-dollar (not against ``saturation_beta``, which lives on the
    library's max-abs-scaled space and is not a profit-per-dollar quantity).
  * ``identifiable`` False for a channel with no spend variance or a coefficient
    whose 95% interval spans zero; ``attribution_n`` 0 for a channel the model
    had to infer.
  * ``model_artifacts`` columns exactly as §8 states them.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

try:  # flat layout: §6 puts src/ on sys.path
    import module  # type: ignore[no-redef]
except ImportError:  # imported as a package (engine.src.learn)
    from . import module  # type: ignore[no-redef]

log = logging.getLogger("darpa.learn")

# --------------------------------------------------------------------------- #
# Configuration — every number here is named in the SDD.
# --------------------------------------------------------------------------- #
BQ_PROJECT = os.environ.get("BQ_PROJECT", "darpa-pipeline")
BQ_DATASET = os.environ.get("BQ_DATASET", "darpa")

#: Where the fitted model, its trace and the ``latest`` pointer live (§8).
ARTIFACT_BUCKET = os.environ.get("DARPA_ARTIFACT_BUCKET", "darpa-mmm-artifacts")
ARTIFACT_PREFIX = "mmm/artifacts"
LATEST_POINTER = "mmm/latest.json"

MODEL_ARTIFACTS_TABLE = f"{BQ_PROJECT}.{BQ_DATASET}.model_artifacts"

#: §8's column list, in order. The DDL, :func:`artifact_rows` and the tests all
#: read this one tuple, so a schema change cannot land in only one of the three.
MODEL_ARTIFACTS_COLUMNS: tuple[str, ...] = (
    "run_id",
    "channel",
    "coefficient",
    "coefficient_ci_low",
    "coefficient_ci_high",
    "saturation_param",
    "adstock_param",
    "attribution_n",
    "bias_direction",
    "identifiable",
    "trained_at",
)

#: §8 schema, verbatim. ``CREATE TABLE IF NOT EXISTS`` so the first run
#: bootstraps itself, like ``bq.py``'s DDL.
MODEL_ARTIFACTS_DDL = f"""
CREATE TABLE IF NOT EXISTS `{MODEL_ARTIFACTS_TABLE}` (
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
) PARTITION BY DATE(trained_at) CLUSTER BY run_id, channel
"""

#: The bias probe's bands (§6). Above 1.5 the attribution over-credits
#: (selection bias dominates) and next fit's calibration widens; below 0.67 it
#: under-counts (gclid loss / offline bookings) and next fit's tightens; in
#: between the two evidence sources agree and ``SYSTEMATIC_SIGMA`` is left alone.
OVER_CREDIT_RATIO = 1.5
UNDER_COUNT_RATIO = 0.67

#: ``bias_direction`` values written to ``model_artifacts``.
OVER_CREDIT = "over_credit"
UNDER_COUNT = "under_count"
CONSISTENT = "consistent"
UNMEASURED = "unmeasured"

#: SQL for the attribution anchor: the attribution table (attributed rows only)
#: joined to the margin ledger, with the fake-timestamp blacklist applied so the
#: attribution window's dates are real booking-created dates.
#:
#: ``DISTINCT`` because the attribution grain is one row per GA4 transaction and
#: a booking can carry more than one; without it a booking's margin would be
#: counted twice and every ``cost_per_target`` would be inflated.
ATTRIBUTION_SQL = f"""
WITH att AS (
  SELECT DISTINCT campaign_id, booking_number
  FROM `{BQ_PROJECT}.{BQ_DATASET}.clientco_booking_google_ads_attribution`
  WHERE attribution_status = 'attributed'
)
SELECT DISTINCT
  att.campaign_id,
  att.booking_number,
  m.date,
  m.contribution_margin
FROM att
JOIN `{BQ_PROJECT}.{BQ_DATASET}.daily_contribution_margin` AS m
  USING (booking_number)
WHERE m.booking_created_at_source != 'derived_min_ingested_at'
"""


# --------------------------------------------------------------------------- #
# Small pure helpers (unit-tested; no pandas/MCMC needed to reason about them).
# --------------------------------------------------------------------------- #
def make_run_id(now: datetime | None = None) -> str:
    """A sortable, unique run id: ``mmm-YYYYMMDDTHHMMSSZ``."""
    now = now or datetime.now(timezone.utc)
    return f"mmm-{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"


def artifact_paths(run_id: str, bucket: str | None = None) -> dict[str, str]:
    """The GCS URIs one run writes (§8).

    Args:
        run_id: This run's id.
        bucket: Bucket name; defaults to :data:`ARTIFACT_BUCKET`.

    Returns:
        ``{model, trace, metadata, prefix, latest}`` as ``gs://`` URIs.
    """
    bucket = bucket or ARTIFACT_BUCKET
    prefix = f"gs://{bucket}/{ARTIFACT_PREFIX}/{run_id}"
    return {
        "model": f"{prefix}/model.nc",
        "trace": f"{prefix}/trace.nc",
        "metadata": f"{prefix}/metadata.json",
        "prefix": prefix,
        "latest": f"gs://{bucket}/{LATEST_POINTER}",
    }


def bias_direction(ratio: float | None) -> str:
    """Map the probe's attributed÷model ratio to a ``bias_direction`` (§6).

    Args:
        ratio: ``attributed_profit_per_dollar / model_profit_per_dollar``, or
            None/NaN when either side is unavailable.

    Returns:
        :data:`OVER_CREDIT`, :data:`UNDER_COUNT`, :data:`CONSISTENT` or
        :data:`UNMEASURED`.
    """
    if ratio is None:
        return UNMEASURED
    try:
        ratio = float(ratio)
    except (TypeError, ValueError):
        return UNMEASURED
    if ratio != ratio:  # NaN — no comparable model quantity
        return UNMEASURED
    if ratio > OVER_CREDIT_RATIO:
        return OVER_CREDIT
    if ratio < UNDER_COUNT_RATIO:
        return UNDER_COUNT
    return CONSISTENT


def attribution_counts(attributed, channels: Iterable[str]) -> dict[str, int]:
    """Attributed booking count per channel — the anchor's evidence weight.

    Args:
        attributed: The joined attribution frame (``campaign_id`` column).
        channels: The model's channels, in model order.

    Returns:
        ``{channel: n}`` with 0 for a channel that has no attributed bookings.
    """
    counts = {str(c): 0 for c in channels}
    if attributed is None or "campaign_id" not in getattr(attributed, "columns", []):
        return counts
    for channel, n in attributed["campaign_id"].astype(str).value_counts().items():
        if str(channel) in counts:
            counts[str(channel)] = int(n)
    return counts


def bias_directions(calibration, model_ppd: Mapping[str, float]) -> dict[str, str]:
    """One probe verdict per *calibrated* channel.

    Args:
        calibration: The frame returned by ``module.add_attribution_calibration``
            (``channel``, ``cost_per_target``, ``sigma``). Empty when nothing
            was anchored.
        model_ppd: The model's own profit-per-dollar per channel.

    Returns:
        ``{channel: direction}`` for channels that had an anchor. A channel
        without an anchor gets no entry (the caller writes ``unmeasured``).
    """
    directions: dict[str, str] = {}
    if calibration is None or len(calibration) == 0:
        return directions
    for row in calibration.itertuples(index=False):
        model_value = model_ppd.get(str(row.channel))
        if model_value is None or not float(model_value) > 0:
            directions[str(row.channel)] = UNMEASURED
            continue
        directions[str(row.channel)] = bias_direction(
            float(row.cost_per_target) / float(model_value)
        )
    return directions


def artifact_rows(
    *,
    run_id: str,
    trained_at: str,
    channels: Iterable[str],
    stats: Mapping[str, Mapping[str, float | None]],
    counts: Mapping[str, int],
    directions: Mapping[str, str],
    unidentifiable: Iterable[str],
) -> list[dict[str, Any]]:
    """One ``model_artifacts`` row per channel, in §8's column order.

    Args:
        run_id: This run's id.
        trained_at: RFC3339 UTC timestamp of the fit.
        channels: The model's channels (8 campaigns + ``meta``).
        stats: ``{channel: {coefficient, coefficient_ci_low,
            coefficient_ci_high, saturation_param, adstock_param}}`` from the
            posterior.
        counts: ``{channel: attributed booking count}``.
        directions: ``{channel: bias_direction}`` from the probe.
        unidentifiable: Channels the diagnostic flagged.

    Returns:
        A list of JSON-safe dicts — one per channel, ``identifiable`` False for
        a flagged channel, ``attribution_n`` 0 where the model inferred it.
    """
    blind = {str(c) for c in unidentifiable}
    rows: list[dict[str, Any]] = []
    for channel in channels:
        channel = str(channel)
        s = stats.get(channel, {}) or {}
        rows.append(
            {
                "run_id": str(run_id),
                "channel": channel,
                "coefficient": _opt_float(s.get("coefficient")),
                "coefficient_ci_low": _opt_float(s.get("coefficient_ci_low")),
                "coefficient_ci_high": _opt_float(s.get("coefficient_ci_high")),
                "saturation_param": _opt_float(s.get("saturation_param")),
                "adstock_param": _opt_float(s.get("adstock_param")),
                "attribution_n": int(counts.get(channel, 0)),
                "bias_direction": str(directions.get(channel, UNMEASURED)),
                "identifiable": channel not in blind,
                "trained_at": str(trained_at),
            }
        )
    return rows


def latest_pointer_payload(
    *, run_id: str, trained_at: str, paths: Mapping[str, str]
) -> dict[str, Any]:
    """The ``latest`` pointer ``act`` reads instead of guessing a run id.

    Args:
        run_id: This run's id.
        trained_at: RFC3339 UTC timestamp of the fit.
        paths: Output of :func:`artifact_paths`.

    Returns:
        JSON-safe payload.
    """
    return {
        "run_id": str(run_id),
        "trained_at": str(trained_at),
        "model": paths["model"],
        "trace": paths["trace"],
        "metadata": paths["metadata"],
        "prefix": paths["prefix"],
    }


def _opt_float(value) -> float | None:
    """``float(value)`` or None — keeps NaN/None out of a FLOAT64 column."""
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if value != value:
        return None
    return value


def _spend_frame(X, date_column: str = "date"):
    """Return ``X`` with a real ``date`` column.

    ``features.build_features`` returns the date as the **index**;
    PyMC-Marketing's ``build_model``/calibration want it as a column.
    """
    import pandas as pd

    out = X.copy()
    if date_column not in out.columns:
        out = out.reset_index()
        if date_column not in out.columns:
            out = out.rename(columns={out.columns[0]: date_column})
    out[date_column] = pd.to_datetime(out[date_column])
    return out.sort_values(date_column).reset_index(drop=True)


def align_target(y, X_frame, date_column: str = "date"):
    """Return ``y`` on ``X_frame``'s index, in ``X_frame``'s date order.

    pymc-marketing refuses a fit whose ``X`` and ``y`` indexes differ
    (``ValueError: Index of X and y must match``), and :func:`_spend_frame`
    materialises the date column as a positional index — so the target has to be
    re-keyed onto it. ``features.build_features`` aligns ``X`` and ``y`` on the
    same dates, so this is a re-index, never an interpolation: a day of ``X``
    with no ``y`` is an error, not a zero.

    Args:
        y: Target as returned by ``features`` (index = date) or already
            positional.
        X_frame: The frame :func:`_spend_frame` returned.
        date_column: Name of the date column in ``X_frame``.

    Returns:
        A ``Series`` whose index equals ``X_frame.index``, values unchanged.

    Raises:
        ValueError: ``y`` covers different days than ``X_frame``, or the two
            have different lengths with no date index to align on.
    """
    import pandas as pd

    series = y if isinstance(y, pd.Series) else pd.Series(y)
    if series.index.equals(X_frame.index):
        return series

    if isinstance(series.index, pd.DatetimeIndex):
        by_date = pd.Series(series.to_numpy(), index=series.index)
        wanted = pd.to_datetime(X_frame[date_column])
        aligned = by_date.reindex(wanted)
        if aligned.isna().any():
            missing = wanted[aligned.isna().to_numpy()]
            raise ValueError(
                "y has no value for "
                f"{len(missing)} day(s) of X (first: {missing.iloc[0].date()}) — "
                "features must return X and y aligned on date"
            )
        return pd.Series(aligned.to_numpy(), index=X_frame.index, name=series.name)

    if len(series) != len(X_frame):
        raise ValueError(
            f"y has {len(series)} rows and X has {len(X_frame)} — no date index "
            "to align them on"
        )
    return pd.Series(series.to_numpy(), index=X_frame.index, name=series.name)


# --------------------------------------------------------------------------- #
# BigQuery: the anchor's input, and the model_artifacts output table.
# --------------------------------------------------------------------------- #
def load_attribution(bq_client=None):
    """Read the attribution anchor: campaign → booking → margin.

    Args:
        bq_client: Optional ``bigquery.Client`` (tests inject a fake).

    Returns:
        DataFrame with ``campaign_id``, ``booking_number``, ``date``,
        ``contribution_margin``.
    """
    if bq_client is None:
        from google.cloud import bigquery

        bq_client = bigquery.Client(project=BQ_PROJECT)
    return bq_client.query(ATTRIBUTION_SQL).to_dataframe()


def write_model_artifacts(rows: Iterable[Mapping[str, Any]], bq_client=None) -> int:
    """Create ``model_artifacts`` if needed and append one row per channel (§8).

    Args:
        rows: Output of :func:`artifact_rows`.
        bq_client: Optional ``bigquery.Client`` (tests inject a fake).

    Returns:
        Number of rows sent.

    Raises:
        RuntimeError: BigQuery refused the insert; the run must not report
            success with no record of what it learned.
    """
    if bq_client is None:
        from google.cloud import bigquery

        bq_client = bigquery.Client(project=BQ_PROJECT)

    bq_client.query(MODEL_ARTIFACTS_DDL).result()
    errors = bq_client.insert_rows_json(MODEL_ARTIFACTS_TABLE, [dict(r) for r in rows])
    if errors:
        raise RuntimeError(f"model_artifacts insert failed: {errors}")
    log.info("wrote %d model_artifacts rows to %s", len(rows), MODEL_ARTIFACTS_TABLE)
    return len(rows)


# --------------------------------------------------------------------------- #
# The posterior: what the fit actually learned.
# --------------------------------------------------------------------------- #
_COEFFICIENT_VAR = "saturation_beta"
#: The saturation curvature variable is ``saturation_lam`` in pymc-marketing 1.5
#: (it was ``saturation_lambda`` earlier). Both names are probed so a pin bump
#: cannot silently NULL ``saturation_param`` on every row of ``model_artifacts``.
_SATURATION_VARS = ("saturation_lam", "saturation_lambda")
_ADSTOCK_VAR = "adstock_alpha"


def posterior_channel_stats(mmm, *, level: float = 0.95) -> dict[str, dict[str, Any]]:
    """Per-channel posterior summaries for ``model_artifacts``.

    ``coefficient`` is the posterior mean of ``saturation_beta`` (the library's
    channel effect), with its ``level`` credible interval; ``saturation_param``
    is ``saturation_lambda`` and ``adstock_param`` is ``adstock_alpha``. A
    variable a differently-parametrised model does not carry is reported as
    None rather than invented.

    Args:
        mmm: The fitted MMM.
        level: Two-sided credible level for the interval.

    Returns:
        ``{channel: {coefficient, coefficient_ci_low, coefficient_ci_high,
        saturation_param, adstock_param}}``.
    """
    idata = getattr(mmm, "idata", None)
    posterior = getattr(idata, "posterior", None)
    if posterior is None:
        raise RuntimeError("no posterior — call mmm.fit() before reading the artifacts")
    if _COEFFICIENT_VAR not in posterior:
        raise ValueError(
            f"fitted model has no {_COEFFICIENT_VAR!r} — cannot record a channel "
            f"coefficient (found: {sorted(posterior.data_vars)})"
        )

    draws = posterior[_COEFFICIENT_VAR]
    channels = [str(c) for c in draws.coords["channel"].values]
    sample_dims = [d for d in draws.dims if d != "channel"]
    tail = (1.0 - float(level)) / 2.0
    bounds = draws.quantile([tail, 1.0 - tail], dim=sample_dims).values
    means = draws.mean(dim=sample_dims).values

    def per_channel(*variables: str) -> dict[str, float] | None:
        """Posterior mean per channel for the first variable present, else None."""
        variable = next((name for name in variables if name in posterior), None)
        if variable is None:
            log.warning(
                "posterior has none of %s — leaving that column NULL", list(variables)
            )
            return None
        values = posterior[variable].mean(dim=sample_dims).values
        return {c: float(values[i]) for i, c in enumerate(channels)}

    saturation = per_channel(*_SATURATION_VARS)
    adstock = per_channel(_ADSTOCK_VAR)

    stats: dict[str, dict[str, Any]] = {}
    for i, channel in enumerate(channels):
        stats[channel] = {
            "coefficient": float(means[i]),
            "coefficient_ci_low": float(bounds[0][i]),
            "coefficient_ci_high": float(bounds[1][i]),
            "saturation_param": None if saturation is None else saturation.get(channel),
            "adstock_param": None if adstock is None else adstock.get(channel),
        }
    return stats


def model_profit_per_dollar(mmm) -> dict[str, float]:
    """The model's own profit-per-dollar per channel (its implied ROAS).

    This is the quantity the attributed profit-per-dollar is comparable to. The
    bias probe needs that comparison: ``saturation_beta`` lives on PyMC-
    Marketing's max-abs-scaled space where a "per dollar" reading is meaningless,
    so a ratio against it would flag every channel over-credited forever.

    Uses the library's incrementality evaluator (incremental contribution ÷
    spend over the whole window). Any failure returns ``{}`` — the probe then
    records ``unmeasured`` rather than inventing a direction. ``incrementality``
    is a *property* on the library's MMM, so its failure surfaces from the
    ``getattr`` itself, not from the call below it: both are guarded.

    Args:
        mmm: The fitted MMM.

    Returns:
        ``{channel: profit per dollar}`` (empty when it cannot be computed).
    """
    try:
        incrementality = getattr(mmm, "incrementality", None)
    except Exception as exc:  # noqa: BLE001 — a probe must never kill the fit
        log.warning("model has no usable incrementality evaluator (%s) — bias probe unmeasured", exc)
        return {}
    if incrementality is None:
        log.warning("model has no incrementality evaluator — bias probe unmeasured")
        return {}
    try:
        ratio = incrementality.contribution_over_spend(frequency="all_time")
        sample_dims = [d for d in ratio.dims if d != "channel"]
        means = ratio.mean(dim=sample_dims)
        channels = [str(c) for c in ratio.coords["channel"].values]
        return {c: float(means.values[i]) for i, c in enumerate(channels)}
    except Exception as exc:  # noqa: BLE001 — a probe must never kill the fit
        log.warning("bias probe could not read the model ratio: %s", exc)
        return {}


# --------------------------------------------------------------------------- #
# GCS: model + trace + metadata + the latest pointer.
# --------------------------------------------------------------------------- #
def save_artifacts(
    mmm,
    run_id: str,
    *,
    trained_at: str,
    stats: Mapping[str, Mapping[str, Any]] | None = None,
    rows: Iterable[Mapping[str, Any]] | None = None,
    bucket: str | None = None,
    storage_client=None,
) -> dict[str, str]:
    """Upload the fitted model, its trace, and a metadata summary for this run.

    The ``latest`` pointer is *not* written here — :func:`publish_latest_pointer`
    does that as the final step, after ``model_artifacts`` has been appended.

    Args:
        mmm: The fitted MMM.
        run_id: This run's id.
        trained_at: RFC3339 UTC timestamp.
        stats: Posterior summary to embed in ``metadata.json``.
        rows: The ``model_artifacts`` rows to embed in ``metadata.json``.
        bucket: Override the artifact bucket.
        storage_client: Optional ``google.cloud.storage.Client`` (tests inject
            a fake).

    Returns:
        :func:`artifact_paths` for this run.
    """
    if storage_client is None:
        from google.cloud import storage

        storage_client = storage.Client(project=BQ_PROJECT)
    bucket_name = bucket or ARTIFACT_BUCKET
    paths = artifact_paths(run_id, bucket_name)

    def upload(local_path: str, uri: str) -> None:
        blob_name = uri.split(f"gs://{bucket_name}/", 1)[1]
        storage_client.bucket(bucket_name).blob(blob_name).upload_from_filename(local_path)
        log.info("uploaded %s", uri)

    with tempfile.TemporaryDirectory(prefix="darpa-mmm-") as tmp:
        model_path = os.path.join(tmp, "model.nc")
        mmm.save(model_path)
        upload(model_path, paths["model"])

        # The model file already holds the posterior; the trace is written as
        # its own object for inspection and is not allowed to fail the run.
        trace_path = os.path.join(tmp, "trace.nc")
        try:
            mmm.idata.to_netcdf(trace_path)
            upload(trace_path, paths["trace"])
        except Exception as exc:  # noqa: BLE001
            log.warning("trace upload skipped (%s) — model.nc carries the posterior", exc)

        metadata = {
            "run_id": run_id,
            "trained_at": trained_at,
            "channels": list(stats.keys()) if stats else [],
            "channel_stats": {k: {kk: _opt_float(vv) for kk, vv in v.items()} for k, v in (stats or {}).items()},
            "model_artifacts": [dict(r) for r in (rows or [])],
        }
        meta_path = os.path.join(tmp, "metadata.json")
        with open(meta_path, "w", encoding="utf-8") as handle:
            json.dump(metadata, handle, indent=2, sort_keys=True)
        upload(meta_path, paths["metadata"])

    return paths


def publish_latest_pointer(
    paths: Mapping[str, str],
    *,
    run_id: str,
    trained_at: str,
    bucket: str | None = None,
    storage_client=None,
) -> str:
    """Point ``act`` at this run — the **last** write of a successful fit.

    Published only after the model artifacts and the ``model_artifacts`` rows
    exist, so a pointer never names a run whose record is missing.

    Args:
        paths: Output of :func:`artifact_paths` for this run.
        run_id: This run's id.
        trained_at: RFC3339 UTC timestamp.
        bucket: Override the artifact bucket.
        storage_client: Optional GCS client (tests inject a fake).

    Returns:
        The ``latest`` pointer's ``gs://`` URI.
    """
    if storage_client is None:
        from google.cloud import storage

        storage_client = storage.Client(project=BQ_PROJECT)
    bucket_name = bucket or ARTIFACT_BUCKET
    pointer = json.dumps(
        latest_pointer_payload(run_id=run_id, trained_at=trained_at, paths=paths),
        indent=2,
        sort_keys=True,
    )
    storage_client.bucket(bucket_name).blob(LATEST_POINTER).upload_from_string(
        pointer, content_type="application/json"
    )
    log.info("latest pointer -> %s", paths["latest"])
    return paths["latest"]


# --------------------------------------------------------------------------- #
# The run.
# --------------------------------------------------------------------------- #
def run(
    *,
    bq_client=None,
    storage_client=None,
    artifact_bucket: str | None = None,
    now: datetime | None = None,
    feature_builder=None,
    model_factory=None,
    fit_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Fit the model end to end and persist what it learned (§0 of the SDD).

    Args:
        bq_client: Optional BigQuery client (the anchor + the artifacts table).
        storage_client: Optional GCS client (the model artifacts).
        artifact_bucket: Override :data:`ARTIFACT_BUCKET`.
        now: Override "now" (run id + ``trained_at``).
        feature_builder: Override ``features.build_features`` (tests / backfills).
        model_factory: Override ``module.build_mmm`` (tests).
        fit_kwargs: Sampler kwargs forwarded to ``mmm.fit`` (draws, tune, chains,
            cores, random_seed, ...). Left to PyMC-Marketing's defaults when None.

    Returns:
        A summary dict: ``run_id``, ``trained_at``, ``channels``, the artifact
        paths, ``calibration`` rows, ``identifiability`` verdict, and the
        ``model_artifacts`` rows written.
    """
    started = now or datetime.now(timezone.utc)
    run_id = make_run_id(started)
    trained_at = f"{started.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"

    if feature_builder is None:
        try:
            import features  # type: ignore[no-redef]
        except ImportError:
            from . import features  # type: ignore[no-redef]
        feature_builder = features.build_features
    model_factory = model_factory or module.build_mmm

    # 1. features: X (spend/channel/day), y (margin/day, fake timestamps excluded)
    X, y = feature_builder()
    X_frame = _spend_frame(X)
    y_fit = align_target(y, X_frame)
    channels = [c for c in X_frame.columns if c != "date"]
    log.info("features: %d days x %d channels", len(X_frame), len(channels))

    # 2. the model, exactly as module.build_mmm fixes it (14d adstock, 2 modes)
    mmm = model_factory(channel_columns=channels)

    # 3. build the graph, then anchor it to the direct attribution evidence
    mmm.build_model(X_frame, y_fit)
    attributed = load_attribution(bq_client=bq_client)
    calibration = module.add_attribution_calibration(mmm, X_frame, attributed)
    log.info(
        "attribution anchor on %d channel(s): %s",
        len(calibration),
        sorted(calibration["channel"].tolist()) if len(calibration) else [],
    )

    # 4. the heavy step
    mmm.fit(X_frame, y_fit, **dict(fit_kwargs or {}))
    log.info("fit complete: %s", run_id)

    # 5. what the data can and cannot identify
    unidentifiable = module.diagnose_channel_identifiability(mmm, X_frame)
    if unidentifiable:
        log.warning("unidentifiable channel(s), act will hold them read-only: %s",
                    sorted(unidentifiable))

    # 6. summarize the posterior, probe the anchor's bias direction
    stats = posterior_channel_stats(mmm)
    ppd = model_profit_per_dollar(mmm)
    counts = attribution_counts(attributed, channels)
    directions = bias_directions(calibration, ppd)

    rows = artifact_rows(
        run_id=run_id,
        trained_at=trained_at,
        channels=channels,
        stats=stats,
        counts=counts,
        directions=directions,
        unidentifiable=unidentifiable,
    )

    # 7. persist: model artifacts, then the record, then the pointer (last, so
    #    act never learns of a run whose model_artifacts rows are missing)
    paths = save_artifacts(
        mmm,
        run_id,
        trained_at=trained_at,
        stats=stats,
        rows=rows,
        bucket=artifact_bucket,
        storage_client=storage_client,
    )
    write_model_artifacts(rows, bq_client=bq_client)
    publish_latest_pointer(
        paths,
        run_id=run_id,
        trained_at=trained_at,
        bucket=artifact_bucket,
        storage_client=storage_client,
    )

    return {
        "run_id": run_id,
        "trained_at": trained_at,
        "channels": channels,
        "artifacts": paths,
        "calibration": calibration.to_dict(orient="records"),
        "identifiability": sorted(unidentifiable),
        "model_artifacts": rows,
    }


def main() -> int:
    """Cloud Run entry point: configure logging, run, exit non-zero on failure."""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        summary = run()
    except Exception:  # noqa: BLE001 — a failed fit must be a failed job
        log.exception("learn run failed")
        return 1
    log.info(
        "learn run %s done: %d channels, %d unidentifiable, artifacts at %s",
        summary["run_id"],
        len(summary["channels"]),
        len(summary["identifiability"]),
        summary["artifacts"]["prefix"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

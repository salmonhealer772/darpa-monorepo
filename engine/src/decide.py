"""decide — the budget plan (act job, step 2 of four).

This is the step that answers one question, once a week: **given the model
``learn`` just fitted, how much should each Google Ads campaign's daily budget
be next week?** It computes the answer, clamps every dollar through the
guardrails, and writes the result to ``darpa.decisions`` with
``status='approved'`` for ``apply`` to execute. It never writes to Google Ads.

The five moves, in order (``act-SDD.md`` §6):

(a) **Load the fitted model.** The GCS ``latest`` pointer ``learn`` published
    (``mmm/latest.json``; the one-line ``mmm/latest`` from the handoff doc is
    also read) names the run; the model object is ``mmm/artifacts/<run_id>/model.nc``
    (or the documented ``model.pkl``); ``darpa.model_artifacts`` carries the
    per-channel summary (``handoff-and-budget.md``). The model's own
    profit-per-dollar is read off the fitted model here too — that, not the
    scaled-space coefficient, is what the fresh check compares against.

(b) **The fresh-attribution check.** Read the latest attributed profit per
    dollar per channel and compare it with the model's profit per dollar. When
    the fresh number has drifted more than ``FREEZE_DRIFT_THRESHOLD`` (= 100%,
    i.e. the fresh number is >2× the model), the channel is frozen: it is kept
    out of the optimiser, held at its current budget, and a
    ``control_flags.flag_name='freeze_campaign_<id>'``, ``flag_value='true'``
    row is written. The flag *freezes* the channel — it does not override the
    model with a seven-booking estimate — and persists until the next ``learn``
    re-anchors. This runs before the scan and the clamp so the freeze applies
    to the run that detected the drift, not only to the following week.

(c) **The profit-maximising total scan.** ``module.optimize_budget`` reallocates
    a *fixed* total across channels, so to flex the total we scan a grid of
    ``PROFIT_SCAN_CANDIDATES`` (= 21) evenly-spaced totals from
    ``0.8 × total_weekly_budget`` up to ``campaign_daily_ceiling() × 7``, solve
    the split at each, and score the plan by ``predicted contribution margin −
    total spend``. The winner is kept. Profit — not spend, not margin — is the
    objective, so the plan stops adding money where the next dollar stops
    earning and never drives the total to a ceiling or a floor.

(d) **Clamp.** Every campaign's proposed daily budget goes through
    ``guardrails.clamp_budget`` (floor, ±10% per move, ±30% rolling 7-day drift,
    campaign ceiling, freeze flags), and the summed plan is held under the
    company ceiling. A campaign the model cannot identify this week is held
    flat rather than optimised (§6); so is a frozen one.

(e) **Write decisions.** One ``darpa.decisions`` row per *change* —
    ``status='approved'``, ``decision_id`` deterministic on ``(run date,
    campaign)`` so a retried run cannot double-propose the same move.

``main()`` at the bottom is the step's own entry point: the ``mmm-act`` job
(``engine/jobs/mmm-act/main.py``) locates ``src/`` and calls it.

Why a weight on units: ``total_budget`` is a **window total** (next week's
dollars). ``module.optimize_budget`` divides by window-days internally, so
nothing here pre-divides it — the returned per-channel budgets are window
totals too, and only at the clamp step (daily dollars, which is what Google Ads
and ``clamp_budget`` speak) is the window total divided by ``window_days``.

Nothing in this module touches the network at import time: BigQuery, GCS and
the model artifact all sit behind the protocols below, and the unit tests in
``src/tests/test_decide.py`` drive fakes of every one of them.

``decision_outcomes`` DDL lives in ``src/decision_outcomes_ddl.sql`` (the
``act-SDD.md`` §8 contract verbatim). ``eval.py`` also carries a superset
inline ``OUTCOMES_DDL``; the two are flagged in the .sql header rather than
silently reconciled — see ``RELEASE NOTES`` at the bottom of that file.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import math
import os
import pickle
import re
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Protocol, Sequence

try:  # imported as a package (``from src import decide``)
    from . import bq as bq_mod
    from . import campaigns as campaigns_mod
    from . import guardrails
    from . import module
except ImportError:  # imported with ``src/`` on sys.path (the engine layout)
    import bq as bq_mod  # type: ignore[no-redef]
    import campaigns as campaigns_mod  # type: ignore[no-redef]
    import guardrails  # type: ignore[no-redef]
    import module  # type: ignore[no-redef]

# --------------------------------------------------------------------------- #
# The knobs and the vocabulary (§6, §8)
# --------------------------------------------------------------------------- #

#: Candidate totals in the profit-max scan. §6 says 21 evenly-spaced points.
PROFIT_SCAN_CANDIDATES: int = 21

#: Do-not-starve floor: the scan never proposes a total below this fraction of
#: what the account currently spends per week (§6).
TOTAL_FLOOR_PCT: float = 0.80

#: Freeze when |fresh − model| / |model| exceeds this. 1.0 = "the fresh number
#: is more than 2× (or less than 0×) what the model believes" (§6).
FREEZE_DRIFT_THRESHOLD: float = 1.0

#: The optimisation window: next week, seven days.
DEFAULT_WINDOW_DAYS: int = 7

#: A move smaller than this is not a change worth a decision row (Google Ads
#: budgets are whole cents).
DEFAULT_MIN_CHANGE_USD: float = 0.01

#: Trailing window for the "fresh" attribution number. The table is refreshed
#: daily; a month keeps the per-channel sample from collapsing to zero
#: bookings and mirrors ``eval``'s scoring window.
FRESH_ATTRIBUTION_WINDOW_DAYS: int = 28

#: ``darpa.decisions.action`` for a budget change — the only action v1 proposes.
ACTION_SET_BUDGET: str = "set_budget"

#: The lifecycle status ``decide`` hands to ``apply``.
STATUS_APPROVED: str = "approved"

#: ``control_flags`` prefix for a channel frozen by the fresh check (§6).
FREEZE_FLAG_PREFIX: str = "freeze_campaign_"

#: The ``control_flags`` row that overrides the derived weekly total
#: (``handoff-and-budget.md``).
TOTAL_WEEKLY_BUDGET_OVERRIDE: str = "total_weekly_budget_override"

#: Truthy spellings accepted for a freeze flag.
_TRUTHY = frozenset({"true", "1", "yes", "on"})

#: A decision id goes into BigQuery and into URLs/logs; keep it boring.
_DECISION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")

#: A GCS run id is a UTC timestamp-ish token, never a path.
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


# --------------------------------------------------------------------------- #
# Small shared helpers
# --------------------------------------------------------------------------- #
def _as_float(value: Any) -> float:
    """Coerce a scalar (python float, numpy scalar, 0-d xarray) to ``float``.

    Args:
        value: Anything with ``__float__`` or a single-element ``.item()``.

    Returns:
        The value as a python float.

    Raises:
        TypeError: If the value cannot be read as a single number.
    """
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return float(item())
        except (TypeError, ValueError):  # pragma: no cover - exotic containers
            pass
    return float(value)


def _channel_values(budgets, channels) -> dict:
    """Read a per-channel dollar value out of whatever ``optimize_budget`` returned.

    ``module.optimize_budget`` returns an ``xarray.DataArray`` over ``channel``,
    but the scan is deliberately testable with a plain mapping, so all three
    shapes are accepted — DataArray, mapping, and a 1-D sequence in
    ``channels`` order.

    Args:
        budgets: The optimiser's allocation.
        channels: The channel names, in the model's order.

    Returns:
        ``{channel: window-total dollars}`` for every requested channel.

    Raises:
        TypeError: If the allocation cannot be read per channel.
        ValueError: If a sequence allocation does not have one value per channel.
    """
    names = [str(c) for c in channels]

    if isinstance(budgets, Mapping):
        return {name: _as_float(budgets[name]) for name in names}

    sel = getattr(budgets, "sel", None)
    if callable(sel):
        try:
            return {name: _as_float(sel(channel=name)) for name in names}
        except (KeyError, ValueError, TypeError):
            pass  # not a channel-labelled DataArray; try the flat shapes below

    values = getattr(budgets, "values", None)
    if values is not None:
        flat = [_as_float(v) for v in list(values)]
        if len(flat) != len(names):
            raise ValueError(
                f"allocation has {len(flat)} values for {len(names)} channels"
            )
        return dict(zip(names, flat))

    raise TypeError(
        "cannot read per-channel budgets from "
        f"{type(budgets).__name__!r}: expected a channel-labelled DataArray, "
        "a mapping, or a flat sequence"
    )


def predicted_margin(result) -> float:
    """Total predicted contribution margin (dollars) at an allocation.

    ``act-SDD.md`` §6 reads ``result.total_response``. **The pinned library
    does not expose it**: pymc-marketing 1.5.0's ``BudgetOptimizationResult``
    carries ``budgets``, ``scipy_result``, ``optimized_vars`` and friends —
    there is no ``total_response`` (checked against the 1.5.0 source, see
    ``test_decide.py::test_predicted_margin_falls_back_to_scipy_fun``). The
    supported fallback is the negated minimiser objective, which the library
    documents as ``objective = −utility`` (the same total response). Both paths
    are implemented so a future version that adds ``total_response`` is used
    automatically.

    Args:
        result: A ``pymc_marketing`` ``BudgetOptimizationResult`` (or a fake
            with the same two attributes).

    Returns:
        The predicted margin in dollars, positive for a plan that earns.

    Raises:
        TypeError: If the result exposes neither attribute.
    """
    total_response = getattr(result, "total_response", None)
    if total_response is not None:
        return _as_float(total_response)

    scipy_result = getattr(result, "scipy_result", None)
    fun = getattr(scipy_result, "fun", None)
    if fun is None:
        raise TypeError(
            "BudgetOptimizationResult exposes neither .total_response nor "
            ".scipy_result.fun — cannot score the candidate plan"
        )
    return -_as_float(fun)


def weekly_total_ceiling() -> float:
    """The scan's upper bound: the per-campaign daily ceiling × 7 (§6).

    The ceiling number itself is not repeated here — ``module`` is the only
    place it is read from, and ``guardrails`` the only place it is created.
    """
    return float(module.campaign_daily_ceiling()) * 7.0


def candidate_totals(
    total_weekly_budget: float,
    *,
    candidates: int = PROFIT_SCAN_CANDIDATES,
    weekly_ceiling: Optional[float] = None,
) -> tuple:
    """The evenly-spaced totals the scan tries, in dollars per week.

    ``[0.8 × total_weekly_budget, campaign_daily_ceiling() × 7]`` in
    ``candidates`` steps (§6). Totals are rounded to whole cents (what Google
    Ads can hold) and de-duplicated, so a degenerate range does not burn 21
    identical optimiser solves.

    Args:
        total_weekly_budget: The account's current weekly spend — summed daily
            budgets × 7 (or the ``total_weekly_budget_override`` flag).
        candidates: How many grid points (default 21, §6).
        weekly_ceiling: Override the upper bound (tests, or an operator
            override). Defaults to :func:`weekly_total_ceiling`.

    Returns:
        ``(totals, warnings)``: the candidate totals in ascending order, and a
        list of human-readable notes for the run log.

    Raises:
        ValueError: If the budget or the grid size is unusable, or the ceiling
            is not positive.
    """
    budget = float(total_weekly_budget)
    if not budget > 0:
        raise ValueError(f"total_weekly_budget must be positive, got {budget!r}")
    if int(candidates) < 2:
        raise ValueError(f"candidates must be >= 2, got {candidates!r}")

    ceiling = float(weekly_ceiling) if weekly_ceiling is not None else weekly_total_ceiling()
    if not ceiling > 0:
        raise ValueError(f"weekly ceiling must be positive, got {ceiling!r}")

    warnings: list = []
    floor = TOTAL_FLOOR_PCT * budget
    if floor > ceiling:
        warnings.append(
            f"total floor {floor:.2f}/week (0.8 × current {budget:.2f}) is above the "
            f"weekly ceiling {ceiling:.2f}; scanning at the ceiling only. The account "
            "is spending above the per-campaign ceiling × 7 — that needs an operator "
            "look, not a silent widen of the bounds."
        )
        floor = ceiling

    low = round(floor, 2)
    high = round(ceiling, 2)
    if high < low:  # only reachable via a sub-cent ceiling, but never invert
        low = high

    step = (high - low) / (int(candidates) - 1)
    totals: list = []
    seen: set = set()
    for index in range(int(candidates)):
        total = round(low + step * index, 2)
        if index == int(candidates) - 1:
            total = high
        if total in seen:
            continue
        seen.add(total)
        totals.append(total)

    if len(totals) < int(candidates):
        warnings.append(
            f"scan grid collapsed to {len(totals)} distinct total(s) between "
            f"{low:.2f} and {high:.2f}; the scan is degenerate for this week"
        )
    return totals, warnings


# --------------------------------------------------------------------------- #
# (a) the fitted model — GCS latest pointer + model_artifacts
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class LoadedModel:
    """The fitted model plus the per-channel summary ``decide`` needs.

    Attributes:
        run_id: The artifact run id the ``latest`` pointer named.
        model: The unpickled ``pymc_marketing`` ``MMM``.
        coefficients: ``{channel: posterior mean coefficient}`` from
            ``darpa.model_artifacts``. Missing channels are simply absent.
        identifiable: ``{channel: bool}`` — ``False`` means the ``learn``
            diagnostic could not separate the channel; ``act`` then holds it
            flat for the week (§6).
        trained_at: When the fit completed, when the summary carries it.
        profit_per_dollar: ``{channel: profit per dollar of spend}`` read off
            the fitted model itself (``model_profit_per_dollar``). This — not
            ``coefficients`` — is the model side of the fresh-attribution
            comparison; empty when the model cannot produce it.
    """

    run_id: str
    model: object
    coefficients: Mapping[str, float] = field(default_factory=dict)
    identifiable: Mapping[str, bool] = field(default_factory=dict)
    trained_at: object = None
    profit_per_dollar: Mapping[str, float] = field(default_factory=dict)


def model_profit_per_dollar(model) -> dict:
    """The model's own profit per dollar of spend, per channel.

    This is the quantity a freshly attributed ``margin / spend`` is comparable
    to — and it is **not** ``model_artifacts.coefficient``. That column is
    ``saturation_beta``, which lives on PyMC-Marketing's max-abs-scaled space
    where a per-dollar reading is meaningless (``learn.py`` says exactly this
    in ``model_profit_per_dollar``'s docstring, and builds this number for its
    own bias probe). Comparing a dollar ratio against the raw coefficient
    would report a drift of several multiples on every channel and freeze the
    whole account every week.

    Uses the library's incrementality evaluator (incremental contribution
    divided by spend over the whole window) — the same call ``learn`` makes.

    Args:
        model: A fitted MMM, or any object exposing that evaluator.

    Returns:
        ``{channel: profit per dollar}``, empty when the model cannot produce
        it (a fake in a test, an older library, a failed evaluation). The
        caller falls back to the artifact coefficient and says so.
    """
    try:
        incrementality = getattr(model, "incrementality", None)
    except Exception:  # noqa: BLE001 - a probe must never kill the plan
        return {}
    if incrementality is None:
        return {}
    try:
        ratio = incrementality.contribution_over_spend(frequency="all_time")
        sample_dims = [d for d in ratio.dims if d != "channel"]
        means = ratio.mean(dim=sample_dims)
        values = means.values
        channels = [str(c) for c in ratio.coords["channel"].values]
        return {
            channel: _as_float(values[i])
            for i, channel in enumerate(channels)
            if math.isfinite(_as_float(values[i]))
        }
    except Exception:  # noqa: BLE001 - a probe must never kill the plan
        return {}


class ArtifactStore(Protocol):
    """Where the fitted model lives (GCS in production, a dict in tests)."""

    def read_latest_run_id(self) -> str:
        """Return the run id named by the ``latest`` pointer."""
        ...

    def load_model(self, run_id: str):
        """Return the fitted model for ``run_id``."""
        ...


class ModelArtifacts(Protocol):
    """The ``darpa.model_artifacts`` summary, one row per channel."""

    def channel_summary(self, run_id: str) -> Sequence[Mapping]:
        """Return ``{channel, coefficient, identifiable, ...}`` rows."""
        ...


class ModelSource(Protocol):
    """The single call ``decide`` makes to obtain its model."""

    def load(self) -> LoadedModel:
        """Return the latest :class:`LoadedModel`."""
        ...


class GcsArtifactStore:
    """``ArtifactStore`` on GCS, reading what ``learn`` actually writes.

    The producer is ``src/learn.py``, and the two sides must agree
    (``handoff-and-budget.md``: "learn writes to these exact locations; decide
    reads from them"). As built, ``learn`` publishes:

    * pointer: ``gs://darpa-mmm-artifacts/mmm/latest.json`` — a JSON document
      (``run_id``, ``trained_at``, ``model``, ``trace``, ``metadata``,
      ``prefix``); published LAST, after the artifact and the
      ``model_artifacts`` rows exist (``learn.publish_latest_pointer``);
    * artifact: ``gs://darpa-mmm-artifacts/mmm/artifacts/<run_id>/model.nc`` —
      the fitted model saved with ``MMM.save`` (netCDF), beside ``trace.nc``
      and ``metadata.json`` (``learn.artifact_paths`` / ``save_artifacts``).

    ``handoff-and-budget.md`` still describes an earlier draft of that layout
    (a one-line ``mmm/latest`` naming a pickled ``model.pkl``). Both are read
    here — the JSON pointer first, the one-line pointer as a fallback, and
    whichever model object the pointer (or the prefix) actually holds — so a
    doc/code drift on either side cannot turn into a silent
    "no model this week". The model object is trusted, internal data written
    by our own job into a bucket only the pipeline's service accounts can
    write; do not point this class at a bucket outsiders can write.
    """

    BUCKET = "darpa-mmm-artifacts"
    #: Pointer blobs, in the order they are tried (newest layout first).
    POINTER = "mmm/latest.json"
    POINTER_CANDIDATES: tuple = ("mmm/latest.json", "mmm/latest")
    ARTIFACTS_PREFIX = "mmm/artifacts"
    #: Model objects, in the order they are tried (learn's netCDF, then the
    #: documented pickle).
    MODEL_FILENAMES: tuple = ("model.nc", "model.pkl")

    def __init__(
        self,
        bucket_name: str = BUCKET,
        pointer: Optional[str] = None,
        artifacts_prefix: str = ARTIFACTS_PREFIX,
        client=None,
        model_loader=None,
    ) -> None:
        """
        Args:
            bucket_name: GCS bucket holding the artifacts.
            pointer: A specific pointer blob to read. ``None`` (the default)
                tries :data:`POINTER_CANDIDATES` in order.
            artifacts_prefix: Prefix under which ``<run_id>/model.*`` lives.
            client: A ``google.cloud.storage.Client`` (tests inject a fake).
            model_loader: Callable ``path -> model`` used for a netCDF model
                object (default: ``pymc_marketing``'s ``MMM.load``). Injected by
                tests, which have no pymc-marketing installed.
        """
        self.bucket_name = bucket_name
        self.pointer = pointer
        self.artifacts_prefix = artifacts_prefix
        self._client = client
        self._model_loader = model_loader
        self._pointer_doc: Mapping = {}

    @property
    def bucket(self):
        """The GCS bucket handle (lazily created, so tests never get here)."""
        if self._client is None:
            from google.cloud import storage  # lazy: tests never get here

            self._client = storage.Client()
        return self._client.bucket(self.bucket_name)

    def _pointer_names(self) -> tuple:
        """Pointer blob names to try, honouring an explicit ``pointer``."""
        if self.pointer:
            return (self.pointer,)
        return tuple(self.POINTER_CANDIDATES)

    def read_latest_run_id(self) -> str:
        """Read and validate the ``latest`` pointer ``learn`` published.

        Accepts both published shapes: the JSON document ``learn`` writes today
        (``mmm/latest.json``, ``{"run_id": ...}``) and the one-line ``<run_id>``
        file ``handoff-and-budget.md`` documents (``mmm/latest``). A pointer
        that exists but is empty or holds a path is an error — reading *some*
        run would silently plan against the wrong model.

        Returns:
            The run id named by the pointer.

        Raises:
            ValueError: If no pointer exists, or the pointer it finds is empty
                or is not a plain run-id token.
        """
        missing = []
        for name in self._pointer_names():
            try:
                raw = self.bucket.blob(name).download_as_text()
            except Exception as exc:  # noqa: BLE001 - re-raised unless NotFound
                if not _blob_not_found(exc):
                    raise
                missing.append(name)
                continue
            run_id, doc = _parse_pointer(self.bucket_name, name, raw)
            self._pointer_doc = doc
            return run_id
        raise ValueError(
            f"no latest-model pointer in gs://{self.bucket_name}"
            f"({', '.join(missing)} missing) — the learn job has not published "
            "a fitted model yet, so there is nothing to decide against"
        )

    def load_model(self, run_id: str):
        """Download and load the fitted model object for ``run_id``.

        Args:
            run_id: An id returned by :meth:`read_latest_run_id` (validated
                again here so a caller-supplied id cannot escape the prefix).

        Returns:
            The fitted model (from ``model.nc`` via ``MMM.load``, or unpickled
            from ``model.pkl``).

        Raises:
            ValueError: If ``run_id`` is not a plain token, or no model object
                exists under the run's prefix.
        """
        if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id):
            raise ValueError(f"refusing unusable run id: {run_id!r}")

        missing = []
        for blob_name in self._model_blob_names(run_id):
            try:
                payload = self.bucket.blob(blob_name).download_as_bytes()
            except Exception as exc:  # noqa: BLE001 - re-raised unless NotFound
                if not _blob_not_found(exc):
                    raise
                missing.append(blob_name)
                continue
            return self._decode_model(blob_name, payload)
        raise ValueError(
            f"gs://{self.bucket_name}/{self.artifacts_prefix}/{run_id}/ holds no "
            f"model object ({', '.join(missing)} missing)"
        )

    def _model_blob_names(self, run_id: str) -> tuple:
        """Candidate model blob names for ``run_id``, pointer hint first.

        ``learn``'s pointer names the model object it wrote; when that hint is
        present and belongs to this run it is tried first, so a future filename
        change on the producer side needs no change here.
        """
        names: list = []
        prefix = f"gs://{self.bucket_name}/"
        hinted = (self._pointer_doc or {}).get("model")
        if isinstance(hinted, str) and hinted.startswith(prefix):
            tail = hinted[len(prefix):]
            if tail.startswith(f"{self.artifacts_prefix}/{run_id}/"):
                names.append(tail)
        for filename in self.MODEL_FILENAMES:
            name = f"{self.artifacts_prefix}/{run_id}/{filename}"
            if name not in names:
                names.append(name)
        return tuple(names)

    def _decode_model(self, blob_name: str, payload: bytes):
        """Turn the downloaded bytes into a model, by the object's own suffix."""
        if blob_name.lower().endswith((".pkl", ".pickle")):
            return pickle.loads(payload)
        loader = self._model_loader or _load_netcdf_model
        with tempfile.TemporaryDirectory(prefix="darpa-mmm-model-") as tmp:
            path = os.path.join(tmp, os.path.basename(blob_name) or "model.nc")
            with open(path, "wb") as handle:
                handle.write(payload)
            return loader(path)


def _blob_not_found(exc: BaseException) -> bool:
    """True when a GCS exception means "that object does not exist".

    Checked by class name and ``.code`` so this module needs no
    ``google.api_core`` import at load time (tests run without it).
    """
    if type(exc).__name__ in {"NotFound", "NotFoundError"}:
        return True
    code = getattr(exc, "code", None)
    if callable(code):
        try:
            code = code()
        except Exception:  # noqa: BLE001 - a broken code() is not a 404
            return False
    return code == 404


def _parse_pointer(bucket_name: str, blob_name: str, raw: Any) -> tuple:
    """Read a pointer blob into ``(run_id, document)``.

    Args:
        bucket_name: Bucket the pointer came from (for the error text).
        blob_name: Pointer object name (for the error text).
        raw: The object's text body.

    Returns:
        ``(run_id, doc)``: ``doc`` is the parsed JSON document when the pointer
        is JSON (``learn``'s layout), else ``{}``.

    Raises:
        ValueError: If the body is empty, unparseable, or its run id is not a
            plain token.
    """
    text = str(raw or "").strip()
    where = f"gs://{bucket_name}/{blob_name}"
    if not text:
        raise ValueError(f"{where} is empty")

    doc: Mapping = {}
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{where} is not valid JSON: {exc}") from exc
        if not isinstance(parsed, Mapping):
            raise ValueError(f"{where} is JSON but not an object")
        doc = parsed
        run_id = str(parsed.get("run_id") or "").strip()
    else:
        run_id = text.splitlines()[0].strip()

    if not _RUN_ID_RE.match(run_id):
        raise ValueError(f"{where} holds an unusable run id: {run_id!r}")
    return run_id, doc


def _load_netcdf_model(path: str):
    """Load a model ``learn`` saved with ``MMM.save`` (netCDF + json sidecar).

    Args:
        path: Local path of the downloaded ``model.nc``.

    Returns:
        The fitted model.

    Raises:
        ImportError: If pymc-marketing is not installed (it is a hard
            requirement of this job's image, not of the unit tests).
    """
    try:  # the documented public path
        from pymc_marketing.mmm import MMM
    except ImportError:  # pragma: no cover - older/newer re-exports
        from pymc_marketing.mmm.mmm import MMM  # type: ignore[no-redef]
    return MMM.load(path)


class GcsModelSource:
    """Combine the artifact store with the ``model_artifacts`` summary.

    A model without its summary is not usable — the fresh check has nothing to
    compare against — so a missing summary row set is an error, not a warning.
    """

    def __init__(self, store: ArtifactStore, artifacts: ModelArtifacts) -> None:
        self.store = store
        self.artifacts = artifacts

    def load(self) -> LoadedModel:
        """Load the latest model and its per-channel summary.

        Returns:
            A :class:`LoadedModel`.

        Raises:
            ValueError: If the summary has no usable rows for the run, or the
                model exposes no ``channel_columns``.
        """
        run_id = self.store.read_latest_run_id()
        model = self.store.load_model(run_id)
        if not getattr(model, "channel_columns", None):
            raise ValueError(
                f"model artifact {run_id} exposes no channel_columns — it is not "
                "an MMM this module can allocate"
            )

        coefficients: dict = {}
        identifiable: dict = {}
        trained_at = None
        for row in self.artifacts.channel_summary(run_id) or ():
            channel = row.get("channel")
            if channel is None:
                continue
            channel = str(channel)
            coefficient = row.get("coefficient")
            if coefficient is not None:
                coefficients[channel] = float(coefficient)
            flag = row.get("identifiable")
            identifiable[channel] = True if flag is None else bool(flag)
            trained_at = row.get("trained_at", trained_at)

        if not coefficients:
            raise ValueError(
                f"darpa.model_artifacts has no coefficient rows for run {run_id} — "
                "the fresh-attribution check cannot run without them"
            )
        return LoadedModel(
            run_id=run_id,
            model=model,
            coefficients=coefficients,
            identifiable=identifiable,
            trained_at=trained_at,
            profit_per_dollar=model_profit_per_dollar(model),
        )


class BigQueryModelArtifacts(bq_mod.BigQueryRepository):
    """``ModelArtifacts`` on ``darpa.model_artifacts`` (read-only)."""

    def channel_summary(self, run_id: str) -> Sequence[Mapping]:
        """Return the per-channel summary rows for one fit.

        Args:
            run_id: The artifact run id.

        Returns:
            Rows with ``channel``, ``coefficient``, ``identifiable``,
            ``attribution_n`` and ``trained_at``.
        """
        return self._rows(
            f"""
            SELECT channel, coefficient, identifiable, attribution_n, trained_at
            FROM `{self.project}.{self.dataset}.model_artifacts`
            WHERE run_id = @run_id
            ORDER BY channel
            """,
            {"run_id": str(run_id)},
        )


# --------------------------------------------------------------------------- #
# (b) the profit-maximising total scan
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CandidatePlan:
    """One solved candidate in the total scan.

    Attributes:
        total_budget: The weekly total this plan spends, in dollars.
        predicted_margin: Total predicted contribution margin, dollars.
        profit: ``predicted_margin − total_budget``, dollars — the score.
        budgets: ``{channel: window-total dollars}`` from ``optimize_budget``.
    """

    total_budget: float
    predicted_margin: float
    profit: float
    budgets: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class ProfitScan:
    """The result of scanning candidate totals.

    Attributes:
        best: The profit-maximising candidate.
        attempts: Every candidate that solved, in scan order.
        warnings: Skipped candidates and degenerate-range notes.
    """

    best: CandidatePlan
    attempts: tuple = ()
    warnings: tuple = ()


def scan_profit_max(
    model,
    *,
    total_weekly_budget: float,
    start_date,
    end_date,
    candidates: int = PROFIT_SCAN_CANDIDATES,
    weekly_ceiling: Optional[float] = None,
    writable_channels: Optional[Sequence[str]] = None,
    optimize=None,
) -> ProfitScan:
    """Scan candidate totals; keep the split with the highest profit (§6).

    Profit is ``predicted contribution margin − total spend``. When two totals
    tie on profit, the one closer to what the account already spends wins —
    the conservative reading, in the spirit of §2's "move only when the data
    justifies it".

    A candidate the bounds make infeasible (``optimize_budget`` raises
    ``ValueError``) is skipped and recorded; a solver failure
    (``MinimizeException``) is *not* swallowed — a half-converged plan is not a
    plan (§7 of ``module.optimize_budget``).

    Args:
        model: The fitted MMM.
        total_weekly_budget: The account's current weekly spend.
        start_date: First day of the optimisation window (inclusive).
        end_date: Last day of the optimisation window (inclusive).
        candidates: Grid points (default 21).
        weekly_ceiling: Override the upper bound of the scan.
        writable_channels: Channels the optimiser may move (defaults to
            ``module.resolve_writable_channels``'s answer).
        optimize: Callable with ``module.optimize_budget``'s signature. Injected
            by tests; production uses the real allocator.

    Returns:
        A :class:`ProfitScan`.

    Raises:
        ValueError: If the grid cannot be built (bad budget / ceiling).
        RuntimeError: If *no* candidate solved — there is no plan to fall back on.
    """
    optimize_fn = optimize if optimize is not None else module.optimize_budget
    channels = [str(c) for c in model.channel_columns]

    totals, warnings = candidate_totals(
        total_weekly_budget, candidates=candidates, weekly_ceiling=weekly_ceiling
    )

    attempts: list = []
    for total in totals:
        try:
            budgets, result = optimize_fn(
                model,
                total_budget=total,
                start_date=start_date,
                end_date=end_date,
                writable_channels=writable_channels,
            )
        except ValueError as exc:
            warnings.append(f"candidate total {total:.2f} skipped: {exc}")
            continue
        margin = predicted_margin(result)
        attempts.append(
            CandidatePlan(
                total_budget=total,
                predicted_margin=margin,
                profit=margin - total,
                budgets=_channel_values(budgets, channels),
            )
        )

    if not attempts:  # pragma: no cover - only reachable when the grid is empty
        raise RuntimeError("the profit scan produced no solvable candidate total")

    best = max(
        attempts,
        key=lambda plan: (plan.profit, -abs(plan.total_budget - total_weekly_budget)),
    )
    return ProfitScan(best=best, attempts=tuple(attempts), warnings=tuple(warnings))


# --------------------------------------------------------------------------- #
# (c) the clamp — one decision row per change
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DecisionRow:
    """One row of ``darpa.decisions``, as ``decide`` writes it.

    ``current_value`` / ``proposed_value`` / ``approved_value`` are **daily**
    dollars — the unit Google Ads holds and ``clamp_budget`` speaks.

    Attributes:
        decision_id: Stable id, ``act-<YYYYMMDD>-<campaign_id>`` — the same on a
            retried run, which is what makes the write idempotent.
        campaign_id: The campaign being changed.
        campaign_name: Human-readable name (from ``campaigns.py`` when known).
        action: ``set_budget``.
        current_value: Daily budget right now, dollars.
        proposed_value: What the profit-max plan wanted, daily dollars.
        approved_value: What survived the guardrails, daily dollars.
        reason: Why this number (plan, caps, freezes).
        guardrail_applied: Which rule moved it, or ``"none"``.
        status: ``approved`` — ``apply`` owns every later state.
    """

    decision_id: str
    campaign_id: str
    campaign_name: str
    action: str
    current_value: float
    proposed_value: float
    approved_value: float
    reason: str
    guardrail_applied: str
    status: str = STATUS_APPROVED

    def as_dict(self) -> dict:
        """Return the row as a plain dict (for logging and BigQuery)."""
        return {
            "decision_id": self.decision_id,
            "campaign_id": self.campaign_id,
            "campaign_name": self.campaign_name,
            "action": self.action,
            "current_value": self.current_value,
            "proposed_value": self.proposed_value,
            "approved_value": self.approved_value,
            "reason": self.reason,
            "guardrail_applied": self.guardrail_applied,
            "status": self.status,
        }


def campaign_name(campaign_id: str) -> str:
    """Best-known display name for a campaign id.

    Args:
        campaign_id: One of ``module.CAMPAIGN_IDS``.

    Returns:
        The name from ``campaigns.py`` when it knows the id, else the id.
    """
    record = getattr(campaigns_mod, "CAMPAIGNS_BY_ID", {}).get(str(campaign_id))
    return getattr(record, "name", str(campaign_id)) if record else str(campaign_id)


def decision_id_for(as_of: dt.date, campaign_id: str) -> str:
    """The deterministic decision id for one campaign on one run date.

    Deterministic on purpose: the ``decisions`` write is a MERGE keyed on this
    id, so a retried run updates nothing and cannot double-propose a move
    (``act-database.md`` §writes).

    Args:
        as_of: The run date.
        campaign_id: The campaign.

    Returns:
        ``act-<YYYYMMDD>-<campaign_id>``.

    Raises:
        ValueError: If the id would contain characters BigQuery/logs dislike.
    """
    if not isinstance(as_of, dt.date):
        raise ValueError(f"as_of must be a date, got {as_of!r}")
    decision_id = f"act-{as_of:%Y%m%d}-{campaign_id}"
    if not _DECISION_ID_RE.match(decision_id):
        raise ValueError(f"unusable decision id: {decision_id!r}")
    return decision_id


def freeze_flags(flags: Mapping[str, str]) -> frozenset:
    """Read the channels currently frozen by ``control_flags``.

    Args:
        flags: ``{flag_name: flag_value}`` (newest row per name).

    Returns:
        The campaign ids whose ``freeze_campaign_<id>`` flag is truthy.
    """
    frozen = set()
    for name, value in (flags or {}).items():
        if not str(name).startswith(FREEZE_FLAG_PREFIX):
            continue
        campaign_id = str(name)[len(FREEZE_FLAG_PREFIX):]
        if not campaign_id:
            continue
        if str(value).strip().lower() in _TRUTHY:
            frozen.add(campaign_id)
    return frozenset(frozen)


def clamp_plan(
    plan_budgets: Mapping[str, float],
    current_budgets: Mapping[str, float],
    *,
    policy: guardrails.Policy,
    window_days: int,
    as_of: dt.date,
    plan_total: float = 0.0,
    frozen_channels: Iterable[str] = (),
    history: Optional[Mapping[str, Sequence]] = None,
    min_change_usd: float = DEFAULT_MIN_CHANGE_USD,
    channels: Optional[Sequence[str]] = None,
) -> tuple:
    """Clamp every proposed budget and emit one decision row per change.

    Order (fixed, ``guardrails.clamp_budget`` then the company sum):
    floor → ±shift cap → rolling cumulative cap → freeze flag → campaign
    ceiling → company ceiling. The tighter rule wins, and the reasons name
    every rule that moved the number.

    The company ceiling is a *sum* ceiling, so it can only be enforced across
    the whole plan: after the per-campaign clamps, any excess is removed from
    the largest increases first. A campaign is never cut below its current
    budget by this step — a guardrail must not author an unsupervised spend cut
    (``guardrails.Policy.ceiling_breach_mode``).

    Args:
        plan_budgets: ``{channel: window-total dollars}`` from the scan.
        current_budgets: ``{channel: daily dollars}`` right now.
        policy: The policy in force.
        window_days: Days in the optimisation window (window→daily divisor).
        as_of: The decision date (needed by the cumulative window).
        plan_total: The scanned weekly total, for the reason text.
        frozen_channels: Campaigns frozen by the fresh check / diagnostics.
        history: ``{channel: [guardrails.BudgetObservation]}`` for the rolling
            window. Empty is legal.
        min_change_usd: Smallest change worth a decision row.
        channels: Which channels to emit rows for. Defaults to the plan's keys.

    Returns:
        ``(rows, warnings, company_over)``: the decision rows (changes only),
        human-readable notes, and any company-ceiling excess that could not be
        removed without forcing a cut (0.0 in the normal case).

    Raises:
        ValueError: If ``window_days`` is not positive or a channel in the plan
            has no current budget.
    """
    if int(window_days) < 1:
        raise ValueError(f"window_days must be >= 1, got {window_days!r}")
    days = int(window_days)
    frozen = {str(c) for c in frozen_channels}
    history = history or {}
    names = [str(c) for c in (channels if channels is not None else plan_budgets.keys())]

    warnings: list = []
    proposed: dict = {}
    approved: dict = {}
    reasons: dict = {}

    for campaign_id in names:
        if campaign_id not in plan_budgets:
            raise ValueError(f"plan has no budget for campaign {campaign_id}")
        if campaign_id not in current_budgets:
            raise ValueError(f"no current budget for campaign {campaign_id}")

        current = round(float(current_budgets[campaign_id]), 2)
        window_total = float(plan_budgets[campaign_id])
        proposed_daily = window_total / days
        proposed[campaign_id] = proposed_daily

        if campaign_id in frozen:
            approved[campaign_id] = current
            reasons[campaign_id] = [
                f"frozen: {FREEZE_FLAG_PREFIX}{campaign_id} is set "
                "(fresh attribution drifted from the model)"
            ]
            continue

        clamp = guardrails.clamp_budget(
            policy,
            current,
            proposed_daily,
            history=tuple(history.get(campaign_id, ())),
            as_of=as_of,
        )
        if clamp.blocked:
            warnings.append(
                f"campaign {campaign_id}: proposal {proposed_daily:.2f}/day rejected "
                f"({'; '.join(clamp.reasons)}) — held at current"
            )
            approved[campaign_id] = current
            reasons[campaign_id] = [f"blocked: {'; '.join(clamp.reasons)}"]
            continue

        approved[campaign_id] = clamp.approved
        reasons[campaign_id] = list(clamp.reasons)

    # Company ceiling: a ceiling on the SUM of the managed campaigns' daily
    # budgets. Remove any excess from the largest increases first; never cut.
    company_over = 0.0
    total_approved = sum(approved.values())
    ceiling = float(policy.max_daily_budget_company)
    if total_approved > ceiling + 1e-9:
        excess = total_approved - ceiling
        increases = sorted(
            (cid for cid in names if approved[cid] > current_budgets[cid]),
            key=lambda cid: approved[cid] - float(current_budgets[cid]),
            reverse=True,
        )
        for campaign_id in increases:
            if excess <= 1e-9:
                break
            headroom = approved[campaign_id] - round(float(current_budgets[campaign_id]), 2)
            if headroom <= 0:
                continue
            cut = min(headroom, excess)
            approved[campaign_id] = round(approved[campaign_id] - cut, 2)
            excess -= cut
            reasons[campaign_id].append(
                f"company ceiling {ceiling:.2f}/day (sum), reduced {cut:.2f}"
            )
        company_over = max(0.0, round(excess, 2))
        if company_over > 0:
            warnings.append(
                f"company ceiling {ceiling:.2f}/day is still exceeded by "
                f"{company_over:.2f} after removing every increase; no campaign is "
                "cut by a guardrail (freeze-only policy)"
            )

    rows: list = []
    for campaign_id in names:
        current = round(float(current_budgets[campaign_id]), 2)
        final = round(float(approved[campaign_id]), 2)
        if abs(final - current) < float(min_change_usd):
            continue
        notes = reasons.get(campaign_id) or []
        reason = (
            f"profit-max window plan {float(plan_total):.2f}/week → "
            f"{proposed[campaign_id]:.2f}/day for {campaign_id}"
        )
        if notes:
            reason += "; " + "; ".join(notes)
        rows.append(
            DecisionRow(
                decision_id=decision_id_for(as_of, campaign_id),
                campaign_id=campaign_id,
                campaign_name=campaign_name(campaign_id),
                action=ACTION_SET_BUDGET,
                current_value=current,
                proposed_value=round(float(proposed[campaign_id]), 2),
                approved_value=final,
                reason=reason,
                guardrail_applied="; ".join(notes) if notes else "none",
                status=STATUS_APPROVED,
            )
        )

    return tuple(rows), tuple(warnings), company_over


# --------------------------------------------------------------------------- #
# (e) the fresh-attribution freeze
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class FreshAttribution:
    """One channel's freshly-attributed economics.

    Attributes:
        campaign_id: The campaign.
        attributed_margin: Contribution margin of attributed bookings, dollars.
        spend: Google Ads spend over the same window, dollars.
    """

    campaign_id: str
    attributed_margin: float
    spend: float

    @property
    def margin_per_dollar(self) -> Optional[float]:
        """Attributed margin per dollar of spend, or None with no spend."""
        if not self.spend or self.spend <= 0:
            return None
        return float(self.attributed_margin) / float(self.spend)


@dataclass(frozen=True)
class FreezeFlag:
    """A ``control_flags`` row that freezes one channel for the week.

    Attributes:
        campaign_id: The channel being frozen.
        flag_name: ``freeze_campaign_<id>``.
        flag_value: ``"true"``.
        fresh_mpd: The fresh attributed margin per dollar.
        model_coefficient: The model's coefficient for the channel.
        drift: ``|fresh − model| / |model|`` — the number that tripped it.
        note: Human-readable explanation for the flags row.
    """

    campaign_id: str
    flag_name: str
    flag_value: str
    fresh_mpd: float
    model_coefficient: float
    drift: float
    note: str


def relative_drift(fresh_mpd: Optional[float], model_coefficient: Optional[float]) -> Optional[float]:
    """Relative distance between the fresh number and the model coefficient.

    ``|fresh − model| / |model|``. ``|model|`` rather than ``model`` so a
    negative coefficient (possible for a channel the model believes is
    harmful) still yields a sane positive distance.

    Args:
        fresh_mpd: Fresh attributed margin per dollar, or None when there is no
            attributable spend this window.
        model_coefficient: The fitted coefficient, or None when the summary has
            no row for the channel.

    Returns:
        The drift, or None when it cannot be computed. A model coefficient of
        exactly zero returns ``inf`` for any positive fresh number — the model
        says "no effect", the fresh data says there is one, which is maximal
        drift, not undefined.
    """
    if fresh_mpd is None or model_coefficient is None:
        return None
    fresh = float(fresh_mpd)
    coefficient = float(model_coefficient)
    if not math.isfinite(fresh) or not math.isfinite(coefficient):
        return None
    if fresh < 0:
        return None
    if coefficient == 0.0:
        return math.inf if fresh > 0 else 0.0
    return abs(fresh - coefficient) / abs(coefficient)


def reconcile_fresh_attribution(
    fresh: Mapping[str, FreshAttribution],
    coefficients: Mapping[str, float],
    *,
    channels: Optional[Sequence[str]] = None,
    threshold: float = FREEZE_DRIFT_THRESHOLD,
    attribution_window_days: int = FRESH_ATTRIBUTION_WINDOW_DAYS,
) -> tuple:
    """Decide which channels the fresh attribution says have changed story.

    This is a **freeze**, not an override: the fresh number never enters the
    allocation. A channel whose fresh margin-per-dollar has drifted more than
    ``threshold`` from the model coefficient stops being moved until the next
    ``learn`` re-anchors it (§6).

    Channels are restricted to the writable campaigns by default; a read-only
    channel (``meta``) has no write path, so freezing it would be noise.

    Args:
        fresh: ``{channel: FreshAttribution}``.
        coefficients: ``{channel: coefficient}`` from ``model_artifacts``.
        channels: Channels to consider. Defaults to ``module.CAMPAIGN_IDS``.
        threshold: Freeze above this relative drift (1.0 = >2× the model).
        attribution_window_days: Window the fresh numbers cover (for the note).

    Returns:
        ``(flags, warnings)``: the :class:`FreezeFlag` rows to write, and notes
        for channels that could not be evaluated.
    """
    candidates = [str(c) for c in (channels if channels is not None else module.CAMPAIGN_IDS)]
    flags: list = []
    warnings: list = []

    for campaign_id in candidates:
        item = fresh.get(campaign_id)
        if item is None:
            continue
        fresh_value = item.margin_per_dollar
        if fresh_value is None:
            warnings.append(
                f"campaign {campaign_id}: no attributable spend in the last "
                f"{int(attribution_window_days)}d — fresh check skipped"
            )
            continue
        fresh_value = float(fresh_value)
        coefficient = coefficients.get(campaign_id)
        drift = relative_drift(fresh_value, coefficient)
        if drift is None or coefficient is None:
            warnings.append(
                f"campaign {campaign_id}: no model coefficient — fresh check skipped"
            )
            continue
        coef_value = float(coefficient)
        if drift <= float(threshold):
            continue
        flags.append(
            FreezeFlag(
                campaign_id=campaign_id,
                flag_name=f"{FREEZE_FLAG_PREFIX}{campaign_id}",
                flag_value="true",
                fresh_mpd=fresh_value,
                model_coefficient=coef_value,
                drift=float(drift),
                note=(
                    f"fresh attributed margin/dollar {fresh_value:.4f} over "
                    f"{int(attribution_window_days)}d vs model coefficient "
                    f"{coef_value:.4f} (relative drift {drift:.2f} > "
                    f"{float(threshold):.2f}); frozen, not overridden"
                ),
            )
        )
    return tuple(flags), tuple(warnings)


# --------------------------------------------------------------------------- #
# The repository decide writes through (BigQuery in production, a fake in tests)
# --------------------------------------------------------------------------- #
class DecideRepository(Protocol):
    """What ``decide`` needs from storage."""

    def current_budgets(self) -> Mapping[str, float]:
        """Return ``{campaign_id: current daily budget USD}``."""
        ...

    def control_flags(self) -> Mapping[str, str]:
        """Return ``{flag_name: flag_value}`` (newest row per name)."""
        ...

    def fresh_attribution(self, window_days: int) -> Mapping[str, FreshAttribution]:
        """Return the fresh per-channel attributed margin and spend."""
        ...

    def write_decisions(self, rows: Sequence[DecisionRow]) -> int:
        """Insert the decision rows idempotently; return how many were new."""
        ...

    def set_control_flag(self, flag_name: str, flag_value: str, updated_by: str, note: str = "") -> None:
        """Append a new value for one runtime flag."""
        ...


ATTRIBUTION_TABLE = "clientco_booking_google_ads_attribution"
LEDGER_TABLE = "daily_contribution_margin"
SPEND_TABLE = "daily_google_ads"


def fresh_attribution_sql(
    project: str,
    dataset: str,
    window_days: int = FRESH_ATTRIBUTION_WINDOW_DAYS,
) -> str:
    """Build the per-campaign fresh-attribution query.

    Pure string assembly so the query text is unit-testable without BigQuery
    (``tests/test_decide.py::test_fresh_attribution_sql_is_scoped_and_parameterless``).

    Attributions (``attribution_status='attributed'``) are joined to the profit
    ledger on ``booking_number`` for margin, and to ``daily_google_ads`` for
    spend, both over the trailing window.

    Args:
        project: GCP project.
        dataset: Dataset name.
        window_days: Trailing window in days. Rendered with ``int()`` — see
            :meth:`BigQueryDecideRepository.fresh_attribution`.

    Returns:
        Standard SQL with no bound parameters.
    """
    days = int(window_days)
    if days < 1:
        raise ValueError(f"window_days must be >= 1, got {window_days!r}")
    return f"""
            WITH attributed AS (
              SELECT a.campaign_id AS campaign_id,
                     SUM(m.contribution_margin) AS attributed_margin
              FROM `{project}.{dataset}.{ATTRIBUTION_TABLE}` AS a
              JOIN `{project}.{dataset}.{LEDGER_TABLE}` AS m
                ON m.booking_number = a.booking_number
              WHERE LOWER(a.attribution_status) = 'attributed'
                AND m.date >= DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
              GROUP BY 1
            ),
            spend AS (
              SELECT campaign_id, SUM(spend) AS spend
              FROM `{project}.{dataset}.{SPEND_TABLE}`
              WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
              GROUP BY 1
            )
            SELECT attributed.campaign_id AS campaign_id,
                   attributed.attributed_margin AS attributed_margin,
                   COALESCE(spend.spend, 0.0) AS spend
            FROM attributed
            LEFT JOIN spend USING (campaign_id)
            """


class BigQueryDecideRepository(bq_mod.BigQueryRepository):
    """The production repository: reads on BQ, writes to ``decisions`` / flags."""

    # -- reads ------------------------------------------------------------- #
    def current_budgets(self) -> Mapping[str, float]:
        """Current daily budget per campaign, from ``budget_history``.

        Shadow mode may not call the Google Ads API, so the mirror in
        ``budget_history`` is the account's state for this step (§9).
        """
        return self.read_budgets()

    def control_flags(self) -> Mapping[str, str]:
        """Newest value of every runtime flag (kill switch, freezes, overrides)."""
        return self.read_control_flags()

    def fresh_attribution(self, window_days: int = FRESH_ATTRIBUTION_WINDOW_DAYS) -> Mapping[str, FreshAttribution]:
        """Fresh attributed margin vs spend per campaign.

        Attribution rows (``attribution_status='attributed'``) are joined to the
        profit ledger on ``booking_number`` for margin, and to
        ``daily_google_ads`` for spend, both restricted to the trailing window.

        Args:
            window_days: Trailing window in days.

        Note:
            The leading interval is rendered with ``int(window_days)`` rather
            than a bound parameter: no live BigQuery is available in this build
            to prove the parameterised ``INTERVAL @n DAY`` form, and an
            ``int``-rendered literal is valid by construction and has no
            injection surface (the value is a call-site constant, never user
            input).

        Returns:
            ``{campaign_id: FreshAttribution}``. Campaigns with attributed
            bookings but no spend are included with ``spend=0`` (their
            margin-per-dollar is None and the check skips them loudly).
        """
        rows = self._rows(
            fresh_attribution_sql(self.project, self.dataset, int(window_days))
        )
        return {
            str(row["campaign_id"]): FreshAttribution(
                campaign_id=str(row["campaign_id"]),
                attributed_margin=float(row.get("attributed_margin") or 0.0),
                spend=float(row.get("spend") or 0.0),
            )
            for row in rows
        }

    def budget_observations(self, campaign_id: str, since: dt.datetime) -> Sequence:
        """Replay a campaign's budget writes for the rolling drift window.

        Args:
            campaign_id: The campaign.
            since: Earliest ``recorded_at`` (a datetime — the column is a
                TIMESTAMP and ``bq._bq_type`` types a ``date`` as STRING).

        Returns:
            ``guardrails.BudgetObservation`` rows, oldest first.
        """
        rows = self._rows(
            f"""
            SELECT recorded_at, new_value
            FROM `{self.project}.{self.dataset}.budget_history`
            WHERE campaign_id = @campaign_id
              AND field = 'budget_usd'
              AND new_value IS NOT NULL
              AND recorded_at >= @since
            ORDER BY recorded_at
            """,
            {"campaign_id": str(campaign_id), "since": since},
        )
        observations = []
        for row in rows:
            recorded_at = row.get("recorded_at")
            if isinstance(recorded_at, dt.datetime):
                observations.append(
                    guardrails.BudgetObservation(
                        day=recorded_at.date(), budget=float(row["new_value"])
                    )
                )
        return observations

    # -- writes ------------------------------------------------------------ #
    def write_decisions(self, rows: Sequence[DecisionRow]) -> int:
        """Insert-or-ignore decision rows (§8), keyed on ``decision_id``.

        A ``MERGE`` rather than an ``INSERT``: the table has no primary-key
        constraint, and a retried run must not create a second row for the same
        move — ``apply`` would execute it twice. Existing rows are left
        untouched, so a status ``apply`` already advanced is never reset.

        Args:
            rows: Rows from :func:`clamp_plan`.

        Returns:
            The number of rows the caller attempted (idempotent: the count of
            *new* rows may be lower).
        """
        for row in rows:
            self._dml(
                f"""
                MERGE {bq_mod.DECISIONS} AS target
                USING (SELECT @decision_id AS decision_id) AS source
                ON target.decision_id = source.decision_id
                WHEN NOT MATCHED THEN
                  INSERT (decision_id, created_at, campaign_id, campaign_name, action,
                          current_value, proposed_value, approved_value, reason,
                          guardrail_applied, status)
                  VALUES (@decision_id, CURRENT_TIMESTAMP(), @campaign_id, @campaign_name,
                          @action, @current_value, @proposed_value, @approved_value,
                          @reason, @guardrail_applied, @status)
                """,
                {
                    "decision_id": row.decision_id,
                    "campaign_id": row.campaign_id,
                    "campaign_name": row.campaign_name,
                    "action": row.action,
                    "current_value": float(row.current_value),
                    "proposed_value": float(row.proposed_value),
                    "approved_value": float(row.approved_value),
                    "reason": row.reason,
                    "guardrail_applied": row.guardrail_applied,
                    "status": row.status,
                },
            )
        return len(rows)


# --------------------------------------------------------------------------- #
# The step itself
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class DecideResult:
    """What one ``decide`` run did — the log line and the audit trail.

    Attributes:
        as_of: The run date.
        run_id: The model artifact run id.
        total_weekly_budget: The starting weekly total (derived or overridden).
        total_overridden: True when ``total_weekly_budget_override`` was used.
        best_plan: The winning candidate.
        scanned: Every solved candidate, in scan order.
        decisions: Rows written (or that would be written, on a dry run).
        freezes: Freeze flags written (or that would be).
        held_channels: Channels held flat this week (unidentifiable in the
            model) — tracked, not optimised (§6).
        frozen_channels: Channels already frozen at run start.
        company_over: Any company-ceiling excess that could not be removed
            without a forced cut (0.0 normally).
        written: Rows actually written (0 on a dry run).
        dry_run: True when nothing was written.
        warnings: Everything the run wants a human to read.
    """

    as_of: dt.date
    run_id: str
    total_weekly_budget: float
    total_overridden: bool
    best_plan: CandidatePlan
    scanned: tuple = ()
    decisions: tuple = ()
    freezes: tuple = ()
    held_channels: tuple = ()
    frozen_channels: tuple = ()
    company_over: float = 0.0
    written: int = 0
    dry_run: bool = False
    warnings: tuple = ()


def decide(
    *,
    model_source: ModelSource,
    repo: DecideRepository,
    as_of: dt.date,
    policy: guardrails.Policy = guardrails.DEFAULT_POLICY,
    window_days: int = DEFAULT_WINDOW_DAYS,
    candidates: int = PROFIT_SCAN_CANDIDATES,
    freeze_threshold: float = FREEZE_DRIFT_THRESHOLD,
    attribution_window_days: int = FRESH_ATTRIBUTION_WINDOW_DAYS,
    min_change_usd: float = DEFAULT_MIN_CHANGE_USD,
    updated_by: str = "darpa-mmm-act",
    dry_run: bool = False,
    optimize=None,
    writable_channels: Optional[Sequence[str]] = None,
) -> DecideResult:
    """Run step 2 of the act job: model → profit-max scan → clamp → decisions.

    Args:
        model_source: Loads the fitted model + ``model_artifacts`` summary.
        repo: Storage for budgets, flags, attribution, and the writes.
        as_of: The run date. The optimisation window is the seven days after
            it; ``decision_id``s and the freeze rows are dated from it, so a
            run is reproducible.
        policy: Guardrail policy (defaults to the measured ``DEFAULT_POLICY``).
        window_days: Optimisation window length (7).
        candidates: Grid points in the total scan (21).
        freeze_threshold: Relative drift that freezes a channel (1.0).
        attribution_window_days: Window for the fresh attribution read (28).
        min_change_usd: Smallest change worth a decision row.
        updated_by: ``control_flags.updated_by`` for freeze rows.
        dry_run: Compute everything, write nothing.
        optimize: Allocator injection for tests (``module.optimize_budget``).
        writable_channels: Restrict the optimisable set (tests/operators).

    Returns:
        A :class:`DecideResult`.

    Raises:
        ValueError: If ``as_of`` is not a date, a writable campaign has no
            current budget, the weekly-total override is not a positive number,
            or the scan cannot build a grid.
    """
    if not isinstance(as_of, dt.date):
        raise ValueError(f"as_of must be a date, got {as_of!r}")
    if int(window_days) < 1:
        raise ValueError(f"window_days must be >= 1, got {window_days!r}")

    warnings: list = []

    # (a) the fitted model
    loaded = model_source.load()
    channels = [str(c) for c in getattr(loaded.model, "channel_columns", [])]
    writable = module.resolve_writable_channels(channels, writable_channels)

    # A channel the fit could not identify is tracked but not optimised (§6).
    held = tuple(c for c in writable if loaded.identifiable.get(c) is False)
    if held:
        warnings.append(
            f"held flat this week (not identifiable in the fit): {list(held)}"
        )

    flags = repo.control_flags() or {}
    frozen = freeze_flags(flags)
    if frozen:
        warnings.append(f"channels frozen by control_flags: {sorted(frozen)}")

    # A frozen channel is held flat (shift cap 0), and it is also kept out of
    # the optimiser: money the plan allocates to a channel it will not move is
    # money the other campaigns never see.
    optimised = [c for c in writable if c not in held and c not in frozen]

    current = dict(repo.current_budgets() or {})
    missing = [c for c in writable if c not in current]
    if missing:
        raise ValueError(
            f"no current budget for campaign(s) {missing}: decide cannot plan a "
            "delta against an unknown account state"
        )
    current = {c: float(current[c]) for c in writable}

    # total_weekly_budget = summed current daily budgets × 7, overridable.
    derived_total = sum(current.values()) * 7.0
    total_weekly = derived_total
    overridden = False
    override = flags.get(TOTAL_WEEKLY_BUDGET_OVERRIDE)
    if override is not None and str(override).strip() != "":
        try:
            override_value = float(str(override).strip())
        except ValueError as exc:
            raise ValueError(
                f"control_flags.{TOTAL_WEEKLY_BUDGET_OVERRIDE}={override!r} is not a number"
            ) from exc
        if not override_value > 0:
            raise ValueError(
                f"control_flags.{TOTAL_WEEKLY_BUDGET_OVERRIDE}={override!r} must be positive"
            )
        total_weekly = override_value
        overridden = True

    start_date = as_of + dt.timedelta(days=1)
    end_date = start_date + dt.timedelta(days=int(window_days) - 1)

    # (b) the fresh-attribution check — BEFORE the scan and the clamp.
    #
    # §6: "a channel whose story changed stops being moved, rather than being
    # moved on a stale coefficient". Running the check last (as an earlier
    # build did) wrote the flag and then still moved the channel in the very
    # run that detected the drift, so the freeze only ever took effect a week
    # later — one extra week of exactly the move it exists to prevent. Reading
    # it here means a drifted channel is held flat this week too, and it also
    # keeps it out of the optimiser, so its share of the total is not silently
    # allocated to a channel the plan will not move.
    fresh = repo.fresh_attribution(int(attribution_window_days)) or {}
    model_roas = dict(loaded.profit_per_dollar or {})
    if not model_roas:
        model_roas = dict(loaded.coefficients)
        warnings.append(
            "the fitted model exposes no usable incrementality evaluator, so the "
            "fresh-attribution check is comparing dollars per dollar against "
            "model_artifacts.coefficient — that column is saturation_beta on the "
            "library's scaled space, so the drift numbers are indicative only"
        )
    freezes, freeze_warnings = reconcile_fresh_attribution(
        fresh,
        model_roas,
        channels=optimised,
        threshold=freeze_threshold,
        attribution_window_days=int(attribution_window_days),
    )
    warnings.extend(freeze_warnings)
    if freezes:
        frozen = frozenset(set(frozen) | {flag.campaign_id for flag in freezes})
        optimised = [c for c in optimised if c not in frozen]
        warnings.append(
            "frozen this run by the fresh-attribution check (held flat, not "
            f"optimised): {sorted(flag.campaign_id for flag in freezes)}"
        )

    # (b) the profit-maximising total scan
    if optimised:
        scan = scan_profit_max(
            loaded.model,
            total_weekly_budget=total_weekly,
            start_date=start_date,
            end_date=end_date,
            candidates=candidates,
            weekly_ceiling=weekly_total_ceiling(),
            writable_channels=optimised,
            optimize=optimize,
        )
    else:
        # Every writable channel was flagged unidentifiable by `learn`, so there
        # is nothing to optimise. Hold the plan flat and say so: a week with no
        # moves is a valid week, a crashed run is not.
        hold = CandidatePlan(
            total_budget=float(total_weekly),
            predicted_margin=0.0,
            profit=0.0,
            budgets={c: current[c] * int(window_days) for c in writable},
        )
        scan = ProfitScan(
            best=hold,
            attempts=(),
            warnings=(
                "every writable channel is unidentifiable this week — holding all "
                "budgets flat (no scan, no moves)",
            ),
        )
    warnings.extend(scan.warnings)

    # Channels held flat (unidentifiable this week) or frozen (fresh
    # attribution drifted) still take part in the company-sum view at their
    # current level; the optimiser gives them $0 because they are not writable
    # this week (and meta is never writable at all).
    plan_budgets = {c: float(v) for c, v in scan.best.budgets.items()}
    for campaign_id in writable:
        if campaign_id not in plan_budgets:
            plan_budgets[campaign_id] = 0.0
    for campaign_id in (*held, *[c for c in sorted(frozen) if c in current]):
        plan_budgets[campaign_id] = current[campaign_id] * int(window_days)

    # (c) clamp
    history: dict = {}
    observations_fn = getattr(repo, "budget_observations", None)
    if callable(observations_fn):
        since = dt.datetime.combine(
            as_of - dt.timedelta(days=int(policy.cumulative_window_days) - 1),
            dt.time.min,
        )
        for campaign_id in writable:
            history[campaign_id] = tuple(observations_fn(campaign_id, since) or ())

    rows, clamp_warnings, company_over = clamp_plan(
        plan_budgets,
        current,
        policy=policy,
        window_days=int(window_days),
        as_of=as_of,
        plan_total=scan.best.total_budget,
        frozen_channels=frozen,
        history=history,
        min_change_usd=min_change_usd,
        channels=writable,
    )
    warnings.extend(clamp_warnings)

    # (d) write decisions + flags
    written = 0
    if not dry_run:
        written = repo.write_decisions(rows)
        for flag in freezes:
            repo.set_control_flag(flag.flag_name, flag.flag_value, updated_by, flag.note)

    return DecideResult(
        as_of=as_of,
        run_id=loaded.run_id,
        total_weekly_budget=float(total_weekly),
        total_overridden=overridden,
        best_plan=scan.best,
        scanned=scan.attempts,
        decisions=rows,
        freezes=freezes,
        held_channels=held,
        frozen_channels=tuple(sorted(frozen)),
        company_over=float(company_over),
        written=int(written),
        dry_run=bool(dry_run),
        warnings=tuple(warnings),
    )


# --------------------------------------------------------------------------- #
# The step's entry point (``python -m`` / ``engine/jobs/mmm-act/main.py``)
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    """Build the decide step's argument parser.

    Returns:
        An ``argparse.ArgumentParser`` whose defaults are the production
        contract (21-candidate profit scan, 7-day window, 28-day fresh window,
        1.0 drift threshold) and a *live-write* repository.
    """
    parser = argparse.ArgumentParser(
        description="Run the act job's decide step: model -> profit-max scan -> "
        "guardrails -> darpa.decisions.",
    )
    parser.add_argument("--as-of", help="run date, ISO-8601 (YYYY-MM-DD); defaults to today (UTC)")
    parser.add_argument("--dry-run", action="store_true",
                        help="compute the plan and the freezes; write nothing")
    parser.add_argument("--candidates", type=int, default=PROFIT_SCAN_CANDIDATES,
                        help=f"candidate totals in the profit scan (default {PROFIT_SCAN_CANDIDATES})")
    parser.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS,
                        help=f"optimisation window, days (default {DEFAULT_WINDOW_DAYS} = next week)")
    parser.add_argument("--attribution-window-days", type=int, default=FRESH_ATTRIBUTION_WINDOW_DAYS,
                        help="trailing window for the fresh-attribution check "
                             f"(default {FRESH_ATTRIBUTION_WINDOW_DAYS})")
    parser.add_argument("--freeze-threshold", type=float, default=FREEZE_DRIFT_THRESHOLD,
                        help="relative drift that freezes a channel "
                             f"(default {FREEZE_DRIFT_THRESHOLD} = >2x the model)")
    parser.add_argument("--min-change-usd", type=float, default=DEFAULT_MIN_CHANGE_USD,
                        help="smallest daily-budget change worth a decision row "
                             f"(default {DEFAULT_MIN_CHANGE_USD})")
    parser.add_argument("--updated-by", default="darpa-mmm-act",
                        help="control_flags.updated_by stamped on freeze rows")
    parser.add_argument("--project", default=bq_mod.PROJECT)
    parser.add_argument("--dataset", default=bq_mod.DATASET)
    parser.add_argument("--bucket", default=None,
                        help="artifact bucket (default: GcsArtifactStore.BUCKET)")
    parser.add_argument("--quiet", action="store_true",
                        help="log a one-line summary instead of the JSON block")
    return parser


def build_model_source(bucket: Optional[str] = None, *, client=None, model_loader=None) -> ModelSource:
    """The production model source: GCS artifacts + ``darpa.model_artifacts``.

    Args:
        bucket: Artifact bucket override (``None`` = the module default).
        client: A ``google.cloud.storage.Client`` (tests inject a fake).
        model_loader: Callable ``path -> model`` for a netCDF artifact.

    Returns:
        A :class:`GcsModelSource` over the artifact store and the BigQuery
        summary.
    """
    store = GcsArtifactStore(
        bucket_name=bucket or GcsArtifactStore.BUCKET,
        client=client,
        model_loader=model_loader,
    )
    return GcsModelSource(store, BigQueryModelArtifacts())


def build_repository(project: str = bq_mod.PROJECT, dataset: str = bq_mod.DATASET,
                     *, client=None) -> DecideRepository:
    """The production repository: ``darpa.decisions`` + ``control_flags`` writes.

    Args:
        project: GCP project.
        dataset: BigQuery dataset.
        client: Optional pre-built BigQuery client (tests inject a fake).

    Returns:
        A :class:`BigQueryDecideRepository`.
    """
    return BigQueryDecideRepository(project=project, dataset=dataset, client=client)


def run(
    as_of: dt.date,
    *,
    model_source: Optional[ModelSource] = None,
    repo: Optional[DecideRepository] = None,
    candidates: int = PROFIT_SCAN_CANDIDATES,
    window_days: int = DEFAULT_WINDOW_DAYS,
    attribution_window_days: int = FRESH_ATTRIBUTION_WINDOW_DAYS,
    freeze_threshold: float = FREEZE_DRIFT_THRESHOLD,
    min_change_usd: float = DEFAULT_MIN_CHANGE_USD,
    updated_by: str = "darpa-mmm-act",
    policy: guardrails.Policy = guardrails.DEFAULT_POLICY,
    dry_run: bool = False,
    decide_fn=None,
    optimize=None,
    writable_channels: Optional[Sequence[str]] = None,
) -> DecideResult:
    """Run the decide step with production wiring unless collaborators are injected.

    Args:
        as_of: The run date (the decision ids and the window key off it).
        model_source: :class:`ModelSource`; built from GCS/BigQuery when None.
        repo: :class:`DecideRepository`; built on BigQuery when None.
        candidates: Profit-scan grid points.
        window_days: Optimisation window length.
        attribution_window_days: Trailing window for the fresh check.
        freeze_threshold: Relative drift that freezes a channel.
        min_change_usd: Smallest change worth a row.
        updated_by: ``control_flags.updated_by`` for freeze rows.
        policy: Guardrail policy (defaults to the measured ``DEFAULT_POLICY``).
        dry_run: Compute everything, write nothing.
        decide_fn: Injected ``decide`` function (tests).
        optimize: Injected allocator with ``module.optimize_budget``'s signature
            (tests; production uses the real ``pymc_marketing`` allocator).
        writable_channels: Restrict the optimisable set (tests/operators).

    Returns:
        A :class:`DecideResult`.
    """
    decide_fn = decide_fn or decide
    model_source = model_source or build_model_source()
    repo = repo or build_repository()

    kwargs: dict = {}
    if optimize is not None:
        kwargs["optimize"] = optimize
    if writable_channels is not None:
        kwargs["writable_channels"] = writable_channels

    return decide_fn(
        model_source=model_source,
        repo=repo,
        as_of=as_of,
        policy=policy,
        window_days=window_days,
        candidates=candidates,
        freeze_threshold=freeze_threshold,
        attribution_window_days=attribution_window_days,
        min_change_usd=min_change_usd,
        updated_by=updated_by,
        dry_run=dry_run,
        **kwargs,
    )


def summarize(result: DecideResult, window_days: int = DEFAULT_WINDOW_DAYS) -> dict:
    """Render a :class:`DecideResult` as the JSON run record (Cloud Logging).

    Args:
        result: A :class:`DecideResult`.
        window_days: Length of the optimisation window, so the per-channel
            *daily* budgets printed here agree with the window the plan covers.

    Returns:
        A JSON-safe dict: the plan, every decision row, the freezes, and every
        warning a human should read.
    """
    plan = result.best_plan
    days = max(1, int(window_days))
    return {
        "step": "decide",
        "as_of": result.as_of.isoformat() if hasattr(result.as_of, "isoformat") else str(result.as_of),
        "model_run_id": result.run_id,
        "total_weekly_budget": round(float(result.total_weekly_budget), 2),
        "total_overridden": bool(result.total_overridden),
        "plan": {
            "total_budget": round(float(plan.total_budget), 2),
            "predicted_margin": round(float(plan.predicted_margin), 2),
            "profit": round(float(plan.profit), 2),
            "budgets_daily": {
                str(c): round(float(v) / days, 2) for c, v in (plan.budgets or {}).items()
            },
        },
        "scanned_totals": [round(float(p.total_budget), 2) for p in result.scanned],
        "decisions": [row.as_dict() for row in result.decisions],
        "freezes": [
            {
                "campaign_id": flag.campaign_id,
                "flag_name": flag.flag_name,
                "flag_value": flag.flag_value,
                "fresh_mpd": round(float(flag.fresh_mpd), 4),
                "model_coefficient": round(float(flag.model_coefficient), 4),
                "drift": round(float(flag.drift), 4),
                "note": flag.note,
            }
            for flag in result.freezes
        ],
        "held_channels": list(result.held_channels),
        "frozen_channels": list(result.frozen_channels),
        "company_over_ceiling": round(float(result.company_over), 2),
        "written": int(result.written),
        "dry_run": bool(result.dry_run),
        "warnings": list(result.warnings),
    }


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    decide_fn=None,
    model_source: Optional[ModelSource] = None,
    repo: Optional[DecideRepository] = None,
) -> int:
    """CLI entry point for the decide step — called by ``mmm-act``'s ``main``.

    Args:
        argv: Argument list (defaults to ``sys.argv[1:]``).
        decide_fn: Injected ``decide`` function (tests).
        model_source: Injected model source (tests).
        repo: Injected repository (tests).

    Returns:
        Process exit code: 0 on success, 1 when decide fails (the container
        should fail loudly rather than publish a plan it could not compute),
        2 for an unparseable ``--as-of``.
    """
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    log = logging.getLogger("mmm-act")

    if args.as_of:
        try:
            as_of = dt.date.fromisoformat(args.as_of)
        except ValueError:
            print(f"--as-of is not an ISO date: {args.as_of!r}", file=sys.stderr)
            return 2
    else:
        as_of = dt.datetime.now(dt.timezone.utc).date()

    try:
        result = run(
            as_of,
            model_source=model_source or build_model_source(bucket=args.bucket),
            repo=repo or build_repository(args.project, args.dataset),
            candidates=args.candidates,
            window_days=args.window_days,
            attribution_window_days=args.attribution_window_days,
            freeze_threshold=args.freeze_threshold,
            min_change_usd=args.min_change_usd,
            updated_by=args.updated_by,
            dry_run=args.dry_run,
            decide_fn=decide_fn,
        )
    except Exception as exc:  # noqa: BLE001 - the container must exit non-zero
        log.error("decide failed: %s", exc, exc_info=True)
        print(f"mmm-act decide failed: {exc}", file=sys.stderr)
        return 1

    record = summarize(result, window_days=args.window_days)
    for warning in record["warnings"]:
        log.warning("%s", warning)
    log.info(
        "decide: model %s -> plan %.2f/week (profit %.2f), %d decision(s), %d freeze(s), %d written%s",
        record["model_run_id"],
        record["plan"]["total_budget"],
        record["plan"]["profit"],
        len(record["decisions"]),
        len(record["freezes"]),
        record["written"],
        " (dry run)" if record["dry_run"] else "",
    )
    if args.quiet:
        print(
            json.dumps(
                {
                    "as_of": record["as_of"],
                    "plan_total": record["plan"]["total_budget"],
                    "decisions": len(record["decisions"]),
                    "freezes": len(record["freezes"]),
                    "written": record["written"],
                    "dry_run": record["dry_run"],
                },
                sort_keys=True,
            )
        )
    else:
        print(json.dumps(record, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover - container / manual run
    raise SystemExit(main())

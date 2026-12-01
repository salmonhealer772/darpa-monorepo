"""Tests for the learn job — the SDD's §6 anchor, §6 diagnostic, and §8 artifacts.

Offline by construction: no BigQuery, no GCS, no MCMC. The PyMC-Marketing MMM
is stood in for by :class:`FakeMMM`, which records the call order and carries a
synthetic ``saturation_beta`` posterior, so the orchestration in
``learn.run()`` is exercised end to end without sampling.

Run from the repo root::

    python -m pytest engine/tests/test_learn.py -q
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

# The engine keeps its modules flat under ``src/`` (``import module`` is what
# the runtime does), so make that directory importable. ``conftest.py`` already
# does this for a full-suite run; resolving it here too keeps the file runnable
# on its own (``pytest engine/tests/test_learn.py``) despite the extra directory
# level.
_HERE = Path(__file__).resolve()


def _engine_src() -> Path:
    """The directory holding ``learn.py`` — ``engine/src``, from either location."""
    for candidate in (_HERE.parents[1] / "src", _HERE.parents[2] / "src"):
        if (candidate / "learn.py").is_file():
            return candidate
    raise RuntimeError(f"cannot locate engine/src relative to {_HERE}")


SRC = _engine_src()
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

pd = pytest.importorskip("pandas", reason="the engine requires pandas")
np = pytest.importorskip("numpy", reason="the engine requires numpy")
xr = pytest.importorskip("xarray", reason="the posterior summaries need xarray")

import learn  # noqa: E402  (after the sys.path bootstrap)
import module  # noqa: E402

# The 8 campaigns + meta, exactly as module.build_mmm scopes them.
CHANNELS = [*module.CAMPAIGN_IDS, *module.READ_ONLY_CHANNELS]
PMax = "21366937104"          # 784 attributed bookings — the strong anchor
ACTIVITIES = "12143548"       # 397
CTB = "19760378769"           # 0 attributable bookings — blind
OUTDOOR = "51897508"          # 0 — blind


# --------------------------------------------------------------------------- #
# Fixtures: synthetic frames and a recording stand-in for the MMM.
# --------------------------------------------------------------------------- #
def _stub_bigquery() -> None:
    """Make ``import features`` work with no google-cloud-bigquery installed.

    ``features.py`` imports ``from google.cloud import bigquery`` at module
    scope; the tests hand it a fake client, so the real package is only needed
    to satisfy the import.
    """
    import types

    if "google.cloud.bigquery" in sys.modules:
        return
    google = sys.modules.setdefault("google", types.ModuleType("google"))
    cloud = sys.modules.setdefault("google.cloud", types.ModuleType("google.cloud"))
    bigquery = types.ModuleType("google.cloud.bigquery")
    bigquery.Client = object
    google.cloud = cloud
    cloud.bigquery = bigquery
    sys.modules["google.cloud.bigquery"] = bigquery


def spend_frame(days: int = 30, *, start: date = date(2024, 1, 1), seed: int = 1):
    """X in the shape ``features.build_features`` returns: date as the INDEX."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range(start, periods=days, freq="D")
    data = {}
    for i, channel in enumerate(CHANNELS):
        data[channel] = np.clip(10.0 * (i + 1) + rng.normal(0, 2.0, days), 0.0, None)
    # CTB and Outdoor Ed spend in ONE lump — the real blind-channel shape.
    data[CTB] = np.zeros(days)
    data[CTB][3] = 250.0
    data[OUTDOOR] = np.zeros(days)
    data[OUTDOOR][10] = 100.0
    X = pd.DataFrame(data, index=pd.Index(dates, name="date"))
    return X


def attribution_frame(days: int = 30, *, start: date = date(2024, 1, 1)):
    """The attribution ⋈ margin join: campaign_id, booking_number, date, margin."""
    rows = []
    # PMax: 9 bookings, $50 margin each; Activities: 4 bookings, $100 each.
    for i in range(9):
        rows.append(
            {
                "campaign_id": PMax,
                "booking_number": f"B-{i}",
                "date": pd.Timestamp(start + timedelta(days=i)),
                "contribution_margin": 50.0,
            }
        )
    for i in range(4):
        rows.append(
            {
                "campaign_id": ACTIVITIES,
                "booking_number": f"C-{i}",
                "date": pd.Timestamp(start + timedelta(days=i)),
                "contribution_margin": 100.0,
            }
        )
    return pd.DataFrame(rows)


class FakeIdata:
    """Just enough ``xr.DataTree`` for the code under test."""

    def __init__(self, posterior: xr.Dataset):
        self.posterior = posterior
        self.written: dict[str, int] = {}

    def to_netcdf(self, path: str) -> None:
        Path(path).write_text("fake-trace")
        self.written[path] = 1


class FakeMMM:
    """Records the learn run's calls; carries a synthetic posterior."""

    date_column = "date"
    channel_columns = CHANNELS

    def __init__(self, *, coefficient_ci: dict | None = None):
        self.events: list[str] = []
        self.calibration = None
        self.calibration_call: dict | None = None
        self.fit_kwargs: dict | None = None
        self.model = None
        self.idata = None
        self.saved_to: str | None = None
        self._coefficient_ci = coefficient_ci or {}

    # -- graph ---------------------------------------------------------------
    def build_model(self, X, y=None):
        self.events.append("build_model")
        self.model = object()
        self.built_with = (X, y)

    def add_cost_per_target_calibration(self, *, data, calibration_data,
                                       target_per_cost=False):
        # The real library raises if the graph is missing; record it instead so
        # the ordering contract is asserted once, in the run() test.
        self.calibrated_before_build = self.model is None
        self.events.append("calibrate")
        self.calibration_call = {
            "data": data,
            "calibration_data": calibration_data,
            "target_per_cost": target_per_cost,
        }
        self.calibration = calibration_data
        return self

    # -- fit -----------------------------------------------------------------
    def fit(self, X, y=None, **kwargs):
        self.events.append("fit")
        self.fit_kwargs = kwargs
        self.fit_target = y
        rng = np.random.default_rng(0)
        draws = np.abs(rng.normal(0.5, 0.05, size=(2, 50, len(CHANNELS))))
        posterior = xr.Dataset(
            {
                "saturation_beta": (("chain", "draw", "channel"), draws),
                "saturation_lambda": (
                    ("chain", "draw", "channel"),
                    np.abs(rng.normal(1.0, 0.1, size=(2, 50, len(CHANNELS)))),
                ),
                "adstock_alpha": (
                    ("chain", "draw", "channel"),
                    np.abs(rng.normal(0.2, 0.02, size=(2, 50, len(CHANNELS)))),
                ),
            },
            coords={"channel": CHANNELS},
        )
        # A channel with a CI that spans zero (can't be told from "no effect").
        for channel, (low, high) in self._coefficient_ci.items():
            idx = CHANNELS.index(channel)
            posterior["saturation_beta"][:, :, idx] = np.linspace(low, high, 100).reshape(2, 50)
        self.idata = FakeIdata(posterior)
        return self.idata

    # -- post-fit ------------------------------------------------------------
    @property
    def incrementality(self):
        # The model's own profit-per-dollar, on the channel dimension only.
        return _FakeIncrementality()

    def save(self, path: str, **kwargs):
        Path(path).write_text("fake-model")
        self.saved_to = path


class _FakeIncrementality:
    def contribution_over_spend(self, frequency="all_time", **kwargs):
        # PMax earns $2.00/$1; every other channel $1.00/$1.
        values = np.ones((2, 50, len(CHANNELS)))
        values[:, :, CHANNELS.index(PMax)] = 2.0
        return xr.DataArray(
            values,
            dims=("chain", "draw", "channel"),
            coords={"channel": CHANNELS},
        )


class FakeBlob:
    def __init__(self, name, store, order):
        self.name = name
        self._store = store
        self._order = order

    def upload_from_filename(self, path):
        self._store[self.name] = Path(path).read_text()
        self._order.append(("gcs", self.name))

    def upload_from_string(self, data, content_type=None):
        self._store[self.name] = data
        self._order.append(("gcs", self.name))


class FakeBucket:
    def __init__(self, store, order):
        self._store = store
        self._order = order

    def blob(self, name):
        return FakeBlob(name, self._store, self._order)


class FakeStorage:
    def __init__(self, order=None):
        self.store: dict[str, str] = {}
        self.order = order if order is not None else []

    def bucket(self, name):
        self.bucket_name = name
        return FakeBucket(self.store, self.order)


class _Result:
    def result(self):
        return []


class FakeBQ:
    def __init__(self, frames: dict[str, pd.DataFrame] | None = None, order=None):
        self.queries: list[str] = []
        self.inserts: list[tuple[str, list[dict]]] = []
        self.order = order if order is not None else []
        self._frames = frames or {}

    def query(self, sql, job_config=None):
        self.queries.append(sql)
        return self

    def to_dataframe(self):
        # Only the attribution query returns rows; DDL returns nothing.
        for marker, frame in self._frames.items():
            if marker in self.queries[-1]:
                return frame
        return pd.DataFrame()

    def result(self):
        return []

    def insert_rows_json(self, table, rows):
        self.inserts.append((table, rows))
        self.order.append(("bq", table))
        return []


# --------------------------------------------------------------------------- #
# module.add_attribution_calibration — the §6 anchor.
# --------------------------------------------------------------------------- #
def test_calibration_frame_is_profit_per_dollar_with_sample_size_sigma():
    """cost_per_target = SUM(margin)/SUM(spend); sigma floors at the bias."""
    X = spend_frame()
    attributed = attribution_frame()
    mmm = FakeMMM()

    calibration = module.add_attribution_calibration(mmm, X, attributed)

    # Only channels with attributed bookings are anchored — ordered by the
    # model's channel order, not the table's.
    assert list(calibration.columns) == ["channel", "cost_per_target", "sigma"]
    assert list(calibration["channel"]) == [ACTIVITIES, PMax]

    window = X.loc[X.index <= attributed["date"].max()]
    pmax_row = calibration.set_index("channel").loc[PMax]
    expected = 9 * 50.0 / window[PMax].sum()
    assert pmax_row["cost_per_target"] == pytest.approx(expected)

    # sigma = sqrt(0.5^2 + (1/sqrt(n))^2), graded by booking count (n = 9).
    assert pmax_row["sigma"] == pytest.approx((0.25 + 1 / 9) ** 0.5)
    activities_row = calibration.set_index("channel").loc[ACTIVITIES]
    assert activities_row["sigma"] == pytest.approx((0.25 + 1 / 4) ** 0.5)
    # More evidence -> tighter anchor.
    assert pmax_row["sigma"] < activities_row["sigma"]


def test_calibration_is_outcome_per_cost_and_gets_a_money_spend_frame():
    """The library is called with target_per_cost=True and MONEY spend in X."""
    mmm = FakeMMM()

    module.add_attribution_calibration(mmm, spend_frame(), attribution_frame())

    call = mmm.calibration_call
    assert call["target_per_cost"] is True
    # pymc-marketing needs a real date column; features returns the date as the
    # index, so it has to be materialised before the hand-off.
    assert "date" in call["data"].columns
    assert set(call["calibration_data"].columns) == {"channel", "cost_per_target", "sigma"}
    assert call["calibration_data"]["cost_per_target"].gt(0).all()


def test_channels_with_zero_attributed_bookings_are_omitted():
    """A blind channel is not anchored at all — the model infers it."""
    calibration = module.add_attribution_calibration(FakeMMM(), spend_frame(), attribution_frame())

    assert CTB not in set(calibration["channel"])
    assert OUTDOOR not in set(calibration["channel"])
    assert "meta" not in set(calibration["channel"])


def test_spend_denominator_covers_the_attribution_window_not_all_history():
    """A 3-year X with 2-year attribution must not understate profit-per-dollar."""
    X = spend_frame(days=60, start=date(2024, 1, 1))
    # Attribution evidence only in the LAST 10 days of the frame.
    attributed = attribution_frame(days=10, start=date(2024, 2, 20))
    mmm = FakeMMM()

    calibration = module.add_attribution_calibration(mmm, X, attributed)

    lo, hi = attributed["date"].min(), attributed["date"].max()
    recent = X.loc[(X.index >= lo) & (X.index <= hi)]
    assert 0 < len(recent) < len(X), "the attribution window must be a strict subset"
    row = calibration.set_index("channel").loc[PMax]
    assert row["cost_per_target"] == pytest.approx(9 * 50.0 / recent[PMax].sum())
    # The full-history denominator would be materially smaller; prove we are not
    # using it, or the "anchor" would be ~6x too low.
    assert row["cost_per_target"] != pytest.approx(9 * 50.0 / X[PMax].sum())


def test_attributed_profit_with_no_spend_is_an_error_not_a_silent_zero():
    X = spend_frame()
    X[PMax] = 0.0
    with pytest.raises(ValueError, match="profit-per-dollar is undefined"):
        module.add_attribution_calibration(FakeMMM(), X, attribution_frame())


def test_unknown_campaign_rows_are_dropped_not_fatal():
    """A retired campaign in the attribution table must not kill the fit."""
    attributed = attribution_frame()
    retired = attributed.iloc[[0]].copy()
    retired["campaign_id"] = "99999999999"
    mmm = FakeMMM()

    calibration = module.add_attribution_calibration(
        mmm, spend_frame(), pd.concat([attributed, retired], ignore_index=True)
    )

    assert "99999999999" not in set(calibration["channel"])
    assert PMax in set(calibration["channel"])


def test_no_attribution_leaves_the_model_uncalibrated():
    """Empty evidence -> no library call at all, and an empty frame back."""
    mmm = FakeMMM()
    empty = pd.DataFrame(columns=["campaign_id", "booking_number", "date", "contribution_margin"])

    calibration = module.add_attribution_calibration(mmm, spend_frame(), empty)

    assert calibration.empty
    assert list(calibration.columns) == ["channel", "cost_per_target", "sigma"]
    assert mmm.calibration_call is None


def test_missing_columns_are_named_in_the_error():
    attributed = attribution_frame().drop(columns=["contribution_margin"])
    with pytest.raises(ValueError, match="contribution_margin"):
        module.add_attribution_calibration(FakeMMM(), spend_frame(), attributed)


# --------------------------------------------------------------------------- #
# module.diagnose_channel_identifiability — the blind-channel check.
# --------------------------------------------------------------------------- #
def test_blind_channel_with_no_spend_variance_is_flagged():
    """CTB spends in one lump: < 5 distinct non-zero values, so no curve."""
    X = spend_frame()

    unidentifiable = module.diagnose_channel_identifiability(FakeMMM(), X)

    assert CTB in unidentifiable
    assert OUTDOOR in unidentifiable
    assert PMax not in unidentifiable


def test_coefficient_interval_spanning_zero_is_flagged():
    """A channel whose 95% interval includes zero cannot be told from no effect."""
    X = spend_frame()
    mmm = FakeMMM(coefficient_ci={ACTIVITIES: (-0.2, 0.40)})
    mmm.fit(X)

    unidentifiable = module.diagnose_channel_identifiability(mmm, X)

    assert ACTIVITIES in unidentifiable
    assert PMax not in unidentifiable


def test_healthy_channel_is_identified():
    X = spend_frame()
    mmm = FakeMMM()
    mmm.fit(X)

    assert module.diagnose_channel_identifiability(mmm, X) == {CTB, OUTDOOR}


def test_unfitted_model_runs_the_variance_test_only():
    """No posterior -> no CI test, no crash (only the spend-variance rule)."""
    class Unfitted:
        channel_columns = CHANNELS
        date_column = "date"

    assert module.diagnose_channel_identifiability(Unfitted(), spend_frame()) == {CTB, OUTDOOR}


def test_fitted_model_without_the_coefficient_is_an_error():
    class Broken:
        channel_columns = CHANNELS
        idata = type("I", (), {"posterior": xr.Dataset()})()

    with pytest.raises(ValueError, match="saturation_beta"):
        module.diagnose_channel_identifiability(Broken(), spend_frame())


# --------------------------------------------------------------------------- #
# learn.py — the bias probe and the §8 artifact rows.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "ratio, expected",
    [
        (5.0, learn.OVER_CREDIT),
        (1.51, learn.OVER_CREDIT),
        (1.5, learn.CONSISTENT),      # the band is exclusive
        (1.0, learn.CONSISTENT),
        (0.67, learn.CONSISTENT),
        (0.5, learn.UNDER_COUNT),
        (None, learn.UNMEASURED),
        (float("nan"), learn.UNMEASURED),
        (0.0, learn.UNDER_COUNT),
    ],
)
def test_bias_direction_bands(ratio, expected):
    assert learn.bias_direction(ratio) == expected


def test_bias_probe_compares_attributed_to_the_models_own_profit_per_dollar():
    calibration = pd.DataFrame(
        {"channel": [PMax, ACTIVITIES], "cost_per_target": [3.0, 1.0], "sigma": [0.5, 0.6]}
    )
    # PMax: attributed 3.0 vs model 2.0 -> 1.5 -> consistent.
    # Activities: attributed 1.0 vs model 2.0 -> 0.5 -> under_count.
    directions = learn.bias_directions(calibration, {PMax: 2.0, ACTIVITIES: 2.0})

    assert directions[PMax] == learn.CONSISTENT
    assert directions[ACTIVITIES] == learn.UNDER_COUNT


def test_bias_probe_says_unmeasured_without_a_model_ratio():
    calibration = pd.DataFrame(
        {"channel": [PMax], "cost_per_target": [3.0], "sigma": [0.5]}
    )
    assert learn.bias_directions(calibration, {}) == {PMax: learn.UNMEASURED}


def test_attribution_counts_include_zero_evidence_channels():
    assert learn.attribution_counts(attribution_frame(), CHANNELS) == {
        **{c: 0 for c in CHANNELS},
        PMax: 9,
        ACTIVITIES: 4,
    }


def test_artifact_rows_match_the_sdd_contract():
    stats = {
        PMax: {
            "coefficient": 0.5,
            "coefficient_ci_low": 0.4,
            "coefficient_ci_high": 0.6,
            "saturation_param": 1.0,
            "adstock_param": 0.2,
        }
    }
    rows = learn.artifact_rows(
        run_id="mmm-test",
        trained_at="2026-11-30T00:00:00Z",
        channels=CHANNELS,
        stats=stats,
        counts=learn.attribution_counts(attribution_frame(), CHANNELS),
        directions={PMax: learn.CONSISTENT},
        unidentifiable=[CTB],
    )

    assert [r["channel"] for r in rows] == CHANNELS
    assert len(rows) == 9
    expected_columns = {
        "run_id", "channel", "coefficient", "coefficient_ci_low",
        "coefficient_ci_high", "saturation_param", "adstock_param",
        "attribution_n", "bias_direction", "identifiable", "trained_at",
    }
    assert set(rows[0]) == expected_columns

    by_channel = {r["channel"]: r for r in rows}
    assert by_channel[PMax]["attribution_n"] == 9
    assert by_channel[PMax]["bias_direction"] == learn.CONSISTENT
    assert by_channel[CTB]["attribution_n"] == 0
    assert by_channel[CTB]["bias_direction"] == learn.UNMEASURED
    assert by_channel[CTB]["identifiable"] is False
    assert by_channel[CTB]["coefficient"] is None   # no invented number
    assert all(r["identifiable"] is True for r in rows if r["channel"] != CTB)
    # JSON-safe: BigQuery's streaming insert refuses numpy scalars.
    import json

    json.dumps(rows)


def test_run_id_and_artifact_paths_are_deterministic():
    when = datetime(2026, 11, 30, 12, 34, 56, tzinfo=timezone.utc)
    assert learn.make_run_id(when) == "mmm-20261130T123456Z"

    paths = learn.artifact_paths("mmm-20261130T123456Z", "bucket-x")
    assert paths["prefix"] == "gs://bucket-x/mmm/artifacts/mmm-20261130T123456Z"
    assert paths["model"].endswith("/model.nc")
    assert paths["latest"] == "gs://bucket-x/mmm/latest.json"


# --------------------------------------------------------------------------- #
# learn.run() — the whole orchestration, with fakes standing in for the I/O.
# --------------------------------------------------------------------------- #
def _synthetic_features():
    X = spend_frame(days=40)
    y = pd.Series(np.linspace(100, 140, len(X)), index=X.index, name="contribution_margin")
    return X, y


def test_run_orders_build_then_calibrate_then_fit_and_writes_everything():
    mmm = FakeMMM()
    order: list[tuple[str, str]] = []
    storage = FakeStorage(order)
    bq = FakeBQ({"clientco_booking_google_ads_attribution": attribution_frame()}, order)

    summary = learn.run(
        bq_client=bq,
        storage_client=storage,
        feature_builder=_synthetic_features,
        model_factory=lambda **kwargs: mmm,
        now=datetime(2026, 11, 30, 6, 0, 0, tzinfo=timezone.utc),
    )

    # The calibration attaches a likelihood to an existing graph, so the model
    # must be built first and fit must not rebuild it away.
    assert mmm.events == ["build_model", "calibrate", "fit"]
    assert mmm.calibrated_before_build is False
    assert summary["run_id"] == "mmm-20261130T060000Z"

    # §8: one model_artifacts row per channel, appended once.
    table, rows = bq.inserts[0]
    assert table == learn.MODEL_ARTIFACTS_TABLE
    assert len(rows) == 9
    assert {r["channel"] for r in rows} == set(CHANNELS)
    assert summary["identifiability"] == sorted([CTB, OUTDOOR])

    # GCS: model, trace, metadata and the latest pointer.
    written = set(storage.store)
    assert written == {
        f"mmm/artifacts/{summary['run_id']}/model.nc",
        f"mmm/artifacts/{summary['run_id']}/trace.nc",
        f"mmm/artifacts/{summary['run_id']}/metadata.json",
        "mmm/latest.json",
    }
    # The pointer is published LAST: act must never see a run whose
    # model_artifacts rows have not landed yet.
    assert order.index(("bq", learn.MODEL_ARTIFACTS_TABLE)) < order.index(
        ("gcs", "mmm/latest.json")
    )

    import json

    pointer = json.loads(storage.store["mmm/latest.json"])
    assert pointer["run_id"] == summary["run_id"]
    assert pointer["model"].endswith("model.nc")

    # The anchor reached the model for the two evidence-bearing channels only.
    assert set(mmm.calibration["channel"]) == {ACTIVITIES, PMax}


def test_run_reads_attribution_with_the_status_filter_and_the_blacklist():
    bq = FakeBQ({"clientco_booking_google_ads_attribution": attribution_frame()})
    learn.run(
        bq_client=bq,
        storage_client=FakeStorage(),
        feature_builder=_synthetic_features,
        model_factory=lambda **kwargs: FakeMMM(),
    )

    sql = next(q for q in bq.queries if "clientco_booking_google_ads_attribution" in q)
    assert "clientco_booking_google_ads_attribution" in sql
    assert "attribution_status = 'attributed'" in sql
    assert "derived_min_ingested_at" in sql
    assert "DISTINCT" in sql   # a booking must not be counted twice


def test_features_keeps_the_fake_timestamp_blacklist_not_a_whitelist():
    """§7 gotcha 1: exclude derived_min_ingested_at only — keep Close margin."""
    _stub_bigquery()
    import features

    class _Q:
        def __init__(self, frame):
            self._frame = frame

        def to_dataframe(self):
            return self._frame

    class _Client:
        def __init__(self):
            self.sql: list[str] = []

        def query(self, sql):
            self.sql.append(sql)
            if "daily_meta" in sql and "daily_google_ads" not in sql:
                return _Q(pd.DataFrame({"date": [date(2024, 1, 1)], "meta": [5.0]}))
            if "daily_contribution_margin" in sql:
                return _Q(
                    pd.DataFrame(
                        {"date": [date(2024, 1, 1)], "contribution_margin": [120.0]}
                    )
                )
            if "daily_google_ads" in sql:
                return _Q(
                    pd.DataFrame(
                        {
                            "date": [date(2024, 1, 1)] * 8,
                            "campaign_id": list(module.CAMPAIGN_IDS),
                            "spend": [1.0] * 8,
                        }
                    )
                )
            return _Q(pd.DataFrame())

    client = _Client()
    X, y = features.build_features(client=client)

    y_sql = next(s for s in client.sql if "daily_contribution_margin" in s)
    assert "!= 'derived_min_ingested_at'" in y_sql
    assert "clientcoSearchBookings" not in y_sql
    assert "close_won_date" not in y_sql
    assert list(X.columns) == list(features.CHANNELS)
    assert y.iloc[0] == pytest.approx(120.0)


def _tiny_frame(days: int = 5):
    """A minimal X: date index, one column per channel, all values distinct."""
    dates = pd.date_range(date(2024, 1, 1), periods=days, freq="D")
    return pd.DataFrame(
        {c: np.arange(days, dtype=float) + i for i, c in enumerate(CHANNELS)},
        index=pd.Index(dates, name="date"),
    )


def test_align_target_rekeys_the_date_indexed_target_onto_the_frame():
    """features returns y keyed by date; the fit needs X's positional index."""
    X = _tiny_frame(5)
    frame = learn._spend_frame(X)
    y = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0], index=X.index, name="contribution_margin")

    aligned = learn.align_target(y, frame)

    assert aligned.index.equals(frame.index)
    assert aligned.name == "contribution_margin"
    assert aligned.tolist() == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_align_target_follows_the_frames_date_order_not_the_ys():
    X = _tiny_frame(4)
    frame = learn._spend_frame(X).sort_values("date", ascending=False).reset_index(drop=True)
    y = pd.Series([10.0, 20.0, 30.0, 40.0], index=X.index)

    aligned = learn.align_target(y, frame)

    assert aligned.tolist() == [40.0, 30.0, 20.0, 10.0]


def test_align_target_refuses_a_day_of_spend_with_no_target():
    X = _tiny_frame(4)
    frame = learn._spend_frame(X)
    y = pd.Series([10.0, 20.0], index=X.index[:2])  # two days short

    with pytest.raises(ValueError, match="no value for"):
        learn.align_target(y, frame)


def test_align_target_passes_an_already_aligned_series_straight_through():
    X = _tiny_frame(3)
    frame = learn._spend_frame(X)
    y = pd.Series([1.0, 2.0, 3.0], index=frame.index)

    assert learn.align_target(y, frame) is y


def test_run_fits_on_an_index_aligned_target():
    """The real library rejects a mismatched X/y index — the run must align it."""
    mmm = FakeMMM()
    learn.run(
        bq_client=FakeBQ({"clientco_booking_google_ads_attribution": attribution_frame()}),
        storage_client=FakeStorage(),
        feature_builder=_synthetic_features,
        model_factory=lambda **kwargs: mmm,
    )

    assert mmm.fit_target is not None
    assert mmm.fit_target.index.equals(pd.RangeIndex(len(mmm.fit_target)))
    # _synthetic_features is increasing with the date, so alignment must not
    # shuffle the values out of date order.
    assert mmm.fit_target.is_monotonic_increasing


# --------------------------------------------------------------------------- #
# The §8 contract: the DDL, the rows and the summary all name the same columns.
# --------------------------------------------------------------------------- #
def test_model_artifacts_ddl_matches_the_sdd_schema():
    ddl = learn.MODEL_ARTIFACTS_DDL

    assert "CREATE TABLE IF NOT EXISTS" in ddl          # the run bootstraps itself
    assert learn.MODEL_ARTIFACTS_TABLE in ddl
    assert "PARTITION BY DATE(trained_at)" in ddl
    assert "CLUSTER BY run_id, channel" in ddl
    for column in learn.MODEL_ARTIFACTS_COLUMNS:
        assert column in ddl, f"{column} missing from the DDL"


def test_artifact_rows_columns_are_the_ddl_columns_in_order():
    rows = learn.artifact_rows(
        run_id="mmm-test",
        trained_at="2026-11-30T00:00:00Z",
        channels=CHANNELS,
        stats={},
        counts={c: 0 for c in CHANNELS},
        directions={},
        unidentifiable=[],
    )

    assert list(rows[0]) == list(learn.MODEL_ARTIFACTS_COLUMNS)


def test_write_model_artifacts_creates_the_table_then_appends_one_row_per_channel():
    bq = FakeBQ()
    rows = learn.artifact_rows(
        run_id="mmm-test",
        trained_at="2026-11-30T00:00:00Z",
        channels=CHANNELS,
        stats={PMax: {"coefficient": 0.5}},
        counts={c: 0 for c in CHANNELS},
        directions={},
        unidentifiable=[CTB],
    )

    written = learn.write_model_artifacts(rows, bq_client=bq)

    assert written == len(rows) == 9
    assert "CREATE TABLE IF NOT EXISTS" in bq.queries[0]
    assert bq.inserts[0][0] == learn.MODEL_ARTIFACTS_TABLE
    assert len(bq.inserts[0][1]) == 9


class _RefusingBQ(FakeBQ):
    """BigQuery's streaming insert answers with per-row errors, not an exception."""

    def insert_rows_json(self, table, rows):
        self.inserts.append((table, rows))
        return [{"index": 0, "errors": [{"reason": "invalid", "message": "no"}]}]


def test_a_refused_insert_fails_the_run_instead_of_reporting_success():
    with pytest.raises(RuntimeError, match="model_artifacts insert failed"):
        learn.write_model_artifacts([{"run_id": "x", "channel": PMax}], bq_client=_RefusingBQ())


# --------------------------------------------------------------------------- #
# The posterior reader. pymc-marketing renamed saturation_lambda -> saturation_lam.
# --------------------------------------------------------------------------- #
def _posterior(**variables):
    coords = {"channel": CHANNELS}
    dims = ("chain", "draw", "channel")
    shape = (2, 10, len(CHANNELS))
    return xr.Dataset(
        {name: (dims, np.full(shape, value)) for name, value in variables.items()},
        coords=coords,
    )


def _fitted(posterior):
    return type("Fitted", (), {"idata": FakeIdata(posterior), "channel_columns": CHANNELS})()


def test_posterior_stats_read_the_installed_pymc_marketing_variable_names():
    """1.5 calls the saturation curvature ``saturation_lam`` — read that one."""
    mmm = _fitted(
        _posterior(saturation_beta=0.5, saturation_lam=1.25, adstock_alpha=0.2)
    )

    stats = learn.posterior_channel_stats(mmm)

    assert set(stats) == set(CHANNELS)
    assert stats[PMax]["coefficient"] == pytest.approx(0.5)
    assert stats[PMax]["saturation_param"] == pytest.approx(1.25)
    assert stats[PMax]["adstock_param"] == pytest.approx(0.2)


def test_posterior_stats_still_read_the_older_saturation_lambda_name():
    mmm = _fitted(
        _posterior(saturation_beta=0.5, saturation_lambda=1.25, adstock_alpha=0.2)
    )

    assert learn.posterior_channel_stats(mmm)[PMax]["saturation_param"] == pytest.approx(1.25)


def test_posterior_stats_leave_absent_parameters_null_not_invented():
    mmm = _fitted(_posterior(saturation_beta=0.5))

    stats = learn.posterior_channel_stats(mmm)

    assert stats[PMax]["saturation_param"] is None
    assert stats[PMax]["adstock_param"] is None


def test_posterior_stats_refuse_an_unfitted_model():
    with pytest.raises(RuntimeError, match="no posterior"):
        learn.posterior_channel_stats(object())


def test_profit_per_dollar_is_empty_rather_than_wrong_when_the_probe_fails():
    class NoEvaluator:
        channel_columns = CHANNELS

    class Exploding:
        channel_columns = CHANNELS

        @property
        def incrementality(self):
            raise ValueError("no posterior yet")

    assert learn.model_profit_per_dollar(NoEvaluator()) == {}
    assert learn.model_profit_per_dollar(Exploding()) == {}


# --------------------------------------------------------------------------- #
# main() + the Cloud Run job entry point.
# --------------------------------------------------------------------------- #
def _summary(run_id: str = "mmm-20261130T060000Z") -> dict:
    return {
        "run_id": run_id,
        "trained_at": "2026-11-30T06:00:00Z",
        "channels": CHANNELS,
        "artifacts": {"prefix": "gs://bucket/mmm/artifacts/" + run_id},
        "identifiability": [],
        "model_artifacts": [],
    }


def test_learn_main_returns_zero_after_a_successful_run(monkeypatch):
    monkeypatch.setattr(learn, "run", lambda **kwargs: _summary())

    assert learn.main() == 0


def test_learn_main_turns_a_failed_fit_into_a_nonzero_exit(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("sampler diverged")

    monkeypatch.setattr(learn, "run", boom)

    assert learn.main() == 1


def _load_job_main(path):
    """Load a job ``main.py`` by path (the job directories are not packages)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("mmm_learn_job_main", path)
    assert spec is not None and spec.loader is not None
    module_ = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module_)
    return module_


def _job_main():
    """Load ``engine/jobs/mmm-learn/main.py`` by path."""
    return _load_job_main(SRC.parent / "jobs" / "mmm-learn" / "main.py")


def test_job_entry_point_finds_the_engine_and_delegates_to_learn(monkeypatch):
    job = _job_main()

    assert job.engine_src() == SRC
    # The job must not reimplement the run — it defers to learn.main() so the
    # container, the tests and the docs all exercise one code path.
    delegate = type("Delegate", (), {"main": staticmethod(lambda: 7)})()
    monkeypatch.setitem(sys.modules, "learn", delegate)

    assert job.main() == 7


def test_job_entry_point_fails_loudly_when_src_is_missing(monkeypatch, tmp_path):
    job = _job_main()
    monkeypatch.setattr(job, "_SRC_CANDIDATES", (tmp_path / "nope",))

    with pytest.raises(RuntimeError, match="engine/src not found"):
        job.engine_src()


def test_job_entry_point_imports_from_the_flat_container_layout():
    """The image is ``/app/main.py`` beside ``/app/src`` — two ancestors, no more.

    A layout that assumes the checkout depth (``parents[2]``) raises ``IndexError``
    while the module is being *imported*, so the Cloud Run job dies before any of
    its own code runs. The module is compiled under the container's real path here,
    so the depth is reproduced without needing ``/app`` to exist.
    """
    import types

    path = SRC.parent / "jobs" / "mmm-learn" / "main.py"
    code = compile(path.read_text(encoding="utf-8"), "/app/main.py", "exec")

    job = types.ModuleType("mmm_learn_job_under_test")
    job.__file__ = "/app/main.py"
    exec(code, job.__dict__)  # an unguarded parents[2] raises IndexError right here

    assert job._SRC_CANDIDATES[0] == Path("/app/src")
    assert all(isinstance(candidate, Path) for candidate in job._SRC_CANDIDATES)


# --------------------------------------------------------------------------- #
# Gaps found by exercising the job against the installed pymc-marketing 1.5
# model (`tests/test_learn_offline_fit.py` is the sampling half of that run).
# --------------------------------------------------------------------------- #
def test_model_profit_per_dollar_reads_the_incrementality_ratio():
    """The bias probe's model side is the library's own ROAS, per channel.

    Only the *failure* paths of the probe were covered; without this the happy
    path could return an empty dict and every channel would read ``unmeasured``
    while the suite stayed green.
    """
    class Fitted:
        channel_columns = CHANNELS
        incrementality = _FakeIncrementality()

    ppd = learn.model_profit_per_dollar(Fitted())

    assert set(ppd) == set(CHANNELS)
    assert ppd[PMax] == pytest.approx(2.0)      # the fake's only non-unit channel
    assert ppd[ACTIVITIES] == pytest.approx(1.0)


def test_calibration_refuses_evidence_outside_the_spend_frame():
    """A stale attribution window cannot produce a profit-per-dollar at all.

    ``lo``/``hi`` come from the evidence, so an evidence window that misses the
    spend frame would silently divide by an empty slice; it must raise.
    """
    X = spend_frame(days=30, start=date(2024, 1, 1))
    stale = attribution_frame(start=date(2026, 1, 1))

    with pytest.raises(ValueError, match="does not overlap"):
        module.add_attribution_calibration(FakeMMM(), X, stale)


def test_attribution_counts_tolerate_a_frame_without_a_campaign_column():
    """``load_attribution`` can return an empty/odd frame; counts stay 0."""
    assert learn.attribution_counts(pd.DataFrame(), CHANNELS) == {c: 0 for c in CHANNELS}
    assert learn.attribution_counts(None, CHANNELS) == {c: 0 for c in CHANNELS}


def test_run_finishes_uncalibrated_when_the_anchor_has_no_evidence():
    """An empty attribution table is not a failed fit — the model infers all 9.

    §6 omits zero-evidence channels from the anchor, so an upstream attribution
    outage must still produce a saved model, a pointer and 9 rows, or ``act``
    stops getting a model for reasons that have nothing to do with the fit.
    """
    empty = pd.DataFrame(
        columns=["campaign_id", "booking_number", "date", "contribution_margin"]
    )
    bq = FakeBQ({"clientco_booking_google_ads_attribution": empty})
    storage = FakeStorage()

    summary = learn.run(
        bq_client=bq,
        storage_client=storage,
        feature_builder=_synthetic_features,
        model_factory=lambda **kwargs: FakeMMM(),
    )

    assert summary["calibration"] == []
    assert len(summary["model_artifacts"]) == 9
    assert all(r["attribution_n"] == 0 for r in summary["model_artifacts"])
    assert all(r["bias_direction"] == learn.UNMEASURED for r in summary["model_artifacts"])
    assert "mmm/latest.json" in storage.store


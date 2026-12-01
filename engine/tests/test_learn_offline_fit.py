"""Offline end-to-end fit of the learn job with the REAL pymc-marketing model.

``test_learn.py`` stands the MMM in for a fake, which proves the orchestration but
not that learn.py's call sequence is compatible with the library. This module runs
``learn.run()`` against synthetic data with KNOWN per-channel profit-per-dollar and
the real model, using the fast MAP sampler (``method="map"`` — one optimisation,
no MCMC) so it stays test-sized.

Skipped when ``pymc-marketing`` is not installed: the engine pins it for the job
image, but the light test environment only needs pandas/numpy/xarray.

Run::

    python -m pytest engine/tests/test_learn_offline_fit.py -q
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve()
for _candidate in (_HERE.parents[1] / "src", _HERE.parents[2] / "src"):
    if (_candidate / "learn.py").is_file():
        SRC = _candidate
        break
else:  # pragma: no cover - the checkout is broken, not the code
    raise RuntimeError(f"cannot locate engine/src relative to {_HERE}")

for _path in (str(SRC), str(_HERE.parent)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

pytest.importorskip("pymc_marketing", reason="the offline fit needs the real MMM")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import learn  # noqa: E402
import module  # noqa: E402
from test_learn import FakeBQ  # noqa: E402

CHANNELS = [*module.CAMPAIGN_IDS, *module.READ_ONLY_CHANNELS]
PMax = "21366937104"
ACTIVITIES = "12143548"
clientco = "21434214431"
TOURCENTER = "1001110748"
WINE = "806052465"
WINERY = "9222446295"
CTB = "19760378769"
OUTDOOR = "51897508"
META = "meta"

#: Injected profit per $1 of spend — the truth the fit must roughly recover.
TRUTH = {
    PMax: 1.60,
    ACTIVITIES: 1.20,
    clientco: 0.80,
    TOURCENTER: 0.55,
    WINE: 0.30,
    META: 0.25,
    OUTDOOR: 0.18,
    WINERY: 0.10,
    CTB: 0.0,
}

#: Attributed bookings per channel (the anchor's evidence weight, §6).
ATTR_N = {PMax: 784, ACTIVITIES: 397, clientco: 196, TOURCENTER: 88, WINE: 7, WINERY: 2}

DAYS = 120
START = "2025-03-01"


def _adstock(values: np.ndarray, alpha: float = 0.2, l_max: int = module.LMAX_DAYS) -> np.ndarray:
    """Geometric carry-over, normalised like the library's GeometricAdstock."""
    out = np.empty_like(values)
    acc = 0.0
    for t, value in enumerate(values):
        acc = value if t == 0 else value + alpha * acc
        out[t] = acc * (1.0 - alpha)
    return out


def synthetic(days: int = DAYS, seed: int = 11):
    """X as features.build_features returns it (date index) and a known-truth y."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range(START, periods=days, freq="D")
    t = np.arange(days)
    spend = {}
    for i, channel in enumerate(CHANNELS):
        if channel == CTB:
            # The real blind-channel shape: one lump, no variance to learn from.
            spend[channel] = np.full(days, 120.0)
            continue
        base = 40.0 + 18.0 * i
        wave = 0.45 * base * np.sin(2 * np.pi * t / 120.0 + i)
        spend[channel] = np.round(np.clip(base + wave + rng.normal(0, 0.06 * base, days), 1.0, None), 2)
    X = pd.DataFrame(spend, index=pd.Index(dates, name="date"))[CHANNELS]

    seasonal = 260.0 * np.sin(2 * np.pi * t / 365.0) + 120.0 * np.sin(4 * np.pi * t / 365.0)
    contribution = sum(TRUTH[c] * _adstock(X[c].to_numpy()) for c in CHANNELS)
    y = pd.Series(
        600.0 + seasonal + contribution + rng.normal(0, 12.0, days),
        index=X.index,
        name="contribution_margin",
    )
    return X, y


def attribution(X: pd.DataFrame, factor: float = 1.0) -> pd.DataFrame:
    """Attributed bookings whose implied profit-per-dollar is TRUTH * factor."""
    rows = []
    for channel, n in ATTR_N.items():
        margin = TRUTH[channel] * factor * float(X[channel].sum()) / n
        for i in range(n):
            rows.append(
                {
                    "campaign_id": channel,
                    "booking_number": f"{channel}-{i}",
                    "date": X.index[int(i * len(X) / n)],
                    "contribution_margin": margin,
                }
            )
    return pd.DataFrame(rows)


class BinaryFakeStorage:
    """``FakeStorage`` for a real ``model.nc`` (netCDF bytes, not text)."""

    def __init__(self):
        self.store: dict[str, bytes] = {}

    def bucket(self, name):
        outer = self

        class _Blob:
            def __init__(self, blob_name):
                self.name = blob_name

            def upload_from_filename(self, path):
                outer.store[self.name] = Path(path).read_bytes()

            def upload_from_string(self, data, content_type=None):
                outer.store[self.name] = data.encode() if isinstance(data, str) else data

        class _Bucket:
            def blob(self, blob_name):
                return _Blob(blob_name)

        return _Bucket()


def _spearman(left: list[float], right: list[float]) -> float:
    a = pd.Series(left).rank().to_numpy()
    b = pd.Series(right).rank().to_numpy()
    return float(np.corrcoef(a, b)[0, 1])


def test_offline_fit_recovers_known_coefficients_and_anchors_the_evidence():
    """The whole run against real sampling: coefficients, anchor, diagnostics, outputs."""
    X, y = synthetic()
    attributed = attribution(X)
    storage = BinaryFakeStorage()
    created: dict = {}

    def factory(**kwargs):
        mmm = module.build_mmm(**kwargs)
        created["mmm"] = mmm
        return mmm

    summary = learn.run(
        bq_client=FakeBQ({"clientco_booking_google_ads_attribution": attributed}),
        storage_client=storage,
        feature_builder=lambda: (X, y),
        model_factory=factory,
        fit_kwargs={"method": "map"},
        now=datetime(2026, 11, 30, 8, 0, 0, tzinfo=timezone.utc),
    )

    # 1. the fit produced a real posterior for every channel
    rows = {row["channel"]: row for row in summary["model_artifacts"]}
    assert len(rows) == 9
    assert all(row["coefficient"] is not None for row in rows.values())
    assert all(row["adstock_param"] is not None for row in rows.values())
    assert all(row["saturation_param"] is not None for row in rows.values())
    assert all(
        row["coefficient_ci_low"] <= row["coefficient"] <= row["coefficient_ci_high"]
        for row in rows.values()
    )

    # 2. the recovered profit-per-dollar ordering and scale match the injected truth
    ppd = learn.model_profit_per_dollar(created["mmm"])
    varying = [c for c in (PMax, ACTIVITIES, clientco, TOURCENTER, WINE, WINERY, OUTDOOR, META)]
    assert _spearman([TRUTH[c] for c in varying], [ppd[c] for c in varying]) > 0.5
    assert ppd[PMax] == max(ppd[c] for c in varying)          # the injected best stays best
    for channel in (PMax, ACTIVITIES, clientco, TOURCENTER):     # the 4 with real evidence
        assert 1 / 3 <= ppd[channel] / TRUTH[channel] <= 3

    # 3. the anchor reached the model, for the evidence-bearing channels only
    anchored = {row["channel"] for row in summary["calibration"]}
    assert anchored == set(ATTR_N)
    assert CTB not in anchored and OUTDOOR not in anchored

    # 4. identifiability: no-spend-variance flagged, real-variance not
    assert CTB in summary["identifiability"]
    assert OUTDOOR not in summary["identifiability"]
    assert rows[CTB]["identifiable"] is False
    assert rows[PMax]["identifiable"] is True

    # 5. artifacts + pointer + the model_artifacts payload
    assert set(storage.store) == {
        f"mmm/artifacts/{summary['run_id']}/model.nc",
        f"mmm/artifacts/{summary['run_id']}/trace.nc",
        f"mmm/artifacts/{summary['run_id']}/metadata.json",
        "mmm/latest.json",
    }
    assert len(storage.store[f"mmm/artifacts/{summary['run_id']}/model.nc"]) > 10_000

    # 6. the bias probe produced a direction for every anchored channel
    assert all(rows[c]["bias_direction"] != learn.UNMEASURED for c in ATTR_N)
    assert rows[PMax]["bias_direction"] == learn.CONSISTENT
    assert rows[CTB]["bias_direction"] == learn.UNMEASURED

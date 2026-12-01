#!/usr/bin/env python3
"""tests/test_optimizer.py — proof that the §6 budget optimiser is constrained.

The audit found that ``optimize_budget(budget=total_weekly_budget)`` was not a
contribution_margin optimiser at all:

* it optimised over ``channel_columns=[*CAMPAIGN_IDS, "meta"]`` and funded
  ``meta``, a channel v1 is read-only and cannot write;
* it passed **no** ``budget_bounds``, so PyMC-Marketing defaulted every channel
  to ``[0, total_budget]`` and SLSQP could put the whole budget on one campaign;
* the model had **no seasonality**, so the summer kayak peak was credited to
  whatever ad spend rose with it;
* ``l_max=8`` was copied from an example, not measured.

This file proves the fix, and it is written so the proof is about *behaviour*,
not about the source text:

(a) ``budgets_to_optimize`` contains the writable campaigns only — ``meta`` is
    False in the mask the optimiser actually receives, and asking for a
    read-only channel raises instead of quietly optimising it;
(b) every optimised budget lies inside ``budget_bounds``, and those bounds are
    the §9 per-campaign **daily** ceiling (evidence-based: 1.5 × measured max),
    with a real fitted MMM and a real SLSQP solve;
(c) on synthetic data with a known yearly season, the model credits the
    seasonal control rather than the channel: the same data fitted *without*
    ``yearly_seasonality`` inflates the channel coefficient to explain the
    peak (the audit bug), while the seasonal model keeps it small.

The l_max value is asserted against the recorded measurement (``LMAX_DAYS``
docstring in ``src/module.py`` carries the query and the numbers).

Run:

    python3 -m pytest tests/test_optimizer.py -v

The fitted-model tests are skipped when PyMC-Marketing is not installed, and
can be skipped deliberately with ``DARPA_FAST_ONLY=1``. No network, no
credentials, no live data — all inputs here are synthetic.
"""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import module  # noqa: E402  (path bootstrap above, §6 layout)

FAST_ONLY = os.environ.get("DARPA_FAST_ONLY") == "1"


def _requires(tool: str):
    """Skip when a heavy dependency (or the fitted-model budget) is absent."""
    pytest.importorskip(tool)
    if FAST_ONLY:
        pytest.skip("DARPA_FAST_ONLY=1")


# --------------------------------------------------------------------------- #
# Synthetic data with a KNOWN yearly season — the (c) fixture.
# --------------------------------------------------------------------------- #
TRUE_YEARLY_AMPLITUDE = 70.0     # the season the model must attribute to time
TRUE_CHANNEL_SLOPE = 0.9         # what the channel actually contributes
N_DAYS = 550
FIT_KWARGS = dict(draws=250, tune=300, chains=2, cores=2,
                  progressbar=False, random_seed=3, target_accept=0.95)


def seasonal_frame(seed: int = 7):
    """Daily frame where ad spend RIDES the yearly season (the confound)."""
    np = pytest.importorskip("numpy")
    pd = pytest.importorskip("pandas")

    rng = np.random.default_rng(seed)
    dates = pd.date_range("2024-01-01", periods=N_DAYS, freq="D")
    t = np.arange(N_DAYS)
    season = TRUE_YEARLY_AMPLITUDE * np.sin(2 * np.pi * t / 365.25)

    # Spend follows the season — exactly the pattern that fools a naive MMM.
    spend = np.clip(20 + 0.12 * season + rng.normal(0, 1.2, N_DAYS), 1, None)

    return pd.DataFrame(
        {
            "date": dates,
            "c1": spend,
            "meta": np.full(N_DAYS, 4.0),          # read-only, no season of its own
            "contribution_margin": (180 + season + TRUE_CHANNEL_SLOPE * spend
                       + rng.normal(0, 3, N_DAYS)),
        }
    )


def _fit(frame, yearly_seasonality):
    mmm = module.build_mmm(
        channel_columns=["c1", "meta"],
        yearly_seasonality=yearly_seasonality,
    )
    mmm.fit(frame, **FIT_KWARGS)
    return mmm


# --------------------------------------------------------------------------- #
# (a) Scope: the writable campaigns only, never Meta.
# --------------------------------------------------------------------------- #
def test_scope_is_the_writable_campaigns_only():
    """The default scope is the 8 campaigns; ``meta`` is not in it."""
    assert "meta" in module.READ_ONLY_CHANNELS
    assert "meta" not in module.CAMPAIGN_IDS
    assert len(module.CAMPAIGN_IDS) == 8, "the 8 campaigns with spend rows"

    writable = module.resolve_writable_channels([*module.CAMPAIGN_IDS, "meta"])
    assert "meta" not in writable
    assert set(writable) == set(module.CAMPAIGN_IDS)


def test_meta_is_false_in_the_budgets_to_optimize_mask():
    """The mask handed to PyMC-Marketing marks ``meta`` as NOT optimisable."""
    pytest.importorskip("xarray")

    mask = module.writable_channel_mask([*module.CAMPAIGN_IDS, "meta"])

    assert mask.dims == ("channel",)
    assert bool(mask.sel(channel="meta").item()) is False
    assert all(bool(mask.sel(channel=c).item()) is True for c in module.CAMPAIGN_IDS)


def test_asking_to_optimise_meta_raises():
    """A read-only channel cannot be optimised even if a caller asks for it."""
    with pytest.raises(ValueError, match="read-only"):
        module.resolve_writable_channels(["c1", "meta"], writable_channels=["c1", "meta"])


def test_unknown_channel_is_not_silently_optimised():
    """A channel the engine does not know must be declared, not guessed at."""
    with pytest.raises(ValueError, match="neither known campaigns nor read-only"):
        module.resolve_writable_channels(["c1", "meta"])


# --------------------------------------------------------------------------- #
# (b) Bounds: the §9 daily ceiling, on every writable channel.
# --------------------------------------------------------------------------- #
def test_bounds_are_the_s9_campaign_ceiling():
    """``(0, §9 daily ceiling)`` writable, ``(0, 0)`` read-only."""
    ceiling = module.campaign_daily_ceiling()
    guardrails = pytest.importorskip("guardrails")

    # §9.1: the ceiling is derived from measured spend, not typed in.
    assert ceiling == pytest.approx(
        round(guardrails.OBSERVED_SPEND["campaign_daily_max_30d"]
              * guardrails.CAMPAIGN_MULTIPLE, 2)
    )
    assert ceiling == pytest.approx(68.93)
    assert ceiling > guardrails.OBSERVED_SPEND["campaign_daily_max_30d"]  # above observed

    bounds = module.budget_bounds([*module.CAMPAIGN_IDS, "meta"])
    assert set(bounds) == set([*module.CAMPAIGN_IDS, "meta"])  # library needs all
    for campaign in module.CAMPAIGN_IDS:
        assert bounds[campaign] == (0.0, ceiling)
    assert bounds["meta"] == (0.0, 0.0)


# --------------------------------------------------------------------------- #
# The call contract: what ``optimize_budget`` actually passes to the library.
# --------------------------------------------------------------------------- #
class _StubResult:
    def __init__(self, budgets):
        self.budgets = budgets


class _StubOptimizer:
    """Records the kwargs a real optimiser would receive."""

    def __init__(self, channels):
        self.channels = channels
        self.num_periods = 7
        self.calls = []

    def allocate_budget(self, **kwargs):
        import xarray as xr

        self.calls.append(kwargs)
        bounds = kwargs["budget_bounds"]
        writable = [c for c in self.channels if bounds[c][1] > 0]
        share = kwargs["total_budget"] / len(writable)
        values = [share if c in writable else 0.0 for c in self.channels]
        return _StubResult(
            xr.DataArray(values, dims=["channel"], coords={"channel": self.channels})
        )


class _StubModel:
    def __init__(self, channels):
        self.channel_columns = channels
        self.optimizer = _StubOptimizer(channels)
        self.optimizer_kwargs = None

    def budget_optimizer(self, **kwargs):
        self.optimizer_kwargs = kwargs
        return self.optimizer


def test_optimize_budget_passes_every_constraint():
    """The kwargs the library receives: mask, bounds, SLSQP, per-period budget."""
    pytest.importorskip("xarray")
    channels = ["c1", "c2", "meta"]
    model = _StubModel(channels)
    ceiling = module.campaign_daily_ceiling()
    weekly = 490.0

    budgets, result = module.optimize_budget(
        model, weekly, "2026-12-01", "2026-12-07", writable_channels=["c1", "c2"]
    )

    # (a) meta excluded at the optimiser boundary
    mask = model.optimizer_kwargs["budgets_to_optimize"]
    assert bool(mask.sel(channel="meta").item()) is False
    assert set(mask.coords["channel"].values) == set(channels)

    call = model.optimizer.calls[0]
    # (b) bounds: §9 daily ceiling on writable, zero on read-only
    assert call["budget_bounds"] == {
        "c1": (0.0, ceiling), "c2": (0.0, ceiling), "meta": (0.0, 0.0),
    }
    # explicit SLSQP configuration
    assert call["minimize_kwargs"] == {
        "method": "SLSQP", "options": {"ftol": 1e-4, "maxiter": 10_000},
    }
    # weekly window total converted to the per-period units the API expects
    assert call["total_budget"] == pytest.approx(weekly / 7)
    # plan is returned as window totals, meta is zero, budget fully allocated
    assert float(budgets.sum().item()) == pytest.approx(weekly)
    assert budgets.sel(channel="meta").item() == 0.0
    assert budgets.attrs["num_periods"] == 7
    assert budgets.attrs["campaign_daily_ceiling"] == pytest.approx(ceiling)
    assert result.budgets is not None


def test_infeasible_budget_fails_instead_of_producing_a_bad_plan():
    """A budget above the sum of the ceilings cannot satisfy bounds + sum."""
    pytest.importorskip("xarray")
    channels = ["c1", "c2", "meta"]
    model = _StubModel(channels)
    ceiling = module.campaign_daily_ceiling()  # 68.93/day × 2 writable × 7 days

    with pytest.raises(ValueError, match="infeasible"):
        module.optimize_budget(
            model,
            total_budget=(2 * ceiling * 7) + 100,
            start_date="2026-12-01",
            end_date="2026-12-07",
            writable_channels=["c1", "c2"],
        )
    assert model.optimizer.calls == [], "no solve should run on an infeasible budget"


# --------------------------------------------------------------------------- #
# Seasonality + l_max: the model is built with both.
# --------------------------------------------------------------------------- #
def test_lmax_is_the_measured_value():
    """``LMAX_DAYS`` is the measured carry-over, and the measurement is recorded.

    The constant is an int, so its provenance lives in the source comment beside
    it. That is the artefact a reviewer checks, so the test checks it: the
    constant must carry the query, the window and the percentile it came from —
    and must not be the old example value.
    """
    assert module.LMAX_DAYS == 14
    assert module.LMAX_DAYS != 8, "8 was copied from a PyMC-Marketing example"

    source = (SRC / "module.py").read_text()
    start = source.index("LMAX_DAYS =")
    provenance = source[:start][-2500:]  # comment block immediately above it
    for needle in ("300 users", "p90 5.09", "2026-11-17", "begin_checkout"):
        assert needle in provenance, f"l_max provenance lost: {needle!r} not recorded"


def _built_graph(mmm, frame):
    """Build (do not sample) the PyMC graph so its variables can be inspected."""
    mmm.build_model(frame[["date", "c1", "meta"]], frame["contribution_margin"])
    return mmm


def test_build_mmm_has_seasonality_and_measured_adstock():
    """The constructor actually carries the seasonal control and the l_max."""
    pytest.importorskip("pymc_marketing")
    frame = seasonal_frame().head(120)

    mmm = module.build_mmm(channel_columns=["c1", "meta"])
    assert mmm.adstock.l_max == module.LMAX_DAYS

    _built_graph(mmm, frame)
    named = mmm.model.named_vars
    assert "gamma_fourier" in named, "no Fourier coefficients in the graph"
    assert "yearly_seasonality_contribution" in named
    # 2 Fourier modes → sin_1, sin_2, cos_1, cos_2
    assert tuple(mmm.model.coords["fourier_mode"]) == ("sin_1", "sin_2", "cos_1", "cos_2")

    no_season = _built_graph(
        module.build_mmm(channel_columns=["c1", "meta"], yearly_seasonality=None), frame
    )
    assert "gamma_fourier" not in no_season.model.named_vars


# --------------------------------------------------------------------------- #
# End-to-end with a real fitted model: bounds hold, meta is unfunded.
# --------------------------------------------------------------------------- #
def test_real_optimizer_respects_bounds():
    """A real SLSQP solve never leaves the bounds and never funds meta."""
    _requires("pymc_marketing")
    np = pytest.importorskip("numpy")
    ceiling = module.campaign_daily_ceiling()
    weekly = 420.0  # 60/day — under the §9 daily ceiling for one campaign

    mmm = _fit(seasonal_frame(), yearly_seasonality=module.SEASONALITY_FOURIER_MODES)
    budgets, result = module.optimize_budget(
        mmm, weekly, "2025-06-01", "2025-06-07", writable_channels=["c1"]
    )

    values = budgets.values
    assert result.scipy_result.success, result.scipy_result.message
    assert budgets.sel(channel="meta").item() == 0.0
    # (b) every optimised budget inside its bound, expressed over the window
    assert -1e-6 <= budgets.sel(channel="c1").item() <= ceiling * 7 + 1e-6
    assert all(float(v) >= -1e-6 for v in values)
    assert float(budgets.sum().item()) == pytest.approx(weekly, rel=1e-6)


# --------------------------------------------------------------------------- #
# (c) Seasonality: the model credits the season, not the channel.
# --------------------------------------------------------------------------- #
def _contribution_ranges(mmm):
    """Peak-to-trough contribution of the seasonal control vs the channels."""
    post = mmm.idata.posterior
    seasonal = post["yearly_seasonality_contribution"].mean(dim=("chain", "draw"))
    channel = post["channel_contribution"].sum("channel").mean(dim=("chain", "draw"))
    return (
        float(seasonal.quantile(0.99) - seasonal.quantile(0.01)),
        float(channel.quantile(0.99) - channel.quantile(0.01)),
    )


def _channel_beta(mmm):
    post = mmm.idata.posterior
    return float(post["saturation_beta"].mean(dim=("chain", "draw")).sel(channel="c1"))


def test_seasonality_stops_the_model_crediting_the_peak_to_ads():
    """The same data, with vs without the seasonal control.

    The generator makes ad spend rise with the yearly season, which is the
    confound. Without ``yearly_seasonality`` the only way the model can explain
    the 70-unit summer peak is a much larger channel coefficient — the audit's
    "credits the summer peak to ads". With it, the season is attributed to time
    and the channel coefficient stays near the slope that really generated the
    data.
    """
    _requires("pymc_marketing")
    frame = seasonal_frame()

    seasonal = _fit(frame, yearly_seasonality=module.SEASONALITY_FOURIER_MODES)
    naive = _fit(frame, yearly_seasonality=None)

    beta_seasonal = _channel_beta(seasonal)
    beta_naive = _channel_beta(naive)

    print(f"\nbeta with seasonality = {beta_seasonal:.3f}")
    print(f"beta without          = {beta_naive:.3f}")
    print(f"inflation ratio       = {beta_naive / beta_seasonal:.1f}x")

    # The naive model inflates the channel to absorb the season. 3x is a floor,
    # not the observed effect (it was ~16x on this generator).
    assert beta_naive > 3 * beta_seasonal, (
        "the no-seasonality model did not inflate the channel — the fixture no "
        "longer reproduces the audit bug"
    )

    seasonal_range, channel_range = _contribution_ranges(seasonal)
    print(f"seasonal range = {seasonal_range:.3f}, channel range = {channel_range:.3f}")
    # The seasonal control explains more of the movement in the target than the
    # channel does — i.e. the peak is credited to the season, not to ads.
    assert seasonal_range > 2 * channel_range, (
        f"seasonal contribution ({seasonal_range:.3f}) does not dominate the "
        f"channel contribution ({channel_range:.3f})"
    )
    assert not math.isnan(beta_seasonal)

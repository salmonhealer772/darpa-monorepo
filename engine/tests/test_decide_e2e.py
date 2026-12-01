"""Offline end-to-end test of the decide step against a synthetic MMM.

``tests/test_decide.py`` proves the pieces with fakes. This file proves the
*step*: a mock fitted model whose ``budget_optimizer`` speaks pymc-marketing
1.5.0's real contract (``allocate_budget`` takes **per-period** money and
returns per-period budgets), driven through the real
``module.optimize_budget`` — channel mask, per-channel bounds, the
window↔period conversion — then through the real
``guardrails.clamp_budget`` and ``decide.clamp_plan``.

The synthetic truth is a saturating profit curve per campaign::

    m_c(b) = A_c * (1 - exp(-b / K_c))        [contribution margin, $/day]
    A_c = K_c * e  =>  m_c'(K_c) = 1           [so b*_c = K_c]

so the true profit-optimal weekly total is ``7 * sum(b*_c)`` — interior to the
scan range, and different for every channel, which is what makes the scan and
the per-channel clamps observable.

No network, no BigQuery, no Google Ads, no PyMC: the whole point is that this
runs in CI and anywhere an engineer has the engine's requirements installed.
"""

from __future__ import annotations

import datetime as dt
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

ENGINE = Path(__file__).resolve().parents[1]
SRC = ENGINE / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

np = pytest.importorskip("numpy", reason="the allocator works in numpy")
scipy_optimize = pytest.importorskip("scipy.optimize", reason="SLSQP is the allocator")
xr = pytest.importorskip("xarray", reason="optimize_budget returns a channel DataArray")
pytest.importorskip("pandas", reason="the engine requires pandas")

import decide  # noqa: E402
import guardrails  # noqa: E402
import module  # noqa: E402

CAMPAIGNS = list(module.CAMPAIGN_IDS)
CHANNELS = [*CAMPAIGNS, "meta"]
AS_OF = dt.date(2026, 12, 1)

#: The profit-maximising daily budget per campaign, in the synthetic world.
B_STAR = dict(zip(CAMPAIGNS, [3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]))
K = dict(B_STAR)
A = {channel: K[channel] * np.e for channel in CAMPAIGNS}

#: The analytic answer: per-day profit peak × 7 days.
TRUE_WEEKLY_OPTIMUM = sum(B_STAR.values()) * 7.0


def daily_margin(budgets) -> float:
    """Total daily contribution margin of a ``{channel: $/day}`` allocation."""
    return sum(A[c] * (1.0 - np.exp(-budgets[c] / K[c])) for c in CAMPAIGNS)


# --------------------------------------------------------------------------- #
# The mock model — pymc-marketing's allocator contract, synthetic response
# --------------------------------------------------------------------------- #
class _Allocation:
    """``BudgetOptimizationResult``: ``budgets`` (per period) + ``scipy_result``."""

    def __init__(self, budgets, scipy_result):
        self.budgets = budgets
        self.scipy_result = scipy_result


class _Optimizer:
    """``model.budget_optimizer(...)``: solves the split for a per-period total."""

    def __init__(self, model, num_periods: int = 7):
        self.model = model
        self.num_periods = int(num_periods)

    def allocate_budget(self, total_budget, budget_bounds=None, minimize_kwargs=None):
        names = [str(c) for c in self.model.channel_columns]
        bounds = dict(budget_bounds or {})
        low = np.array([float(bounds[c][0]) for c in names])
        high = np.array([float(bounds[c][1]) for c in names])
        writable = [i for i, c in enumerate(names) if high[i] > 0]

        def negative_utility(per_period):
            allocation = {
                c: float(per_period[i]) for i, c in enumerate(names) if c in A
            }
            # Seven days at these per-period budgets — the window total.
            return -7.0 * daily_margin(allocation)

        start = np.zeros(len(names))
        for i in writable:
            start[i] = float(total_budget) / len(writable)
        constraint = {
            "type": "eq",
            "fun": lambda b: float(np.sum(b) - float(total_budget)),
        }
        result = scipy_optimize.minimize(
            negative_utility,
            start,
            method="SLSQP",
            bounds=list(zip(low, high)),
            constraints=[constraint],
            options={"ftol": 1e-10, "maxiter": 2000},
        )
        assert result.success, result.message
        budgets = xr.DataArray(result.x, dims=["channel"], coords={"channel": names})
        return _Allocation(budgets, result)


class _Incrementality:
    """``mmm.incrementality.contribution_over_spend`` — a fixed posterior."""

    def __init__(self, per_channel: dict):
        self._per_channel = dict(per_channel)

    def contribution_over_spend(self, frequency=None):  # noqa: ARG002
        return xr.DataArray(
            [[self._per_channel[c] for c in CHANNELS]],
            dims=["draw", "channel"],
            coords={"channel": CHANNELS},
        )


class MockMMM:
    """Only what ``module.optimize_budget`` and ``decide`` actually read."""

    channel_columns = CHANNELS

    def __init__(self, profit_per_dollar: float = 2.0):
        self.incrementality = _Incrementality(
            {**{c: profit_per_dollar for c in CAMPAIGNS}, "meta": 0.4}
        )

    def budget_optimizer(self, start_date=None, end_date=None, budgets_to_optimize=None):
        # start_date..end_date is the seven-day window decide asks for.
        num_periods = 1 + (end_date - start_date).days
        return _Optimizer(self, num_periods=num_periods)


class MockModelSource:
    """``ModelSource`` over :class:`MockMMM`, as ``GcsModelSource`` shapes it."""

    def __init__(self, model=None, coefficients=None):
        self.model = model or MockMMM()
        self.coefficients = dict(
            coefficients or {c: 10.0 for c in CAMPAIGNS}  # scaled-space, meaningless
        )
        self.run_id = "mmm-20261129T000000Z"

    def load(self):
        return decide.LoadedModel(
            run_id=self.run_id,
            model=self.model,
            coefficients=self.coefficients,
            identifiable={},
            profit_per_dollar=decide.model_profit_per_dollar(self.model),
        )


class MockRepo:
    """In-memory ``DecideRepository`` in place of BigQuery."""

    def __init__(self, budgets, flags=None, fresh=None, observations=None):
        self._budgets = dict(budgets)
        self._flags = dict(flags or {})
        self._fresh = dict(fresh or {})
        self._observations = dict(observations or {})
        self.decisions = []
        self.flags_written = []

    def current_budgets(self):
        return dict(self._budgets)

    def control_flags(self):
        return dict(self._flags)

    def fresh_attribution(self, window_days):
        return dict(self._fresh)

    def write_decisions(self, rows):
        self.decisions.extend(rows)
        return len(rows)

    def set_control_flag(self, flag_name, flag_value, updated_by="", note=""):
        self.flags_written.append(
            dict(flag_name=flag_name, flag_value=flag_value, updated_by=updated_by, note=note)
        )

    def budget_observations(self, campaign_id, since):
        return list(self._observations.get(campaign_id, ()))


def run(budgets, *, flags=None, fresh=None, observations=None, source=None):
    """Run the real decide step end to end over the mocks."""
    repo = MockRepo(budgets, flags=flags, fresh=fresh, observations=observations)
    result = decide.decide(
        model_source=source or MockModelSource(),
        repo=repo,
        as_of=AS_OF,
    )
    return result, repo


# --------------------------------------------------------------------------- #
# 1. The profit-max scan
# --------------------------------------------------------------------------- #
def test_scan_is_interior_and_matches_the_synthetic_profit_curve():
    result, _ = run({c: 4.0 for c in CAMPAIGNS})

    totals = [plan.total_budget for plan in result.scanned]
    assert len(totals) == decide.PROFIT_SCAN_CANDIDATES == 21
    assert totals[0] == pytest.approx(0.8 * result.total_weekly_budget, abs=0.02)
    assert totals[-1] == pytest.approx(module.campaign_daily_ceiling() * 7.0, abs=0.02)

    best = result.best_plan
    step = (totals[-1] - totals[0]) / (len(totals) - 1)
    # Interior: the curve says "spend more" below this total and "spend less"
    # above it, so the winner is neither the do-not-starve floor nor the ceiling.
    assert totals[0] < best.total_budget < totals[-1]
    assert best.total_budget == pytest.approx(TRUE_WEEKLY_OPTIMUM, abs=step + 0.01)
    # Profit, not margin: the margin-richest plan is the most expensive one.
    assert best.profit == pytest.approx(max(plan.profit for plan in result.scanned))
    assert max(result.scanned, key=lambda p: p.predicted_margin).total_budget == totals[-1]
    assert best.profit > 0


def test_scan_scores_profit_as_margin_minus_spend():
    result, _ = run({c: 4.0 for c in CAMPAIGNS})

    for plan in result.scanned:
        assert plan.profit == pytest.approx(plan.predicted_margin - plan.total_budget, abs=1e-6)


def test_meta_is_read_only_and_never_funded():
    result, _ = run({c: 4.0 for c in CAMPAIGNS})

    assert result.best_plan.budgets["meta"] == 0.0
    assert not any(row.campaign_id == "meta" for row in result.decisions)


def test_total_weekly_budget_is_the_summed_current_daily_budgets_times_seven():
    result, _ = run({c: 4.0 for c in CAMPAIGNS})

    assert result.total_weekly_budget == pytest.approx(8 * 4.0 * 7.0)
    assert result.total_overridden is False


# --------------------------------------------------------------------------- #
# 2. The guardrails, applied to a real allocation
# --------------------------------------------------------------------------- #
def test_every_approved_budget_is_inside_the_guardrails():
    result, repo = run({c: 4.0 for c in CAMPAIGNS})
    policy = guardrails.DEFAULT_POLICY

    assert result.decisions, "the synthetic plan must produce moves"
    assert len(repo.decisions) == len(result.decisions)
    for row in result.decisions:
        current = 4.0
        assert row.approved_value <= current * (1.0 + policy.max_shift_pct) + 1e-9
        assert row.approved_value >= current * (1.0 - policy.max_shift_pct) - 1e-9
        assert row.approved_value <= policy.max_daily_budget_campaign + 1e-9
        assert row.approved_value >= guardrails.MIN_DAILY_BUDGET_USD
        assert row.current_value == pytest.approx(current)

    approved = {c: 4.0 for c in CAMPAIGNS}
    approved.update({row.campaign_id: row.approved_value for row in result.decisions})
    assert sum(approved.values()) <= policy.max_daily_budget_company + 1e-9


def test_decisions_are_approved_rows_with_the_contract_columns():
    result, _ = run({c: 4.0 for c in CAMPAIGNS})

    ids = [row.decision_id for row in result.decisions]
    assert len(ids) == len(set(ids))
    for row in result.decisions:
        assert row.status == decide.STATUS_APPROVED == "approved"
        assert row.action == "set_budget"
        assert row.decision_id == f"act-20261201-{row.campaign_id}"
        assert row.campaign_name
        assert row.reason.startswith("profit-max window plan")
        assert isinstance(row.guardrail_applied, str) and row.guardrail_applied


def test_the_ten_percent_cap_is_what_binds_when_the_curve_wants_more():
    # Campaign 51897508 has the most headroom (b* = 10/day): the optimiser wants
    # ~9.9/day from a current 4.0/day, and the per-move cap is what stops it.
    result, _ = run({c: 4.0 for c in CAMPAIGNS})
    row = next(r for r in result.decisions if r.campaign_id == "51897508")

    assert row.proposed_value > 4.0 * 1.5
    assert row.approved_value == pytest.approx(4.4)
    assert "max_shift_pct" in row.guardrail_applied


def test_cumulative_seven_day_drift_binds_before_the_ten_percent_cap():
    # Every campaign sat at $4.00 three days ago and sits at $5.00 today. The
    # pairwise ±30% rule caps a move at min(observed) × 1.30 = $5.20 — tighter
    # than the +10% single-move cap ($5.50).
    observations = {
        c: [guardrails.BudgetObservation(AS_OF - dt.timedelta(days=3), 4.0)] for c in CAMPAIGNS
    }
    result, _ = run({c: 5.0 for c in CAMPAIGNS}, observations=observations)

    row = next(r for r in result.decisions if r.campaign_id == "51897508")
    assert row.proposed_value > 5.5
    assert row.approved_value == pytest.approx(5.2)
    assert "max_cumulative_shift_pct_7d" in row.guardrail_applied
    assert "max_shift_pct" in row.guardrail_applied


def test_company_daily_ceiling_holds_the_sum_at_143_82():
    # Eight campaigns at $17.00/day with a plan asking $18.70 each: the sum
    # (149.60) is over the $143.82/day company ceiling, so the excess comes off
    # the largest increases first and nothing is pushed below its current value.
    policy = guardrails.DEFAULT_POLICY
    assert policy.max_daily_budget_company == pytest.approx(143.82)

    plan = {c: 18.70 * 7 for c in CAMPAIGNS}
    current = {c: 17.0 for c in CAMPAIGNS}
    rows, warnings, over = decide.clamp_plan(
        plan,
        current,
        policy=policy,
        window_days=7,
        as_of=AS_OF,
        plan_total=sum(plan.values()),
        channels=CAMPAIGNS,
    )

    approved = dict(current)
    approved.update({row.campaign_id: row.approved_value for row in rows})
    assert sum(approved.values()) <= policy.max_daily_budget_company + 0.01
    assert sum(approved.values()) == pytest.approx(policy.max_daily_budget_company, abs=0.01)
    assert over == 0.0
    assert warnings == ()
    assert any("company ceiling" in row.guardrail_applied for row in rows)
    assert all(row.approved_value >= 17.0 for row in rows), "a guardrail forced a cut"


def test_company_ceiling_below_todays_spend_reports_the_overage_instead_of_cutting():
    policy = replace(guardrails.DEFAULT_POLICY, max_daily_budget_company=20.0)
    rows, warnings, over = decide.clamp_plan(
        {c: 11.0 * 7 for c in CAMPAIGNS},
        {c: 10.0 for c in CAMPAIGNS},
        policy=policy,
        window_days=7,
        as_of=AS_OF,
        plan_total=sum(11.0 * 7 for _ in CAMPAIGNS),
        channels=CAMPAIGNS,
    )

    assert over == pytest.approx(60.0)
    assert any("still exceeded" in w for w in warnings)
    assert all(row.approved_value >= 10.0 for row in rows)


# --------------------------------------------------------------------------- #
# 3. The fresh-attribution freeze, end to end
# --------------------------------------------------------------------------- #
def test_a_channel_that_drifted_is_frozen_and_held_flat_in_the_same_run():
    # The model's own profit-per-dollar is $2.00; the fresh attributed number is
    # $6.00/dollar — 2x the model, i.e. drift 2.0 > 1.0.
    repo = MockRepo(
        {c: 4.0 for c in CAMPAIGNS},
        fresh={
            "51897508": decide.FreshAttribution("51897508", attributed_margin=60.0, spend=10.0),
        },
    )
    result = decide.decide(
        model_source=MockModelSource(), repo=repo, as_of=AS_OF
    )

    assert [flag.campaign_id for flag in result.freezes] == ["51897508"]
    assert result.freezes[0].flag_name == "freeze_campaign_51897508"
    assert result.freezes[0].flag_value == "true"
    assert result.freezes[0].drift == pytest.approx(2.0)
    assert result.freezes[0].model_coefficient == pytest.approx(2.0)

    assert repo.flags_written[0]["flag_name"] == "freeze_campaign_51897508"
    assert repo.flags_written[0]["flag_value"] == "true"
    assert "51897508" in result.frozen_channels
    assert not any(row.campaign_id == "51897508" for row in result.decisions)
    assert len(result.decisions) == len(CAMPAIGNS) - 1


def test_a_channel_that_did_not_drift_is_not_frozen():
    # $2.40/dollar against the model's $2.00 is 20% drift — well inside the
    # threshold, even though it is a multiple of the scaled-space coefficient.
    repo = MockRepo(
        {c: 4.0 for c in CAMPAIGNS},
        fresh={
            "51897508": decide.FreshAttribution("51897508", attributed_margin=24.0, spend=10.0),
        },
    )
    result = decide.decide(model_source=MockModelSource(), repo=repo, as_of=AS_OF)

    assert result.freezes == ()
    assert repo.flags_written == []
    assert any(row.campaign_id == "51897508" for row in result.decisions)


def test_an_operator_freeze_flag_holds_a_channel_without_moving_it():
    result, _ = run(
        {c: 4.0 for c in CAMPAIGNS},
        flags={"freeze_campaign_12143548": "true"},
    )

    assert "12143548" in result.frozen_channels
    assert not any(row.campaign_id == "12143548" for row in result.decisions)


# --------------------------------------------------------------------------- #
# 4. The cross-job handoff: decide reads exactly what learn writes
#
# Field names matching is not enough — the layout (pointer blob, object path,
# run-id token) and the summary columns have to match too, because a drift
# between the two jobs is a weekly "no model this week" or a KeyError on the
# summary query, and nobody would see it until the money step failed.
# --------------------------------------------------------------------------- #
learn = pytest.importorskip("learn", reason="the producer side of the handoff")

import json  # noqa: E402

RUN_ID = "mmm-20261129T000000Z"
TRAINED_AT = "2026-11-29T00:00:00Z"


class _NotFound(Exception):
    code = 404


class _Blob:
    def __init__(self, objects, name):
        self._objects = objects
        self.name = name

    def _body(self):
        if self.name not in self._objects:
            raise _NotFound(self.name)
        return self._objects[self.name]

    def download_as_text(self):
        return self._body().decode("utf-8")

    def download_as_bytes(self):
        return self._body()


class _Bucket:
    def __init__(self, objects):
        self._objects = objects

    def blob(self, name):
        return _Blob(self._objects, name)


class _Storage:
    """The slice of ``google.cloud.storage.Client`` the artifact store uses."""

    def __init__(self, objects):
        self.objects = dict(objects)

    def bucket(self, name):
        assert name == learn.ARTIFACT_BUCKET == decide.GcsArtifactStore.BUCKET
        return _Bucket(self.objects)


class _StaticArtifacts:
    """``darpa.model_artifacts`` rows, as ``learn`` writes them."""

    def __init__(self, rows):
        self.rows = list(rows)
        self.asked = []

    def channel_summary(self, run_id):
        self.asked.append(run_id)
        return self.rows


def _learn_writes(coefficient: float = 0.42):
    """The objects and rows one successful ``learn`` run leaves behind."""
    paths = learn.artifact_paths(RUN_ID)
    pointer = learn.latest_pointer_payload(
        run_id=RUN_ID, trained_at=TRAINED_AT, paths=paths
    )
    storage = _Storage(
        {
            learn.LATEST_POINTER: json.dumps(pointer, indent=2, sort_keys=True).encode("utf-8"),
            f"{learn.ARTIFACT_PREFIX}/{RUN_ID}/model.nc": b"CDF\x01netcdf-not-really",
            f"{learn.ARTIFACT_PREFIX}/{RUN_ID}/metadata.json": json.dumps(
                {"run_id": RUN_ID, "trained_at": TRAINED_AT}
            ).encode("utf-8"),
        }
    )
    stats = {
        c: {
            "coefficient": coefficient,
            "coefficient_ci_low": coefficient / 2,
            "coefficient_ci_high": coefficient * 1.5,
            "saturation_param": 1.0,
            "adstock_param": 0.25,
        }
        for c in CHANNELS
    }
    rows = learn.artifact_rows(
        run_id=RUN_ID,
        trained_at=TRAINED_AT,
        channels=CHANNELS,
        stats=stats,
        counts={c: 5 for c in CAMPAIGNS},
        directions={c: learn.CONSISTENT for c in CAMPAIGNS},
        unidentifiable=[],
    )
    return storage, rows


def test_the_pointer_and_artifact_layout_are_the_same_on_both_sides():
    assert learn.LATEST_POINTER == decide.GcsArtifactStore.POINTER
    paths = learn.artifact_paths(RUN_ID)
    assert paths["model"] == (
        f"gs://{decide.GcsArtifactStore.BUCKET}/{decide.GcsArtifactStore.ARTIFACTS_PREFIX}"
        f"/{RUN_ID}/{decide.GcsArtifactStore.MODEL_FILENAMES[0]}"
    )
    assert decide._RUN_ID_RE.match(learn.make_run_id()), "learn's run id must be a usable token"


def test_the_model_artifacts_columns_decide_reads_are_the_ones_learn_writes():
    _, rows = _learn_writes()
    needed = {"channel", "coefficient", "identifiable", "attribution_n", "trained_at"}

    assert needed <= set(rows[0])
    assert set(rows[0]) == set(learn.MODEL_ARTIFACTS_COLUMNS)


def test_decide_loads_the_model_learn_published_and_plans_against_it():
    storage, rows = _learn_writes()
    store = decide.GcsArtifactStore(
        client=storage,
        model_loader=lambda path: MockMMM(profit_per_dollar=2.0),
    )
    artifacts = _StaticArtifacts(rows)

    loaded = decide.GcsModelSource(store, artifacts).load()

    assert loaded.run_id == RUN_ID
    assert artifacts.asked == [RUN_ID]
    assert loaded.coefficients["12143548"] == pytest.approx(0.42)
    assert loaded.identifiable["12143548"] is True
    # The comparison basis is the model's profit per dollar, not saturation_beta.
    assert loaded.profit_per_dollar["12143548"] == pytest.approx(2.0)

    repo = MockRepo({c: 4.0 for c in CAMPAIGNS})
    result = decide.decide(model_source=decide.GcsModelSource(store, artifacts), repo=repo, as_of=AS_OF)

    assert result.run_id == RUN_ID
    assert result.decisions and all(row.status == "approved" for row in result.decisions)
    assert not any("saturation_beta" in w for w in result.warnings)


def test_campaign_daily_ceiling_binds_at_68_93():
    # One campaign is already at $65.00/day and the plan asks for +10% ($71.50);
    # the hard per-campaign ceiling is $68.93, tighter than the move cap.
    policy = guardrails.DEFAULT_POLICY
    assert policy.max_daily_budget_campaign == pytest.approx(68.93)

    current = {c: 10.0 for c in CAMPAIGNS}
    current["12143548"] = 65.0
    plan = {c: 10.0 * 7 for c in CAMPAIGNS}
    plan["12143548"] = 71.50 * 7

    rows, warnings, over = decide.clamp_plan(
        plan,
        current,
        policy=policy,
        window_days=7,
        as_of=AS_OF,
        plan_total=sum(plan.values()),
        channels=CAMPAIGNS,
    )

    row = next(r for r in rows if r.campaign_id == "12143548")
    assert row.proposed_value == pytest.approx(71.50)
    assert row.approved_value == pytest.approx(68.93)
    assert "campaign ceiling" in row.guardrail_applied
    assert over == 0.0
    assert warnings == ()

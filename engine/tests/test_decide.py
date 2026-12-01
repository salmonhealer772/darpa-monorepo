"""tests for ``src/decide.py`` — step 2 of the act job, entirely offline.

What is proved here, against the spec (``act-SDD.md`` §6–§8):

(a) the model load path is exercised through a fake ``ModelSource`` — no GCS, no
    BigQuery, no pickle;
(b) the profit-max total scan takes 21 evenly-spaced candidates from
    ``0.8 × total_weekly_budget`` to ``campaign_daily_ceiling() × 7``, and keeps
    the plan that maximises ``predicted margin − total`` — not the biggest
    total, not the biggest margin;
(c) every proposal is clamped by ``guardrails.clamp_budget`` (floor, ±10% shift,
    campaign ceiling, freeze flags) and the plan is held under the company *sum*
    ceiling without a guardrail ever forcing a cut;
(d) one ``decisions`` row per change, ``status='approved'``, with a
    deterministic ``decision_id`` (a retried run cannot double-propose);
(e) the fresh-attribution check freezes (>2× the model, relative drift > 1.0)
    by writing ``control_flags`` rows — it never overrides the model;

plus the two facts a reviewer would otherwise have to take on trust:

* the pinned pymc-marketing (1.5.0) has **no** ``result.total_response``, so the
  scoring path used in production is ``−result.scipy_result.fun``; both paths
  are tested;
* ``meta`` is never funded and never appears in a decision row.

Run: ``python -m pytest engine/tests/test_decide.py -q``
No network, no credentials, no live BigQuery, no live Google Ads.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import pickle
import sys
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

ENGINE = Path(__file__).resolve().parents[1]
SRC = ENGINE / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import decide  # noqa: E402  (path bootstrap above)
import guardrails  # noqa: E402
import module  # noqa: E402

AS_OF = dt.date(2026, 12, 1)
CHANNELS = [*module.CAMPAIGN_IDS, "meta"]
CAMPAIGNS = list(module.CAMPAIGN_IDS)


# --------------------------------------------------------------------------- #
# Fakes — the smallest objects that look like the real collaborators
# --------------------------------------------------------------------------- #
class _Scalar:
    """A 0-d array: what ``DataArray.sel(channel=x)`` hands back."""

    __slots__ = ("_value",)

    def __init__(self, value):
        self._value = value

    def item(self):
        return self._value


class FakeBudgets:
    """Channel-labelled allocation with the ``.sel(channel=...).item()`` shape."""

    def __init__(self, values: dict):
        self._values = dict(values)

    def sel(self, channel):
        return _Scalar(self._values[channel])


class FakeResult:
    """``BudgetOptimizationResult`` as pymc-marketing 1.5.0 actually ships it.

    No ``total_response`` attribute exists on the pinned class, so this fake
    deliberately omits it — the scoring must go through ``scipy_result.fun``.
    """

    def __init__(self, margin: float):
        self.scipy_result = SimpleNamespace(fun=-float(margin))


class FakeResultWithTotalResponse:
    """A hypothetical result that *does* expose ``total_response``."""

    def __init__(self, margin: float):
        self.total_response = float(margin)
        self.scipy_result = SimpleNamespace(fun=-float(margin))


class FakeModel:
    """Only ``channel_columns`` is read by ``decide``."""

    channel_columns = CHANNELS


class FakeModelSource:
    """``ModelSource`` returning a fixed :class:`decide.LoadedModel`."""

    def __init__(self, coefficients=None, identifiable=None, run_id="2026-11-29T000000Z",
                 model=None, profit_per_dollar=None):
        self.run_id = run_id
        self.model = model or FakeModel()
        self.coefficients = (
            {c: 2.0 for c in CAMPAIGNS} if coefficients is None else dict(coefficients)
        )
        self.identifiable = {} if identifiable is None else dict(identifiable)
        self.profit_per_dollar = {} if profit_per_dollar is None else dict(profit_per_dollar)
        self.calls = 0

    def load(self):
        self.calls += 1
        return decide.LoadedModel(
            run_id=self.run_id,
            model=self.model,
            coefficients=self.coefficients,
            identifiable=self.identifiable,
            profit_per_dollar=self.profit_per_dollar,
        )


class FakeRepo:
    """In-memory ``DecideRepository`` that records every write."""

    def __init__(self, budgets=None, flags=None, fresh=None, observations=None):
        self._budgets = {c: 10.0 for c in CAMPAIGNS} if budgets is None else dict(budgets)
        self._flags = dict(flags or {})
        self._fresh = dict(fresh or {})
        self._observations = dict(observations or {})
        self.written_decisions = []
        self.flags_written = []
        self.observation_calls = []
        self.fresh_window = None
        self.write_calls = 0

    def current_budgets(self):
        return dict(self._budgets)

    def control_flags(self):
        return dict(self._flags)

    def fresh_attribution(self, window_days):
        self.fresh_window = int(window_days)
        return dict(self._fresh)

    def write_decisions(self, rows):
        self.write_calls += 1
        self.written_decisions.extend(rows)
        return len(rows)

    def set_control_flag(self, flag_name, flag_value, updated_by, note=""):
        self.flags_written.append(
            {
                "flag_name": flag_name,
                "flag_value": flag_value,
                "updated_by": updated_by,
                "note": note,
            }
        )

    def budget_observations(self, campaign_id, since):
        self.observation_calls.append((campaign_id, since))
        return list(self._observations.get(campaign_id, ()))


def equal_split_optimize(margin_fn, channels=None):
    """A stand-in for ``module.optimize_budget`` with a known margin curve.

    Splits the window total evenly across the writable channels, allocates
    ``meta`` $0, and scores the plan with ``margin_fn(total)``.
    """
    names = list(channels or CHANNELS)

    def optimize(model, total_budget, start_date, end_date, writable_channels=None):
        writable = list(writable_channels or CAMPAIGNS)
        share = float(total_budget) / len(writable)
        budgets = {c: (share if c in writable else 0.0) for c in names}
        return FakeBudgets(budgets), FakeResult(margin_fn(float(total_budget)))

    return optimize


# --------------------------------------------------------------------------- #
# (b) the candidate grid
# --------------------------------------------------------------------------- #
def test_candidate_totals_grid_is_21_evenly_spaced_from_floor_to_ceiling():
    totals, warnings = decide.candidate_totals(400.0)

    assert len(totals) == decide.PROFIT_SCAN_CANDIDATES == 21
    assert warnings == []
    assert totals[0] == pytest.approx(0.8 * 400.0)
    assert totals[-1] == pytest.approx(module.campaign_daily_ceiling() * 7.0)
    steps = [round(b - a, 6) for a, b in zip(totals, totals[1:])]
    # cents rounding makes the printed steps wobble by at most a cent
    assert max(steps) - min(steps) <= 0.02, f"grid is not evenly spaced: {steps}"
    assert all(b > a for a, b in zip(totals, totals[1:]))


def test_candidate_totals_degenerate_range_collapses_to_ceiling_with_a_warning():
    # 0.8 x 1000 = 800 > 482.51 weekly ceiling: the account is spending above
    # ceiling x 7. The scan must not invent room — it scans at the ceiling and
    # says so.
    totals, warnings = decide.candidate_totals(1000.0)

    assert totals == [pytest.approx(module.campaign_daily_ceiling() * 7.0)]
    assert any("above the weekly ceiling" in w for w in warnings)


def test_candidate_totals_rejects_unusable_input():
    with pytest.raises(ValueError):
        decide.candidate_totals(0.0)
    with pytest.raises(ValueError):
        decide.candidate_totals(400.0, candidates=1)
    with pytest.raises(ValueError):
        decide.candidate_totals(400.0, weekly_ceiling=0.0)


# --------------------------------------------------------------------------- #
# Scoring: total_response when present, −scipy_result.fun when not
# --------------------------------------------------------------------------- #
def test_predicted_margin_uses_total_response_when_present():
    assert decide.predicted_margin(FakeResultWithTotalResponse(123.45)) == pytest.approx(123.45)


def test_predicted_margin_falls_back_to_scipy_fun():
    # pymc-marketing 1.5.0's BudgetOptimizationResult has no .total_response
    # (verified against the 1.5.0 source: budgets / scipy_result /
    # optimized_vars only). scipy minimises objective = -utility, so the
    # margin is -fun. This is the path production actually runs.
    result = FakeResult(margin=200.0)
    assert not hasattr(result, "total_response")
    assert decide.predicted_margin(result) == pytest.approx(200.0)


def test_predicted_margin_fails_loudly_with_neither_attribute():
    with pytest.raises(TypeError):
        decide.predicted_margin(object())


# --------------------------------------------------------------------------- #
# (b) the scan picks profit, not margin and not spend
# --------------------------------------------------------------------------- #
def test_scan_keeps_the_profit_maximising_total_not_the_largest():
    # margin(t) = 3t - 0.002t^2  =>  profit(t) = 2t - 0.002t^2, peaking at t=500.
    # Scan range is [320, 700], so the profit max (491 on the 19-dollar grid) is
    # strictly interior: neither the floor nor the ceiling.
    optimize = equal_split_optimize(lambda total: 3.0 * total - 0.002 * total**2)

    scan = decide.scan_profit_max(
        FakeModel(),
        total_weekly_budget=400.0,
        start_date=AS_OF + dt.timedelta(days=1),
        end_date=AS_OF + dt.timedelta(days=7),
        weekly_ceiling=700.0,
        optimize=optimize,
    )

    assert len(scan.attempts) == 21
    assert scan.best.total_budget == pytest.approx(491.0)
    assert scan.best.profit == pytest.approx(499.838, abs=1e-3)
    totals = [plan.total_budget for plan in scan.attempts]
    assert scan.best.total_budget != max(totals)
    assert scan.best.total_budget != min(totals)
    # Profit is maximised, margin is not: margin still rises with the total.
    assert max(p.predicted_margin for p in scan.attempts) == pytest.approx(scan.attempts[-1].predicted_margin)


def test_scan_skips_infeasible_candidates_and_records_them():
    def optimize(model, total_budget, start_date, end_date, writable_channels=None):
        if total_budget > 490:
            raise ValueError("above the sum of the per-channel ceilings")
        budgets = {c: total_budget / len(CAMPAIGNS) for c in CHANNELS}
        return FakeBudgets(budgets), FakeResult(3.0 * total_budget)

    scan = decide.scan_profit_max(
        FakeModel(),
        total_weekly_budget=400.0,
        start_date=AS_OF,
        end_date=AS_OF + dt.timedelta(days=6),
        weekly_ceiling=700.0,
        optimize=optimize,
    )

    assert scan.best.total_budget == pytest.approx(472.0)
    assert all(plan.total_budget <= 490 for plan in scan.attempts)
    assert sum("skipped" in w for w in scan.warnings) == len(scan.warnings) > 0


def test_scan_does_not_swallow_a_solver_failure():
    # module.optimize_budget documents that a non-converged SLSQP raises; a
    # half-converged plan is not a plan, so decide must not silently drop it.
    def optimize(model, total_budget, start_date, end_date, writable_channels=None):
        raise RuntimeError("MinimizeException: SLSQP did not converge")

    with pytest.raises(RuntimeError, match="did not converge"):
        decide.scan_profit_max(
            FakeModel(),
            total_weekly_budget=400.0,
            start_date=AS_OF,
            end_date=AS_OF + dt.timedelta(days=6),
            weekly_ceiling=700.0,
            optimize=optimize,
        )


def test_scan_solves_one_allocation_per_candidate():
    calls = []

    def optimize(model, total_budget, start_date, end_date, writable_channels=None):
        calls.append(total_budget)
        budgets = {c: total_budget / len(CAMPAIGNS) for c in CHANNELS}
        return FakeBudgets(budgets), FakeResult(2.0 * total_budget)

    decide.scan_profit_max(
        FakeModel(),
        total_weekly_budget=400.0,
        start_date=AS_OF,
        end_date=AS_OF + dt.timedelta(days=6),
        optimize=optimize,
    )

    assert len(calls) == 21
    assert min(calls) == pytest.approx(320.0)
    assert max(calls) == pytest.approx(module.campaign_daily_ceiling() * 7.0)


# --------------------------------------------------------------------------- #
# (c) the clamp
# --------------------------------------------------------------------------- #
def _clamp(plan_daily: dict, current: dict, **kwargs):
    window_days = kwargs.pop("window_days", 7)
    plan_window = {c: v * window_days for c, v in plan_daily.items()}
    defaults = dict(
        policy=guardrails.DEFAULT_POLICY,
        window_days=window_days,
        as_of=AS_OF,
        plan_total=sum(plan_window.values()),
        channels=list(plan_daily),
    )
    defaults.update(kwargs)
    return decide.clamp_plan(plan_window, current, **defaults)


def test_clamp_caps_a_single_move_at_ten_percent():
    rows, warnings, over = _clamp({"12143548": 13.0}, {"12143548": 10.0})

    assert len(rows) == 1
    row = rows[0]
    assert row.proposed_value == pytest.approx(13.0)
    assert row.approved_value == pytest.approx(11.0)
    assert "max_shift_pct" in row.guardrail_applied
    assert row.action == decide.ACTION_SET_BUDGET
    assert row.status == "approved"
    assert over == 0.0
    assert warnings == ()


def test_clamp_applies_the_dollar_floor_and_the_campaign_ceiling():
    rows, _, _ = _clamp(
        {"12143548": 0.40, "806052465": 80.0},
        {"12143548": 0.0, "806052465": 68.0},
    )
    by_id = {row.campaign_id: row for row in rows}

    # current 0 => the shift cap is skipped, so only the $1 floor binds
    assert by_id["12143548"].approved_value == pytest.approx(1.00)
    assert "floor" in by_id["12143548"].guardrail_applied
    # 68 x 1.1 = 74.80, but the hard campaign ceiling is 68.93
    assert by_id["806052465"].approved_value == pytest.approx(
        guardrails.DEFAULT_POLICY.max_daily_budget_campaign
    )
    assert "campaign ceiling" in by_id["806052465"].guardrail_applied


def test_clamp_holds_the_company_sum_ceiling_without_forcing_a_cut():
    # Tightened policy: company ceiling 84/day, current sum 80, plan wants 88.
    policy = replace(guardrails.DEFAULT_POLICY, max_daily_budget_company=84.0)
    plan = {c: 11.0 for c in CAMPAIGNS}
    current = {c: 10.0 for c in CAMPAIGNS}

    rows, warnings, over = _clamp(plan, current, policy=policy)

    assert over == 0.0
    # channels reduced back to their current budget are not "changes", so they
    # are absent from rows; the full plan sums to the ceiling.
    unchanged = {c: 10.0 for c in CAMPAIGNS}
    for row in rows:
        unchanged[row.campaign_id] = row.approved_value
    assert sum(unchanged.values()) == pytest.approx(84.0, abs=0.05)
    assert all(row.approved_value >= 10.0 for row in rows), "a guardrail cut below current"


def test_company_ceiling_will_not_cut_below_current_it_reports_the_excess():
    # A ceiling below today's spend (seasonal peak / fresh tightening): the
    # freeze-only policy holds every budget and reports the overage instead of
    # authoring an unsupervised cut.
    policy = replace(guardrails.DEFAULT_POLICY, max_daily_budget_company=20.0)
    rows, warnings, over = _clamp(
        {c: 11.0 for c in CAMPAIGNS}, {c: 10.0 for c in CAMPAIGNS}, policy=policy
    )

    assert over == pytest.approx(60.0)
    assert any("still exceeded" in w for w in warnings)
    assert all(row.approved_value >= 10.0 for row in rows)


def test_clamp_freezes_a_flagged_channel_at_its_current_budget():
    rows, _, _ = _clamp(
        {"12143548": 20.0, "806052465": 5.0},
        {"12143548": 10.0, "806052465": 10.0},
        frozen_channels={"12143548"},
    )
    by_id = {row.campaign_id: row for row in rows}

    assert "12143548" not in by_id, "a frozen channel held flat must not produce a change row"
    assert by_id["806052465"].approved_value == pytest.approx(9.0)


def test_clamp_emits_one_row_per_change_and_ids_are_deterministic():
    plan = {c: 10.0 for c in CAMPAIGNS}
    plan["12143548"] = 12.0  # change
    current = {c: 10.0 for c in CAMPAIGNS}

    rows, _, _ = _clamp(plan, current)
    again, _, _ = _clamp(plan, current)

    assert [r.campaign_id for r in rows] == ["12143548"]
    assert [r.decision_id for r in rows] == [f"act-20261201-12143548"]
    assert [r.decision_id for r in again] == [r.decision_id for r in rows]
    assert rows[0].current_value == 10.0
    assert rows[0].approved_value == pytest.approx(11.0)
    assert rows[0].campaign_name == "Activities and Tours"


def test_clamp_ignores_sub_cent_noise():
    rows, _, _ = _clamp({"12143548": 10.001}, {"12143548": 10.0})
    assert rows == ()


def test_clamp_rejects_a_plan_with_no_current_budget():
    with pytest.raises(ValueError, match="no current budget"):
        _clamp({"12143548": 10.0}, {})


# --------------------------------------------------------------------------- #
# (e) the fresh-attribution freeze
# --------------------------------------------------------------------------- #
def test_relative_drift_threshold_semantics():
    assert decide.relative_drift(20.0, 10.0) == pytest.approx(1.0)  # exactly 2x
    assert decide.relative_drift(25.0, 10.0) == pytest.approx(1.5)  # >2x
    assert decide.relative_drift(10.0, 10.0) == 0.0
    assert decide.relative_drift(5.0, 10.0) == pytest.approx(0.5)
    assert decide.relative_drift(2.0, -10.0) == pytest.approx(1.2)  # |model| denominator
    assert decide.relative_drift(3.0, 0.0) == float("inf")  # model says no effect
    assert decide.relative_drift(0.0, 0.0) == 0.0
    assert decide.relative_drift(None, 10.0) is None
    assert decide.relative_drift(10.0, None) is None
    assert decide.relative_drift(float("nan"), 10.0) is None


def test_reconcile_freezes_only_channels_over_the_threshold_and_writable():
    fresh = {
        "12143548": decide.FreshAttribution("12143548", attributed_margin=250.0, spend=10.0),   # 25.0 vs 10 -> drift 1.5
        "806052465": decide.FreshAttribution("806052465", attributed_margin=200.0, spend=10.0),  # 20.0 vs 10 -> drift 1.0 (not >)
        "1001110748": decide.FreshAttribution("1001110748", attributed_margin=0.0, spend=0.0),   # no spend -> skip
        "meta": decide.FreshAttribution("meta", attributed_margin=999.0, spend=10.0),            # read-only, never frozen
    }
    coefficients = {"12143548": 10.0, "806052465": 10.0, "1001110748": 10.0, "meta": 1.0}

    flags, warnings = decide.reconcile_fresh_attribution(fresh, coefficients)

    assert [f.campaign_id for f in flags] == ["12143548"]
    assert flags[0].flag_name == "freeze_campaign_12143548"
    assert flags[0].flag_value == "true"
    assert flags[0].drift == pytest.approx(1.5)
    assert "frozen, not overridden" in flags[0].note
    assert any("no attributable spend" in w for w in warnings)


def test_reconcile_skips_a_channel_with_no_model_coefficient():
    fresh = {"12143548": decide.FreshAttribution("12143548", 100.0, 10.0)}
    flags, warnings = decide.reconcile_fresh_attribution(fresh, {})
    assert flags == ()
    assert any("no model coefficient" in w for w in warnings)


def test_freeze_flags_reader_understands_truthy_values():
    flags = {
        "freeze_campaign_12143548": "true",
        "freeze_campaign_806052465": " FALSE ",
        "freeze_campaign_1001110748": "1",
        "kill_switch": "true",
    }
    assert decide.freeze_flags(flags) == frozenset({"12143548", "1001110748"})


# --------------------------------------------------------------------------- #
# End to end: decide() on fakes
# --------------------------------------------------------------------------- #
def _run(repo=None, model_source=None, **kwargs):
    repo = repo or FakeRepo()
    model_source = model_source or FakeModelSource()
    result = decide.decide(
        model_source=model_source,
        repo=repo,
        as_of=AS_OF,
        optimize=kwargs.pop(
            "optimize", equal_split_optimize(lambda total: 4.0 * total - 0.004 * total**2)
        ),
        **kwargs,
    )
    return result, repo


def test_decide_writes_approved_decisions_for_every_change():
    result, repo = _run()

    assert repo.write_calls == 1
    assert len(repo.written_decisions) == len(result.decisions) > 0
    assert all(row.status == "approved" for row in result.decisions)
    assert all(row.action == "set_budget" for row in result.decisions)
    assert not any(row.campaign_id == "meta" for row in result.decisions)
    # every approved value is a legal daily budget
    for row in result.decisions:
        assert row.approved_value >= guardrails.MIN_DAILY_BUDGET_USD
        assert row.approved_value <= guardrails.DEFAULT_POLICY.max_daily_budget_campaign + 1e-9
    # decision ids are unique within the run and deterministic on the date
    ids = [row.decision_id for row in result.decisions]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("act-20261201-") for i in ids)
    assert result.run_id == "2026-11-29T000000Z"


def test_decide_scan_starts_from_summed_daily_budgets_times_seven():
    repo = FakeRepo(budgets={c: 10.0 for c in CAMPAIGNS})
    result, _ = _run(repo=repo)

    assert result.total_weekly_budget == pytest.approx(8 * 10.0 * 7.0)
    assert result.total_overridden is False
    assert result.best_plan.total_budget >= 0.8 * result.total_weekly_budget - 0.01
    assert result.best_plan.total_budget <= module.campaign_daily_ceiling() * 7.0 + 0.01


def test_decide_honours_the_total_weekly_budget_override_flag():
    repo = FakeRepo(flags={decide.TOTAL_WEEKLY_BUDGET_OVERRIDE: "700"})
    result, _ = _run(repo=repo)

    assert result.total_overridden is True
    assert result.total_weekly_budget == pytest.approx(700.0)


def test_decide_rejects_an_unusable_override():
    repo = FakeRepo(flags={decide.TOTAL_WEEKLY_BUDGET_OVERRIDE: "lots"})
    with pytest.raises(ValueError, match="is not a number"):
        _run(repo=repo)


def test_decide_holds_an_unidentifiable_channel_flat():
    repo = FakeRepo()
    source = FakeModelSource(identifiable={"806052465": False})
    seen = {}

    def optimize(model, total_budget, start_date, end_date, writable_channels=None):
        seen["writable"] = list(writable_channels)
        share = total_budget / len(writable_channels)
        budgets = {c: (share if c in writable_channels else 0.0) for c in CHANNELS}
        return FakeBudgets(budgets), FakeResult(3.0 * total_budget)

    result, _ = _run(repo=repo, model_source=source, optimize=optimize)

    assert result.held_channels == ("806052465",)
    assert "806052465" not in seen["writable"], "an unidentifiable channel must not be optimised"
    assert not any(row.campaign_id == "806052465" for row in result.decisions)
    assert any("not identifiable" in w for w in result.warnings)


def test_decide_writes_a_freeze_flag_for_a_drifted_channel():
    repo = FakeRepo(
        fresh={
            "12143548": decide.FreshAttribution("12143548", attributed_margin=250.0, spend=10.0)
        }
    )
    result, _ = _run(repo=repo)

    assert [f.campaign_id for f in result.freezes] == ["12143548"]
    assert repo.flags_written == [
        {
            "flag_name": "freeze_campaign_12143548",
            "flag_value": "true",
            "updated_by": "darpa-mmm-act",
            "note": result.freezes[0].note,
        }
    ]
    assert repo.fresh_window == decide.FRESH_ATTRIBUTION_WINDOW_DAYS


def test_decide_applies_an_existing_freeze_flag_instead_of_moving_the_channel():
    repo = FakeRepo(flags={"freeze_campaign_12143548": "true"})
    result, _ = _run(repo=repo)

    assert "12143548" in result.frozen_channels
    assert not any(row.campaign_id == "12143548" for row in result.decisions)


def test_decide_dry_run_writes_nothing():
    repo = FakeRepo()
    result, repo = _run(repo=repo, dry_run=True)

    assert result.dry_run is True
    assert result.written == 0
    assert repo.written_decisions == []
    assert repo.flags_written == []
    assert len(result.decisions) > 0, "a dry run still computes the plan"


def test_decide_passes_the_rolling_window_history_to_the_clamp():
    repo = FakeRepo(
        observations={
            "12143548": [guardrails.BudgetObservation(day=AS_OF - dt.timedelta(days=2), budget=14.0)]
        }
    )
    result, _ = _run(repo=repo)

    assert len(repo.observation_calls) == len(CAMPAIGNS)
    since = repo.observation_calls[0][1]
    assert isinstance(since, dt.datetime)
    assert since.date() == AS_OF - dt.timedelta(
        days=guardrails.DEFAULT_POLICY.cumulative_window_days - 1
    )
    # the trailing-window ceiling (14 * 0.7 = 9.8) is above the ±10% floor (9.0),
    # so the per-move cap still binds first here; the history was still passed.
    assert all(row.approved_value >= 9.0 - 1e-9 for row in result.decisions)


def test_decide_refuses_to_plan_against_an_unknown_account_state():
    repo = FakeRepo(budgets={c: 10.0 for c in CAMPAIGNS[:-1]})
    with pytest.raises(ValueError, match="no current budget"):
        _run(repo=repo)


def test_decide_rejects_a_non_date_as_of():
    with pytest.raises(ValueError, match="must be a date"):
        decide.decide(
            model_source=FakeModelSource(),
            repo=FakeRepo(),
            as_of="2026-12-01",  # type: ignore[arg-type]
            optimize=equal_split_optimize(lambda t: 2.0 * t),
        )


def test_decide_holds_everything_flat_when_no_channel_is_identifiable():
    # Degenerate week: `learn`'s diagnostic could not identify any campaign.
    # Holding the plan flat is a valid week; crashing the money step is not.
    repo = FakeRepo()
    source = FakeModelSource(identifiable={c: False for c in CAMPAIGNS})

    result, _ = _run(repo=repo, model_source=source)

    assert result.held_channels == tuple(CAMPAIGNS)
    assert result.decisions == ()
    assert repo.written_decisions == []
    assert repo.write_calls == 1
    assert any("holding all budgets flat" in w for w in result.warnings)
    assert result.company_over == 0.0


def test_decide_window_is_the_seven_days_after_the_run_date():
    seen = {}

    def optimize(model, total_budget, start_date, end_date, writable_channels=None):
        seen["dates"] = (start_date, end_date)
        budgets = {c: total_budget / len(CAMPAIGNS) for c in CHANNELS}
        return FakeBudgets(budgets), FakeResult(2.0 * total_budget)

    _run(optimize=optimize)

    assert seen["dates"] == (dt.date(2026, 12, 2), dt.date(2026, 12, 8))

# --------------------------------------------------------------------------- #
# (a) the model load contract — fakes stand in for GCS + BigQuery
# --------------------------------------------------------------------------- #
class FakeArtifactStore:
    """``ArtifactStore`` with the two documented GCS locations."""

    def __init__(self, run_id="2026-11-29T000000Z", model=None):
        self.run_id = run_id
        self.model = model or FakeModel()
        self.loaded = []

    def read_latest_run_id(self):
        return self.run_id

    def load_model(self, run_id):
        self.loaded.append(run_id)
        return self.model


class FakeArtifacts:
    """``ModelArtifacts`` — rows exactly as ``darpa.model_artifacts`` holds them."""

    def __init__(self, rows):
        self.rows = list(rows)
        self.asked = []

    def channel_summary(self, run_id):
        self.asked.append(run_id)
        return self.rows


def test_model_source_reads_the_latest_pointer_and_the_summary():
    store = FakeArtifactStore(run_id="2026-12-01T000000Z")
    artifacts = FakeArtifacts(
        [
            {"channel": "12143548", "coefficient": 2.5, "identifiable": True},
            {"channel": "806052465", "coefficient": 0.4, "identifiable": False},
        ]
    )

    loaded = decide.GcsModelSource(store, artifacts).load()

    assert loaded.run_id == "2026-12-01T000000Z"
    assert store.loaded == ["2026-12-01T000000Z"]
    assert artifacts.asked == ["2026-12-01T000000Z"]
    assert loaded.coefficients == {"12143548": 2.5, "806052465": 0.4}
    assert loaded.identifiable == {"12143548": True, "806052465": False}


def test_model_source_fails_loudly_without_coefficient_rows():
    with pytest.raises(ValueError, match="no coefficient rows"):
        decide.GcsModelSource(FakeArtifactStore(), FakeArtifacts([])).load()


def test_model_source_rejects_a_model_without_channels():
    class NoChannels:
        channel_columns = ()

    with pytest.raises(ValueError, match="no channel_columns"):
        decide.GcsModelSource(
            FakeArtifactStore(model=NoChannels()),
            FakeArtifacts([{"channel": "12143548", "coefficient": 1.0}]),
        ).load()


def test_gcs_store_refuses_a_path_like_run_id():
    # The pointer is a token, not a path: "../" must never reach a blob name.
    store = decide.GcsArtifactStore()
    with pytest.raises(ValueError, match="refusing unusable run id"):
        store.load_model("../../etc/passwd")


# --------------------------------------------------------------------------- #
# (a, cont.) the GCS layout — decide must read what learn.py actually writes
#
# learn.py publishes mmm/latest.json (JSON with run_id + model URI) and
# mmm/artifacts/<run_id>/model.nc; handoff-and-budget.md documents an older
# one-line mmm/latest + model.pkl. Both must work: the producer is code and the
# doc is prose, and a drift between them must not become "no model this week".
# --------------------------------------------------------------------------- #
class FakeNotFound(Exception):
    """Shaped like ``google.api_core.exceptions.NotFound`` (name + code)."""

    code = 404


class FakeBlob:
    def __init__(self, store, name):
        self._store = store
        self.name = name

    def _body(self):
        if self.name not in self._store.objects:
            raise FakeNotFound(f"gs://{self._store.bucket_name}/{self.name} not found")
        return self._store.objects[self.name]

    def download_as_text(self):
        return self._body().decode("utf-8")

    def download_as_bytes(self):
        return self._body()


class FakeBucket:
    def __init__(self, store):
        self._store = store

    def blob(self, name):
        return FakeBlob(self._store, name)


class FakeStorage:
    """The smallest object that looks like ``google.cloud.storage.Client``."""

    bucket_name = "darpa-mmm-artifacts"

    def __init__(self, objects=None):
        self.objects = dict(objects or {})

    def bucket(self, name):
        self.bucket_name = name
        return FakeBucket(self)


RUN_ID = "mmm-20261129T000000Z"
MODEL_URI = f"gs://darpa-mmm-artifacts/mmm/artifacts/{RUN_ID}/model.nc"


def _learn_layout(loader):
    """The objects (and store) ``learn.save_artifacts`` + ``publish_latest_pointer`` write."""
    storage = FakeStorage(
        {
            "mmm/latest.json": json.dumps(
                {
                    "run_id": RUN_ID,
                    "trained_at": "2026-11-29T00:00:00Z",
                    "model": MODEL_URI,
                    "trace": f"gs://darpa-mmm-artifacts/mmm/artifacts/{RUN_ID}/trace.nc",
                    "metadata": f"gs://darpa-mmm-artifacts/mmm/artifacts/{RUN_ID}/metadata.json",
                    "prefix": f"gs://darpa-mmm-artifacts/mmm/artifacts/{RUN_ID}",
                }
            ).encode("utf-8"),
            f"mmm/artifacts/{RUN_ID}/model.nc": b"CDF\x01 not-really-netcdf",
            f"mmm/artifacts/{RUN_ID}/trace.nc": b"CDF\x01 trace",
            f"mmm/artifacts/{RUN_ID}/metadata.json": b"{}",
        }
    )
    return decide.GcsArtifactStore(client=storage, model_loader=loader), storage


def test_gcs_store_reads_learns_json_pointer():
    loader_calls = []
    store, _ = _learn_layout(lambda path: loader_calls.append(path) or "MODEL")

    assert store.read_latest_run_id() == RUN_ID


def test_gcs_store_loads_the_netcdf_model_through_the_pointer_hint():
    seen = {}

    def loader(path):
        seen["name"] = Path(path).name
        seen["bytes"] = Path(path).read_bytes()
        return "MODEL"

    store, _ = _learn_layout(loader)
    run_id = store.read_latest_run_id()

    assert store.load_model(run_id) == "MODEL"
    # the pointer named model.nc, so that object is the one downloaded
    assert seen["name"] == "model.nc"
    assert seen["bytes"].startswith(b"CDF")


def test_gcs_store_falls_back_to_the_documented_one_line_pointer_and_pickle():
    # handoff-and-budget.md's shape: one line "<run_id>", a pickled model.pkl.
    storage = FakeStorage(
        {
            "mmm/latest": f"{RUN_ID}\n".encode("utf-8"),
            f"mmm/artifacts/{RUN_ID}/model.pkl": pickle.dumps({"channels": ["12143548"]}),
        }
    )
    store = decide.GcsArtifactStore(client=storage)

    run_id = store.read_latest_run_id()

    assert run_id == RUN_ID
    assert store.load_model(run_id) == {"channels": ["12143548"]}


def test_gcs_store_reports_a_missing_pointer_loudly():
    store = decide.GcsArtifactStore(client=FakeStorage())

    with pytest.raises(ValueError, match="no latest-model pointer"):
        store.read_latest_run_id()


def test_gcs_store_rejects_a_path_like_run_id_in_the_pointer():
    storage = FakeStorage({"mmm/latest.json": json.dumps({"run_id": "../../etc/passwd"}).encode()})
    with pytest.raises(ValueError, match="unusable run id"):
        decide.GcsArtifactStore(client=storage).read_latest_run_id()


def test_gcs_store_reports_a_missing_model_object_loudly():
    storage = FakeStorage({"mmm/latest.json": json.dumps({"run_id": RUN_ID}).encode("utf-8")})
    store = decide.GcsArtifactStore(client=storage)
    store.read_latest_run_id()

    with pytest.raises(ValueError, match="holds no model object"):
        store.load_model(RUN_ID)


# --------------------------------------------------------------------------- #
# The entry point: main.py invokes the decide step (engine/jobs/mmm-act/main.py)
# --------------------------------------------------------------------------- #
MAIN_PATH = ENGINE / "jobs" / "mmm-act" / "main.py"


def _load_main():
    spec = importlib.util.spec_from_file_location("mmm_act_main", MAIN_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_decide_result(**kwargs):
    """A DecideResult with one decision row, as the real step would return."""
    plan = decide.CandidatePlan(
        total_budget=490.0,
        predicted_margin=900.0,
        profit=410.0,
        budgets={c: 61.25 for c in CHANNELS},
    )
    return decide.DecideResult(
        as_of=kwargs["as_of"],
        run_id=RUN_ID,
        total_weekly_budget=560.0,
        total_overridden=False,
        best_plan=plan,
        scanned=(plan,),
        decisions=(),
        freezes=(),
        held_channels=(),
        frozen_channels=(),
        company_over=0.0,
        written=0,
        dry_run=bool(kwargs["dry_run"]),
        warnings=("a warning a human should read",),
    )


def test_main_invokes_the_decide_step_and_prints_the_plan():
    main_mod = _load_main()
    calls = []

    def fake_decide(**kwargs):
        calls.append(kwargs)
        return _fake_decide_result(**kwargs)

    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = main_mod.main(
            ["--as-of", "2026-12-01", "--dry-run", "--window-days", "7"],
            decide_fn=fake_decide,
            model_source=object(),
            repo=object(),
        )

    assert code == 0
    assert len(calls) == 1
    assert calls[0]["as_of"] == dt.date(2026, 12, 1)
    assert calls[0]["window_days"] == 7
    assert calls[0]["candidates"] == 21
    assert calls[0]["dry_run"] is True

    printed = json.loads(buffer.getvalue())
    assert printed["step"] == "decide"
    assert printed["model_run_id"] == RUN_ID
    assert printed["plan"]["total_budget"] == pytest.approx(490.0)
    assert printed["plan"]["budgets_daily"]["12143548"] == pytest.approx(8.75)
    assert printed["warnings"] == ["a warning a human should read"]
    assert printed["dry_run"] is True


def test_main_quiet_mode_prints_one_line():
    main_mod = _load_main()
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = main_mod.main(
            ["--as-of", "2026-12-01", "--quiet"],
            decide_fn=_fake_decide_result,
            model_source=object(),
            repo=object(),
        )

    assert code == 0
    line = buffer.getvalue().strip()
    assert line.count("\n") == 0
    assert json.loads(line)["plan_total"] == pytest.approx(490.0)


def test_main_returns_nonzero_when_decide_fails():
    main_mod = _load_main()

    def broken(**kwargs):
        raise RuntimeError("the profit scan produced no solvable candidate total")

    with redirect_stdout(io.StringIO()):
        code = main_mod.main(
            ["--as-of", "2026-12-01"],
            decide_fn=broken,
            model_source=object(),
            repo=object(),
        )

    assert code == 1


def test_main_rejects_an_unparseable_as_of():
    main_mod = _load_main()
    with redirect_stdout(io.StringIO()):
        code = main_mod.main(["--as-of", "next tuesday"], decide_fn=_fake_decide_result)
    assert code == 2


def test_main_defaults_as_of_to_today_utc():
    main_mod = _load_main()
    calls = []

    def fake_decide(**kwargs):
        calls.append(kwargs)
        return _fake_decide_result(**kwargs)

    with redirect_stdout(io.StringIO()):
        assert main_mod.main(["--quiet"], decide_fn=fake_decide) == 0

    assert calls[0]["as_of"] == dt.datetime.now(dt.timezone.utc).date()


def test_main_engine_import_resolves_the_real_decide_module():
    # The wiring path, not just the injected fake: main.py must find and import
    # engine/src/decide.py from the repo layout.
    main_mod = _load_main()
    assert (main_mod.SRC_DIR / "decide.py").is_file()

    decide_mod, bq_mod = main_mod._engine()

    assert decide_mod is decide
    assert hasattr(bq_mod, "BigQueryRepository")


def test_run_decide_runs_the_real_step_with_only_collaborator_fakes():
    # No decide_fn, no decide_mod: the real decide.decide() runs against a fake
    # model source, a fake repository and a fake allocator — the full
    # model -> scan -> clamp -> write -> freeze path behind main.py.
    main_mod = _load_main()
    repo = FakeRepo(
        fresh={"12143548": decide.FreshAttribution("12143548", attributed_margin=250.0, spend=10.0)}
    )

    result = main_mod.run_decide(
        AS_OF,
        model_source=FakeModelSource(),
        repo=repo,
        optimize=equal_split_optimize(lambda total: 4.0 * total - 0.004 * total**2),
        dry_run=False,
    )

    assert repo.write_calls == 1
    assert len(result.decisions) == len(repo.written_decisions) > 0
    assert all(row.status == "approved" for row in result.decisions)
    assert [flag.campaign_id for flag in result.freezes] == ["12143548"]
    assert repo.flags_written[0]["flag_name"] == "freeze_campaign_12143548"

    record = main_mod.summarize(result)
    assert record["step"] == "decide"
    assert record["written"] == len(result.decisions)
    assert record["freezes"][0]["campaign_id"] == "12143548"
    assert record["scanned_totals"] == sorted(record["scanned_totals"])


def test_main_parser_defaults_match_the_sdd_contract():
    args = _load_main().build_parser().parse_args([])

    assert args.candidates == 21
    assert args.window_days == 7
    assert args.attribution_window_days == 28
    assert args.freeze_threshold == pytest.approx(1.0)
    assert args.dry_run is False
    assert args.project == "darpa-pipeline"
    assert args.dataset == "darpa"


# --------------------------------------------------------------------------- #
# The BigQuery query text (offline — the text, not a live run)
# --------------------------------------------------------------------------- #
def test_fresh_attribution_sql_is_scoped_and_parameterless():
    sql = decide.fresh_attribution_sql("darpa-pipeline", "darpa", 28)

    assert "`darpa-pipeline.darpa.clientco_booking_google_ads_attribution`" in sql
    assert "`darpa-pipeline.darpa.daily_contribution_margin`" in sql
    assert "`darpa-pipeline.darpa.daily_google_ads`" in sql
    assert "LOWER(a.attribution_status) = 'attributed'" in sql
    assert "ON m.booking_number = a.booking_number" in sql
    assert sql.count("INTERVAL 28 DAY") == 2
    assert "@" not in sql, "no bound parameters: the interval is int-rendered"

    with pytest.raises(ValueError):
        decide.fresh_attribution_sql("p", "d", 0)


# --------------------------------------------------------------------------- #
# The model side of the fresh check: profit per dollar, not saturation_beta
#
# `model_artifacts.coefficient` is `saturation_beta` on pymc-marketing's
# max-abs-scaled space — learn.py's own `model_profit_per_dollar` docstring says
# a per-dollar reading of it is meaningless. Comparing a fresh dollar ratio
# against it reports a multiple of drift on every channel and freezes the whole
# account every week, so decide must compare against the model's own
# profit-per-dollar when the model can produce it.
# --------------------------------------------------------------------------- #
class _Coord:
    def __init__(self, names):
        self.values = list(names)


class _Means:
    def __init__(self, values):
        self.values = list(values)


class _Ratio:
    """Stand-in for ``incrementality.contribution_over_spend(...)``."""

    dims = ("draw", "channel")
    coords = {"channel": _Coord(CHANNELS)}

    def __init__(self, values):
        self._values = list(values)

    def mean(self, dim):  # noqa: ARG002 - the draw dim is all we average over
        return _Means(self._values)


class _Incrementality:
    def __init__(self, values):
        self._values = values
        self.calls = []

    def contribution_over_spend(self, frequency=None):
        self.calls.append(frequency)
        if isinstance(self._values, Exception):
            raise self._values
        return _Ratio(self._values)


class _ModelWithIncrementality(FakeModel):
    def __init__(self, values):
        self.incrementality = _Incrementality(values)


def test_model_profit_per_dollar_reads_the_incrementality_evaluator():
    values = [1.5, 2.5, 0.5, 3.0, 1.0, 1.25, 2.0, 0.75, 0.0]
    model = _ModelWithIncrementality(values)

    assert decide.model_profit_per_dollar(model) == dict(zip(CHANNELS, values))
    assert model.incrementality.calls == ["all_time"]


def test_model_profit_per_dollar_gives_up_quietly():
    # No evaluator, a broken property, or a failed evaluation are all "cannot
    # compute" — never a crashed money step, and never an invented number.
    assert decide.model_profit_per_dollar(FakeModel()) == {}
    assert decide.model_profit_per_dollar(_ModelWithIncrementality(RuntimeError("no posterior"))) == {}

    class Explodes(FakeModel):
        @property
        def incrementality(self):
            raise AttributeError("no such evaluator on this library version")

    assert decide.model_profit_per_dollar(Explodes()) == {}


def test_decide_compares_fresh_attribution_to_the_models_profit_per_dollar():
    # The model believes $2.00 profit per dollar; `model_artifacts.coefficient`
    # says 10.0 (scaled space, meaningless per dollar). Fresh numbers are chosen
    # so the two readings disagree in BOTH directions:
    #   12143548 fresh 5.00 -> vs 2.00 = drift 1.5 (freeze); vs 10.0 = 0.5 (no)
    #   806052465 fresh 3.50 -> vs 2.00 = drift 0.75 (no); vs 10.0 = 6.5 (freeze)
    repo = FakeRepo(
        fresh={
            "12143548": decide.FreshAttribution("12143548", attributed_margin=50.0, spend=10.0),
            "806052465": decide.FreshAttribution("806052465", attributed_margin=35.0, spend=10.0),
        }
    )
    source = FakeModelSource(
        coefficients={c: 10.0 for c in CAMPAIGNS},
        profit_per_dollar={c: 2.0 for c in CAMPAIGNS},
    )

    result, _ = _run(repo=repo, model_source=source)

    assert [f.campaign_id for f in result.freezes] == ["12143548"]
    assert result.freezes[0].model_coefficient == pytest.approx(2.0)
    assert not any(
        "scaled space" in w for w in result.warnings
    ), "the model produced profit-per-dollar, so no fallback warning"


def test_decide_says_so_when_it_falls_back_to_the_scaled_coefficient():
    repo = FakeRepo(
        fresh={"12143548": decide.FreshAttribution("12143548", attributed_margin=250.0, spend=10.0)}
    )

    result, _ = _run(repo=repo)  # FakeModelSource has no profit_per_dollar

    assert any("saturation_beta" in w for w in result.warnings)
    assert [f.campaign_id for f in result.freezes] == ["12143548"]


# --------------------------------------------------------------------------- #
# The freeze takes effect in the run that detects it (§6: "stops being moved")
# --------------------------------------------------------------------------- #
def test_decide_holds_a_newly_drifted_channel_flat_this_run():
    repo = FakeRepo(
        fresh={"12143548": decide.FreshAttribution("12143548", attributed_margin=250.0, spend=10.0)}
    )

    result, repo = _run(repo=repo)

    assert "12143548" in result.frozen_channels
    assert not any(row.campaign_id == "12143548" for row in result.decisions)
    assert len(result.decisions) == len(CAMPAIGNS) - 1 > 0
    assert any("frozen this run" in w for w in result.warnings)
    assert repo.flags_written[0]["flag_name"] == "freeze_campaign_12143548"


def test_decide_excludes_a_frozen_channel_from_the_optimiser():
    repo = FakeRepo(flags={"freeze_campaign_12143548": "true"})
    seen = {}

    def optimize(model, total_budget, start_date, end_date, writable_channels=None):
        seen["writable"] = list(writable_channels)
        share = total_budget / len(writable_channels)
        budgets = {c: (share if c in writable_channels else 0.0) for c in CHANNELS}
        return FakeBudgets(budgets), FakeResult(3.0 * total_budget)

    _run(repo=repo, optimize=optimize)

    assert "12143548" not in seen["writable"]


def test_freeze_flags_for_a_non_writable_channel_are_ignored_by_the_plan():
    # An operator typo (`freeze_campaign_meta`) must not crash the plan.
    repo = FakeRepo(flags={"freeze_campaign_meta": "true"})

    result, _ = _run(repo=repo)

    assert "meta" in result.frozen_channels  # reported as read
    assert not any(row.campaign_id == "meta" for row in result.decisions)


# --------------------------------------------------------------------------- #
# The step owns its own entry point; the job wrapper calls it
# --------------------------------------------------------------------------- #
def test_decide_module_exposes_the_step_entry_point():
    assert callable(decide.main)
    assert callable(decide.run)
    assert callable(decide.build_parser)
    args = decide.build_parser().parse_args([])
    assert args.candidates == 21
    assert args.window_days == 7
    assert args.dry_run is False


def test_job_main_delegates_to_the_decide_modules_main():
    main_mod = _load_main()
    calls = {}

    def fake_main(argv, **kwargs):
        calls["argv"] = list(argv)
        calls["kwargs"] = kwargs
        return 0

    stub = SimpleNamespace(main=fake_main)
    code = main_mod.main(["--as-of", "2026-12-01", "--dry-run"], decide_mod=stub)

    assert code == 0
    assert calls["argv"] == ["--as-of", "2026-12-01", "--dry-run"]
    assert calls["kwargs"]["model_source"] is None

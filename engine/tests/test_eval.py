"""Proof tests for the three things the sign-off said were missing (§9/§10).

(a) Cumulative drift bound — the rolling 7-day cap is enforced, in
    ``guardrails.clamp_budget`` *and* again on the write path in ``apply``.
(b) Evaluation harness — ``eval.evaluate`` turns a synthetic before/after into a
    per-decision lift row, net of the control group, and
    ``eval.promotion_ready`` refuses to open the gate without evidence.
(c) Shadow / dry-run gate — the default mode makes ZERO Google Ads calls of any
    kind, and live refuses without a named human plus a passing gate.

Everything here is synthetic and offline: no BigQuery, no Google Ads, no
network. The fakes below implement the same repository/client surface as
``src/bq.py`` and ``src/ads.py``.
"""

from __future__ import annotations

import datetime as dt
import inspect
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional

import pytest

import apply as apply_mod
import eval as eval_mod
import guardrails

REPO_ROOT = Path(__file__).resolve().parent.parent
NOW = dt.datetime(2026, 11, 25, 12, 0, tzinfo=dt.timezone.utc)
D = dt.timedelta(days=1)


# ---------------------------------------------------------------------------
# Fakes: same surface as src/bq.py and src/ads.py.
# ---------------------------------------------------------------------------


@dataclass
class FakeDecision:
    decision_id: str
    campaign_id: str
    action: str = "set_budget"
    proposed_value: Optional[float] = None
    approved_value: Optional[float] = None
    status: str = "approved"
    applied_at: Optional[dt.datetime] = None


@dataclass
class FakeHistory:
    campaign_id: str
    field: str = "budget_usd"
    new_value: Optional[float] = None
    recorded_at: Optional[dt.datetime] = None


@dataclass
class FakeRepo:
    decisions: List[FakeDecision] = field(default_factory=list)
    flags: Dict[str, str] = field(default_factory=lambda: {"kill_switch": "false"})
    budget_mirror: Dict[str, float] = field(default_factory=dict)
    history: List[FakeHistory] = field(default_factory=list)
    realized_spend: Optional[float] = None
    outcomes: List[dict] = field(default_factory=list)
    events: List[str] = field(default_factory=list)

    # -- flags -------------------------------------------------------------
    def read_control_flags(self) -> Mapping[str, str]:
        return dict(self.flags)

    # -- decisions ---------------------------------------------------------
    def list_approved_decisions(self) -> List[FakeDecision]:
        return [d for d in self.decisions if d.status == "approved"]

    def claim_decision(self, decision_id: str, claimed_at: dt.datetime) -> bool:
        for d in self.decisions:
            if d.decision_id == decision_id and d.status == "approved":
                d.status = "applying"
                return True
        return False

    def mark_applied(self, decision_id: str, applied_at: dt.datetime) -> None:
        for d in self.decisions:
            if d.decision_id == decision_id:
                d.status = "applied"
                d.applied_at = applied_at

    def mark_shadowed(self, decision_id: str, detail: str, at: dt.datetime) -> None:
        self.events.append(f"mark_shadowed:{decision_id}")
        for d in self.decisions:
            if d.decision_id == decision_id:
                d.status = "shadowed"
                d.applied_at = at

    def mark_rejected(self, decision_id: str, reason: str, at: dt.datetime) -> None:
        for d in self.decisions:
            if d.decision_id == decision_id:
                d.status = "rejected"

    def mark_failed(self, decision_id: str, error: str, at: dt.datetime) -> None:
        for d in self.decisions:
            if d.decision_id == decision_id:
                d.status = "failed"

    # -- history / ledger ---------------------------------------------------
    def record_budget_history(self, decision_id: str, campaign_id: str, field: str,
                              prior_value: Optional[float], prior_status: Optional[str],
                              new_value: Optional[float], new_status: Optional[str],
                              recorded_at: dt.datetime) -> str:
        self.history.append(FakeHistory(campaign_id, field, new_value, recorded_at))
        return f"{decision_id}::h"

    def mark_history_applied(self, history_id: str, at: dt.datetime) -> None:
        pass

    def mark_history_failed(self, history_id: str, error: str, at: dt.datetime) -> None:
        pass

    def read_budgets(self) -> Mapping[str, float]:
        return dict(self.budget_mirror)

    def budget_history_since(self, campaign_id: str, since: dt.datetime) -> List[FakeHistory]:
        return [
            h for h in self.history
            if h.campaign_id == campaign_id
            and h.field == "budget_usd"
            and h.new_value is not None
            and (h.recorded_at is None or h.recorded_at >= since)
        ]

    def realized_spend_7d(self) -> Optional[float]:
        return self.realized_spend

    def write_decision_outcome(self, row: Mapping[str, object]) -> None:
        self.outcomes.append(dict(row))


@dataclass
class FakeState:
    budget_usd: float
    status: str = "ENABLED"


@dataclass
class FakeAds:
    """Records every call. An empty list is the proof that nothing was called."""

    states: Dict[str, FakeState] = field(default_factory=dict)
    validations: List[dict] = field(default_factory=list)
    mutations: List[dict] = field(default_factory=list)

    def read_campaign_state(self, campaign_id: str):
        import ads as ads_mod

        state = self.states[campaign_id]
        return ads_mod.CampaignState(
            campaign_id=campaign_id, budget_usd=state.budget_usd, status=state.status
        )

    def snapshot_budgets(self) -> Mapping[str, float]:
        return {cid: s.budget_usd for cid, s in self.states.items()}

    def validate_only(self, campaign_id: str, meta: Mapping[str, object]) -> None:
        self.validations.append({"campaign_id": campaign_id, **dict(meta)})

    def mutate(self, campaign_id: str, meta: Mapping[str, object]) -> None:
        self.mutations.append({"campaign_id": campaign_id, **dict(meta)})
        if meta["field"] == "budget_usd":
            self.states[campaign_id].budget_usd = float(meta["new_budget_usd"])


def obs(day: dt.date, budget: float) -> guardrails.BudgetObservation:
    return guardrails.BudgetObservation(day=day, budget=budget)


def ready_gate() -> eval_mod.PromotionState:
    return eval_mod.PromotionState(
        ready=True, measured=30, wins=20, losses=8, flats=2, insufficient=0,
        win_rate=0.67, median_lift=0.05, total_incremental_contribution_margin=250.0, reasons=(),
    )


# ---------------------------------------------------------------------------
# (a) cumulative drift bound
# ---------------------------------------------------------------------------


def test_rolling_7day_cap_clamps_a_compounding_sequence():
    """+10%/day for a week is +95% naive; the rolling cap must stop it well short."""
    policy = guardrails.DEFAULT_POLICY
    day0 = NOW.date() - dt.timedelta(days=7)
    baseline = 20.0
    history = [obs(day0, baseline)]
    applied = [baseline]

    for i in range(1, 8):
        as_of = day0 + dt.timedelta(days=i)
        requested = round(applied[-1] * 1.10, 2)
        result = guardrails.clamp_budget(
            policy, applied[-1], requested, history=history, as_of=as_of
        )
        applied.append(round(result.approved, 2))
        history.append(obs(as_of, result.approved))

    naive = [round(baseline * (1.10 ** i), 2) for i in range(8)]

    # The unbounded path (this is the bug: the old rule allowed exactly this).
    assert naive[3] == pytest.approx(26.62)
    assert naive[7] == pytest.approx(38.97)  # +95% in one week

    # The enforced path: stopped at the window ceiling the day it would breach.
    assert applied[3] == pytest.approx(26.00), applied
    assert applied[-1] < naive[-1]
    assert applied[-1] / baseline < 1.50

    # The rule itself: in EVERY trailing 7-day window, no two budgets are more
    # than max_cumulative_shift_pct_7d apart.
    series = [baseline] + applied[1:]
    for end in range(len(series)):
        window = series[max(0, end - 6): end + 1]
        for a in window:
            for b in window:
                assert abs(b - a) / a <= policy.max_cumulative_shift_pct_7d + 1e-9, (
                    f"window ending index {end} breached: {a} -> {b}"
                )


def test_cumulative_band_is_pairwise_not_anchor():
    """A deep drop then a fast rebuild is a >30% swing; the trough must cap it."""
    policy = guardrails.DEFAULT_POLICY
    d0 = NOW.date() - dt.timedelta(days=5)
    history = [
        obs(d0, 20.0),
        obs(d0 + D, 14.0),        # -30%: the window floor
        obs(d0 + 2 * D, 15.4),
        obs(d0 + 3 * D, 16.94),
    ]
    result = guardrails.clamp_budget(
        policy, 16.94, 18.63, history=history, as_of=d0 + 4 * D
    )
    # per-day alone would allow 18.63; the trough (14.00) caps it at 18.20.
    assert result.approved == pytest.approx(18.20)
    assert any("max_cumulative_shift_pct_7d" in r for r in result.reasons)


def test_cumulative_bound_is_re_enforced_on_the_write_path():
    """Double enforcement: apply re-derives the band and writes the smaller value."""
    repo = FakeRepo(
        decisions=[FakeDecision("d1", "111", approved_value=26.62, proposed_value=26.62)],
        history=[
            FakeHistory("111", "budget_usd", 22.0, NOW - 3 * D),
            FakeHistory("111", "budget_usd", 20.0, NOW - 5 * D),
        ],
        budget_mirror={"111": 24.2},
    )
    ads = FakeAds(states={"111": FakeState(24.2)})

    outcomes = apply_mod.run(repo, ads, now=NOW)

    assert outcomes[0].status in (apply_mod.SHADOWED, apply_mod.APPLIED)
    # Per-day cap alone would allow 26.62. The window (min 20.00) allows 26.00.
    assert outcomes[0].written_value == pytest.approx(26.00)
    assert "max_cumulative_shift_pct_7d" in outcomes[0].detail


def test_cumulative_bound_needs_a_history_reader():
    """A repository that cannot supply history must stop the run, not weaken it."""
    repo = FakeRepo(
        decisions=[FakeDecision("d1", "111", approved_value=22.0, proposed_value=22.0)],
        budget_mirror={"111": 20.0},
    )
    ads = FakeAds(states={"111": FakeState(20.0)})
    repo.budget_history_since = None  # type: ignore[assignment]

    with pytest.raises(RuntimeError, match="cumulative drift bound"):
        apply_mod.run(repo, ads, now=NOW)


def test_rolling_spend_ceiling_freezes_increases():
    """Realized spend past the 7-day ceiling means cuts only."""
    policy = guardrails.DEFAULT_POLICY
    repo = FakeRepo(
        decisions=[FakeDecision("d1", "111", approved_value=22.0, proposed_value=22.0)],
        realized_spend=policy.max_rolling_spend_company_7d + 10.0,
        budget_mirror={"111": 20.0},
    )
    ads = FakeAds(states={"111": FakeState(20.0)})

    outcomes = apply_mod.run(repo, ads, now=NOW)

    assert outcomes[0].written_value == pytest.approx(20.0)  # no increase
    assert "frozen" in outcomes[0].detail


def test_config_declares_the_cumulative_rules():
    cfg = json.loads((REPO_ROOT / "config" / "guardrails.json").read_text())
    policy = guardrails.DEFAULT_POLICY
    assert cfg["max_cumulative_shift_pct_7d"] == policy.max_cumulative_shift_pct_7d == 0.30
    assert cfg["cumulative_window_days"] == policy.cumulative_window_days == 7
    assert cfg["max_rolling_spend_company_7d"] == policy.max_rolling_spend_company_7d
    assert policy.max_rolling_spend_company_7d == pytest.approx(
        round(guardrails.OBSERVED_SPEND["company_daily_avg_30d"] * 7 * guardrails.ROLLING_MULTIPLE, 2)
    )


# ---------------------------------------------------------------------------
# (b) evaluation harness
# ---------------------------------------------------------------------------


class FakeSource:
    """Synthetic daily spend + contribution_margin per campaign."""

    def __init__(self, rows: Dict[tuple, tuple]) -> None:
        self._rows = rows

    def daily_metrics(self, campaign_id: str, start: dt.date, end: dt.date) -> List[dict]:
        out = []
        day = start
        while day <= end:
            if (campaign_id, day) in self._rows:
                spend, contribution_margin = self._rows[(campaign_id, day)]
                out.append({"date": day, "spend": spend, "contribution_margin": contribution_margin})
            day += D
        return out

    def campaign_ids(self) -> List[str]:
        return sorted({cid for cid, _ in self._rows})


def add_series(rows, campaign_id, start, end, spend, contribution_margin):
    day = start
    while day <= end:
        rows[(campaign_id, day)] = (spend, contribution_margin)
        day += D


def before_after_source(campaign_post_contribution_margin: float, control_post_contribution_margin: float):
    applied = dt.date(2026, 3, 1)
    pre_start = applied - dt.timedelta(days=28)
    post_end = applied + dt.timedelta(days=27)
    rows: Dict[tuple, tuple] = {}
    add_series(rows, "111", pre_start, applied - D, 10.0, 20.0)   # mpd 2.00
    add_series(rows, "111", applied, post_end, 10.0, campaign_post_contribution_margin)
    add_series(rows, "222", pre_start, applied - D, 10.0, 15.0)   # mpd 1.50
    add_series(rows, "222", applied, post_end, 10.0, control_post_contribution_margin)
    return FakeSource(rows), applied


def test_eval_writes_a_per_decision_lift_row():
    source, applied = before_after_source(campaign_post_contribution_margin=25.0, control_post_contribution_margin=15.0)
    result = eval_mod.evaluate(
        {"decision_id": "d-001", "campaign_id": "111", "action": "set_budget", "applied_at": applied},
        source,
        evaluated_at=dt.datetime(2026, 4, 1, tzinfo=dt.timezone.utc),
    )
    row = result.row

    assert row["metric"] == "contribution_margin_per_dollar"
    assert row["window_days"] == 28
    assert row["pre_mpd"] == pytest.approx(2.00)
    assert row["post_mpd"] == pytest.approx(2.50)
    assert row["lift_naive"] == pytest.approx(0.25)
    assert row["control_used"] is True
    assert row["lift_estimate"] == pytest.approx(0.25)
    assert row["incremental_contribution_margin"] == pytest.approx(140.0)  # 280 spend * $0.50
    assert row["sufficient_data"] is True
    assert row["verdict"] == "win"
    assert row["shadow"] is False
    assert set(eval_mod.OUTCOME_COLUMNS) <= set(row)

    # One row per decision, written to the documented table.
    writer = eval_mod.InMemoryOutcomeWriter()
    writer.write([row])
    assert [r["decision_id"] for r in writer.rows] == ["d-001"]
    assert eval_mod.OUTCOMES_TABLE == "decision_outcomes"


def test_eval_controls_for_seasonality():
    """Campaign +25% while the account also +25% is not a lift."""
    source, applied = before_after_source(campaign_post_contribution_margin=25.0, control_post_contribution_margin=18.75)
    result = eval_mod.evaluate(
        {"decision_id": "d-002", "campaign_id": "111", "applied_at": applied}, source
    )
    assert result.row["lift_naive"] == pytest.approx(0.25)
    assert result.row["lift_estimate"] == pytest.approx(0.0, abs=1e-9)
    assert result.row["verdict"] == "flat"


def test_eval_refuses_to_score_without_enough_data():
    _, applied = before_after_source(25.0, 15.0)
    result = eval_mod.evaluate(
        {"decision_id": "d-003", "campaign_id": "111", "applied_at": applied}, FakeSource({})
    )
    assert result.row["sufficient_data"] is False
    assert result.row["verdict"] == "insufficient"
    assert result.row["lift_estimate"] is None


def test_promotion_gate_ignores_shadow_rows_and_demands_evidence():
    def outcome(i: int, lift: float, *, shadow: bool = False) -> dict:
        return {
            "decision_id": f"d{i}",
            "window_days": 28,
            "shadow": shadow,
            "sufficient_data": True,
            "verdict": "win" if lift > 0.02 else ("loss" if lift < -0.02 else "flat"),
            "lift_estimate": lift,
            "incremental_contribution_margin": 10.0 * lift,
            "evaluated_at": "2026-04-01T00:00:00+00:00",
        }

    state = eval_mod.promotion_ready([outcome(i, 0.30, shadow=True) for i in range(40)])
    assert state.ready is False and state.measured == 0

    state = eval_mod.promotion_ready([outcome(i, 0.10) for i in range(25)])
    assert state.ready is True, state.reasons

    assert eval_mod.promotion_ready([outcome(i, -0.10) for i in range(25)]).ready is False


# ---------------------------------------------------------------------------
# (c) shadow / dry-run gate
# ---------------------------------------------------------------------------


def _shadow_world():
    repo = FakeRepo(
        decisions=[FakeDecision("d-shadow", "111", approved_value=22.0, proposed_value=22.0)],
        budget_mirror={"111": 20.0},
    )
    ads = FakeAds(states={"111": FakeState(20.0)})
    return repo, ads


def test_shadow_performs_zero_google_ads_calls():
    repo, ads = _shadow_world()

    outcomes = apply_mod.run(repo, ads, now=NOW)  # default mode = shadow

    assert ads.validations == [] and ads.mutations == []
    assert outcomes[0].status == apply_mod.SHADOWED
    assert outcomes[0].written_value == pytest.approx(22.0)
    assert repo.decisions[0].status == "shadowed"

    # The would-be outcome was recorded, and it is explicitly a projection.
    assert len(repo.outcomes) == 1
    row = repo.outcomes[0]
    assert row["shadow"] is True
    assert row["verdict"] == "pending_post_window"
    assert row["sufficient_data"] is False
    assert row["would_be_budget"] == pytest.approx(22.0)
    assert row["lift_estimate"] is None


def test_shadow_cannot_read_google_ads_even_for_state():
    """Shadow's account state comes from the ledger, not from the Ads API."""
    repo = FakeRepo(
        decisions=[FakeDecision("d1", "111", approved_value=22.0, proposed_value=22.0)]
    )  # budget_mirror is empty
    ads = FakeAds(states={"111": FakeState(20.0)})

    outcomes = apply_mod.run(repo, ads, now=NOW)

    assert ads.validations == [] and ads.mutations == []
    assert outcomes[0].status == apply_mod.REJECTED
    assert "shadow mode cannot read Google Ads" in outcomes[0].detail


def test_shadow_is_the_default_and_the_cli_default():
    assert apply_mod.SHADOW_DEFAULT is True
    assert inspect.signature(apply_mod.run).parameters["shadow"].default is True
    parser = apply_mod.build_parser()
    assert parser.parse_args([]).shadow is True
    assert parser.parse_args(["--shadow"]).shadow is True
    assert parser.parse_args(["--live"]).shadow is False


def test_live_is_blocked_without_the_gate():
    repo, ads = _shadow_world()

    with pytest.raises(apply_mod.LiveBlocked):
        apply_mod.run(repo, ads, now=NOW, shadow=False)

    with pytest.raises(apply_mod.LiveBlocked, match="promotion gate"):
        apply_mod.run(
            repo, ads, now=NOW, shadow=False,
            authorization=apply_mod.LiveAuthorization(
                approved_by="aidan", promotion=eval_mod.promotion_ready([])
            ),
        )

    assert ads.mutations == []


def test_live_with_full_authorization_mutates_exactly_once():
    """The positive control: the zero-call assertions above can actually fail."""
    repo, ads = _shadow_world()

    outcomes = apply_mod.run(
        repo, ads, now=NOW, shadow=False,
        authorization=apply_mod.LiveAuthorization(approved_by="aidan", promotion=ready_gate()),
    )

    assert [m["campaign_id"] for m in ads.validations] == ["111"]
    assert [m["campaign_id"] for m in ads.mutations] == ["111"]
    assert ads.mutations[0]["new_budget_usd"] == pytest.approx(22.0)
    assert outcomes[0].status == apply_mod.APPLIED


def test_kill_switch_blocks_everything_in_both_modes():
    for shadow in (True, False):
        repo, ads = _shadow_world()
        repo.flags = {"kill_switch": "true"}
        authorization = None if shadow else apply_mod.LiveAuthorization(
            approved_by="aidan", promotion=ready_gate()
        )
        outcomes = apply_mod.run(
            repo, ads, now=NOW, shadow=shadow, authorization=authorization
        )
        assert outcomes[0].status == apply_mod.SKIPPED_KILL_SWITCH
        assert ads.mutations == [] and ads.validations == []
        assert repo.decisions[0].status == "approved"  # untouched, resumes on resume


def test_live_requires_a_named_approver():
    with pytest.raises(ValueError):
        apply_mod.LiveAuthorization(approved_by="   ", promotion=ready_gate())


def test_shadow_writes_nothing_to_google_ads_but_records_the_decision():
    """Shadow is not a no-op: it is an audit trail plus a projection."""
    repo, ads = _shadow_world()
    apply_mod.run(repo, ads, now=NOW)
    assert repo.decisions[0].status == "shadowed"
    assert "mark_shadowed:d-shadow" in repo.events
    assert ads.validations == []

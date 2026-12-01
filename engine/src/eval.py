"""eval — did the change actually work? (design doc §10)

Without this file "the engine works" is unfalsifiable: every budget change is a
coin-flip nobody scores. This module is the scorer.

What it answers
---------------
For one decision (one campaign, one budget change, applied on ``applied_at``),
compare **contribution margin per dollar of spend** over ``window_days`` BEFORE
the change against the same length AFTER it, and write the answer to
``darpa.decision_outcomes`` as one row per decision.

The success metric is defined up front, in this file, not after looking at the
data:

    METRIC = "contribution_margin_per_dollar"      contribution_margin / spend, for the campaign
    DEFAULT_WINDOW_DAYS = 28          the scoring window on each side
    DEFAULT_MIN_EFFECT = 0.02         +2% relative lift is the smallest "real"

Seasonality is controlled by a **difference-in-differences** estimator against a
control group (all the other in-scope campaigns, same dates):

    campaign_change = mpd_post / mpd_pre                    (this campaign)
    control_change  = ctrl_mpd_post / ctrl_mpd_pre           (everything else)
    lift            = campaign_change / control_change - 1

That is the campaign's improvement net of whatever the whole account did over
the same window (weather, season, a holiday weekend). A campaign that goes
$2.00 -> $2.50 while the rest of the account also goes $2.00 -> $2.50 scores
lift = 0, not +25% — which is the honest reading, and the naive lift is kept in
the row (``lift_naive``) so the two are never confused.

``incremental_contribution_margin`` is the same estimate in dollars: what the campaign
actually earned above the counterfactual
(``spend_post * (mpd_post - mpd_pre * control_change)``).

Honesty rules baked in
----------------------
* ``sufficient_data`` is False when either arm has too little spend or too few
  covered days; the row is still written (so the gap is visible) with
  ``verdict='insufficient'``. Nothing is extrapolated.
* A decision evaluated in shadow mode gets ``shadow=True`` and is never counted
  as measured evidence of the engine's effect — shadow rows are projections,
  and the promotion gate filters them out.
* ``evaluate`` is pure: it reads a ``PerformanceSource`` and returns a dict. The
  BigQuery write is a separate, explicitly constructed writer.

CLI
---
    python -m src.eval --decision-id d-123              # dry-run: prints the row
    python -m src.eval --decision-id d-123 --write      # writes to decision_outcomes
    python -m src.eval --promotion-check                # reads outcomes, prints the gate

Writes are OFF unless ``--write`` is passed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import statistics
import sys
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Protocol, Sequence

# ---------------------------------------------------------------------------
# The metric, fixed in advance
# ---------------------------------------------------------------------------

EVALUATOR_VERSION = "1.0.0"
METRIC = "contribution_margin_per_dollar"
DEFAULT_WINDOW_DAYS = 28
DEFAULT_MIN_ARM_SPEND = 50.0        # dollars of spend required in EACH arm
DEFAULT_MIN_COVERAGE = 0.80         # fraction of the window's days that must have data
DEFAULT_MIN_EFFECT = 0.02           # +2% relative DiD lift = the smallest "real" win

# Promotion gate (shadow -> live). Deliberately demanding: the point of shadow
# mode is that it accumulates evidence, and the human flips the switch only when
# the evidence is actually there.
PROMOTION_MIN_DECISIONS = 20        # measured, non-shadow, sufficient decisions
PROMOTION_MIN_WIN_RATE = 0.55       # wins / measured decisions
PROMOTION_MIN_MEDIAN_LIFT = 0.0     # median DiD lift must be positive
PROMOTION_MIN_INCREMENTAL_CONTRIBUTION_MARGIN = 0.0  # and the dollars must be positive too

OUTCOMES_TABLE = "decision_outcomes"

# Columns written, in order. Kept next to the row builder so the schema and the
# code cannot drift apart silently.
OUTCOME_COLUMNS = (
    "decision_id",
    "campaign_id",
    "action",
    "metric",
    "window_days",
    "applied_at",
    "pre_start",
    "pre_end",
    "post_start",
    "post_end",
    "pre_days",
    "post_days",
    "pre_spend",
    "pre_contribution_margin",
    "pre_mpd",
    "post_spend",
    "post_contribution_margin",
    "post_mpd",
    "control_used",
    "control_pre_spend",
    "control_pre_contribution_margin",
    "control_pre_mpd",
    "control_post_spend",
    "control_post_contribution_margin",
    "control_post_mpd",
    "counterfactual_mpd",
    "lift_estimate",
    "lift_naive",
    "lift_abs",
    "incremental_contribution_margin",
    "sufficient_data",
    "verdict",
    "shadow",
    "evaluated_at",
    "evaluator_version",
    # Shadow-only columns (null on measured rows): what WOULD have been written,
    # and the projection the decision itself claimed. Never a measurement.
    "would_be_budget",
    "projected_lift",
    "projected_mpd_delta",
)

# DDL for ops. Never executed by this module (the table is created once by the
# pipeline bootstrap, like every other table in §8).
OUTCOMES_DDL = """
CREATE TABLE IF NOT EXISTS `darpa.decision_outcomes` (
  decision_id      STRING    NOT NULL,
  campaign_id      STRING    NOT NULL,
  action           STRING,
  metric           STRING,
  window_days      INT64,
  applied_at       DATE,
  pre_start        DATE,
  pre_end          DATE,
  post_start       DATE,
  post_end         DATE,
  pre_days         INT64,
  post_days        INT64,
  pre_spend        FLOAT64,
  pre_contribution_margin       FLOAT64,
  pre_mpd          FLOAT64,
  post_spend       FLOAT64,
  post_contribution_margin      FLOAT64,
  post_mpd         FLOAT64,
  control_used     BOOL,
  control_pre_spend  FLOAT64,
  control_pre_contribution_margin FLOAT64,
  control_pre_mpd    FLOAT64,
  control_post_spend FLOAT64,
  control_post_contribution_margin FLOAT64,
  control_post_mpd   FLOAT64,
  counterfactual_mpd FLOAT64,
  lift_estimate    FLOAT64,
  lift_naive       FLOAT64,
  lift_abs         FLOAT64,
  incremental_contribution_margin FLOAT64,
  sufficient_data  BOOL,
  verdict          STRING,
  shadow           BOOL,
  evaluated_at     TIMESTAMP,
  evaluator_version STRING,
  would_be_budget  FLOAT64,
  projected_lift   FLOAT64,
  projected_mpd_delta FLOAT64
)
PARTITION BY applied_at
CLUSTER BY campaign_id, decision_id
"""


# ---------------------------------------------------------------------------
# Source protocol (BQ in production, a dict in tests)
# ---------------------------------------------------------------------------


class PerformanceSource(Protocol):
    """Daily spend + contribution_margin per campaign. Production: BigQuery ``daily_contribution_margin``."""

    def daily_metrics(self, campaign_id: str, start: dt.date, end: dt.date) -> list[dict]:
        """Rows with keys ``date`` (date), ``spend`` (float), ``contribution_margin`` (float)."""

    def campaign_ids(self) -> list[str]:
        """Every in-scope campaign id (used to build the control group)."""


@dataclass(frozen=True)
class ArmTotals:
    spend: float
    contribution_margin: float
    days: int

    @property
    def mpd(self) -> float | None:
        return (self.contribution_margin / self.spend) if self.spend > 0 else None


def _totals(rows: Iterable[Mapping]) -> ArmTotals:
    spend = 0.0
    contribution_margin = 0.0
    days: set[dt.date] = set()
    for row in rows:
        spend += float(row.get("spend") or 0.0)
        contribution_margin += float(row.get("contribution_margin") or 0.0)
        day = row.get("date")
        if isinstance(day, str):
            day = dt.date.fromisoformat(day)
        if isinstance(day, dt.date):
            days.add(day)
    return ArmTotals(spend=spend, contribution_margin=contribution_margin, days=len(days))


def _controls(
    source: PerformanceSource,
    campaign_id: str,
    start: dt.date,
    end: dt.date,
    control_campaign_ids: Sequence[str] | None,
) -> ArmTotals:
    if control_campaign_ids is None:
        control_campaign_ids = [c for c in source.campaign_ids() if c != campaign_id]
    rows: list[dict] = []
    for cid in control_campaign_ids:
        rows.extend(source.daily_metrics(cid, start, end))
    return _totals(rows)


def _safe_div(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def _round(value: float | None, places: int = 6) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, places)


# ---------------------------------------------------------------------------
# The evaluator
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Evaluation:
    row: dict
    verdict: str
    lift_estimate: float | None

    def as_dict(self) -> dict:
        return dict(self.row)


def windows(
    applied_at: dt.date,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> dict[str, dt.date]:
    """The two scoring windows, sharing the boundary day.

    Post window starts ON the day the change is applied (a daily budget change
    takes effect for that day's delivery) and runs ``window_days`` days.
    Pre window is the immediately preceding ``window_days`` days.
    """
    if window_days < 1:
        raise ValueError("window_days must be >= 1")
    post_start = applied_at
    post_end = applied_at + dt.timedelta(days=window_days - 1)
    pre_end = applied_at - dt.timedelta(days=1)
    pre_start = pre_end - dt.timedelta(days=window_days - 1)
    return {"pre_start": pre_start, "pre_end": pre_end, "post_start": post_start, "post_end": post_end}


def evaluate(
    decision: Mapping,
    source: PerformanceSource,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
    control_campaign_ids: Sequence[str] | None = None,
    min_arm_spend: float = DEFAULT_MIN_ARM_SPEND,
    min_coverage: float = DEFAULT_MIN_COVERAGE,
    min_effect: float = DEFAULT_MIN_EFFECT,
    evaluated_at: dt.datetime | None = None,
    shadow: bool = False,
) -> Evaluation:
    """Score one decision. Pure: no writes, no clock beyond ``evaluated_at``."""
    campaign_id = str(decision["campaign_id"])
    applied_at = decision.get("applied_at") or decision.get("as_of")
    if isinstance(applied_at, str):
        applied_at = dt.date.fromisoformat(applied_at[:10])
    if not isinstance(applied_at, dt.date):
        raise ValueError(f"decision {decision.get('decision_id')!r} has no applied_at date")

    w = windows(applied_at, window_days)
    pre_rows = source.daily_metrics(campaign_id, w["pre_start"], w["pre_end"])
    post_rows = source.daily_metrics(campaign_id, w["post_start"], w["post_end"])
    pre = _totals(pre_rows)
    post = _totals(post_rows)
    ctrl_pre = _controls(source, campaign_id, w["pre_start"], w["pre_end"], control_campaign_ids)
    ctrl_post = _controls(source, campaign_id, w["post_start"], w["post_end"], control_campaign_ids)

    control_used = bool(ctrl_pre.mpd and ctrl_post.mpd)
    campaign_change = _safe_div(post.mpd, pre.mpd)
    control_change = _safe_div(ctrl_post.mpd, ctrl_pre.mpd) if control_used else None

    if control_used and campaign_change is not None and control_change:
        lift = campaign_change / control_change - 1.0
    elif campaign_change is not None:
        # No usable control: the naive change is the only estimate available, and
        # it is labelled by control_used=False in the row.
        lift = campaign_change - 1.0
    else:
        lift = None

    lift_naive = (campaign_change - 1.0) if campaign_change is not None else None
    lift_abs = (post.mpd - pre.mpd) if (post.mpd is not None and pre.mpd is not None) else None

    counterfactual_mpd = None
    incremental_contribution_margin = None
    if pre.mpd is not None and control_used and control_change is not None:
        counterfactual_mpd = pre.mpd * control_change
    elif pre.mpd is not None:
        counterfactual_mpd = pre.mpd
    if counterfactual_mpd is not None and post.mpd is not None:
        incremental_contribution_margin = post.spend * (post.mpd - counterfactual_mpd)

    required_days = max(1, int(math.ceil(window_days * min_coverage)))
    sufficient = (
        pre.spend >= min_arm_spend
        and post.spend >= min_arm_spend
        and pre.days >= required_days
        and post.days >= required_days
        and lift is not None
    )

    if not sufficient:
        verdict = "insufficient"
    elif lift is not None and lift >= min_effect:
        verdict = "win"
    elif lift is not None and lift <= -min_effect:
        verdict = "loss"
    else:
        verdict = "flat"

    stamp = evaluated_at or dt.datetime.now(dt.timezone.utc)

    row = {
        "decision_id": str(decision["decision_id"]),
        "campaign_id": campaign_id,
        "action": str(decision.get("action") or "budget"),
        "metric": METRIC,
        "window_days": window_days,
        "applied_at": applied_at.isoformat(),
        "pre_start": w["pre_start"].isoformat(),
        "pre_end": w["pre_end"].isoformat(),
        "post_start": w["post_start"].isoformat(),
        "post_end": w["post_end"].isoformat(),
        "pre_days": pre.days,
        "post_days": post.days,
        "pre_spend": _round(pre.spend),
        "pre_contribution_margin": _round(pre.contribution_margin),
        "pre_mpd": _round(pre.mpd),
        "post_spend": _round(post.spend),
        "post_contribution_margin": _round(post.contribution_margin),
        "post_mpd": _round(post.mpd),
        "control_used": control_used,
        "control_pre_spend": _round(ctrl_pre.spend),
        "control_pre_contribution_margin": _round(ctrl_pre.contribution_margin),
        "control_pre_mpd": _round(ctrl_pre.mpd),
        "control_post_spend": _round(ctrl_post.spend),
        "control_post_contribution_margin": _round(ctrl_post.contribution_margin),
        "control_post_mpd": _round(ctrl_post.mpd),
        "counterfactual_mpd": _round(counterfactual_mpd),
        "lift_estimate": _round(lift),
        "lift_naive": _round(lift_naive),
        "lift_abs": _round(lift_abs),
        "incremental_contribution_margin": _round(incremental_contribution_margin, 2),
        "sufficient_data": sufficient,
        "verdict": verdict,
        "shadow": bool(shadow),
        "evaluated_at": stamp.isoformat(),
        "evaluator_version": EVALUATOR_VERSION,
        # Not applicable to a measured row; present so the row matches the table.
        "would_be_budget": None,
        "projected_lift": None,
        "projected_mpd_delta": None,
    }
    missing = [c for c in OUTCOME_COLUMNS if c not in row]
    if missing:  # pragma: no cover - structural guard, not a data path
        raise AssertionError(f"outcome row missing columns: {missing}")
    return Evaluation(row=row, verdict=verdict, lift_estimate=lift)


def pending_row(
    decision: Mapping,
    *,
    applied_at: dt.date,
    would_be_budget: float | None,
    shadow: bool = True,
    evaluated_at: dt.datetime | None = None,
    source: PerformanceSource | None = None,
    window_days: int = DEFAULT_WINDOW_DAYS,
    current_value: float | None = None,
    projected_lift: float | None = None,
    projected_mpd_delta: float | None = None,
) -> dict:
    """Build the ``decision_outcomes`` row for a change that did NOT land.

    A shadow change never happened, so there is no "after" window: the row is
    written with ``verdict='pending_post_window'`` and ``sufficient_data=False``
    so it can never be counted as measured evidence by the promotion gate.

    What shadow CAN measure honestly is the starting point — the campaign's
    contribution_margin per dollar over the pre-window — so when a ``source`` is supplied
    those columns are filled. The lift itself stays null; the optimizer's own
    projection is passed through under ``projected_lift`` and labelled as such.

    Args:
        decision: The decision row (needs ``decision_id``, ``campaign_id``).
        applied_at: The date the change would have taken effect.
        would_be_budget: The dollar value that would have been written.
        shadow: Always True for this row shape; kept explicit for the schema.
        evaluated_at: Timestamp override for reproducibility.
        source: Optional performance source for the pre-window baseline.
        window_days: The scoring window (default 28).
        current_value: The budget before the change, for the audit trail.
        projected_lift: The optimizer's expected lift, untouched.
        projected_mpd_delta: The optimizer's expected contribution_margin-per-dollar delta.

    Returns:
        A row containing every ``OUTCOME_COLUMNS`` key.
    """
    campaign_id = str(decision["campaign_id"])
    w = windows(applied_at, window_days)
    stamp = (evaluated_at or dt.datetime.now(dt.timezone.utc)).isoformat()

    pre_arm = None
    ctrl_pre = None
    if source is not None:
        pre_arm = _totals(source.daily_metrics(campaign_id, w["pre_start"], w["pre_end"]))
        control_ids = [c for c in source.campaign_ids() if c != campaign_id]
        ctrl_rows: list[dict] = []
        for cid in control_ids:
            ctrl_rows.extend(source.daily_metrics(cid, w["pre_start"], w["pre_end"]))
        ctrl_pre = _totals(ctrl_rows)

    row = {
        "decision_id": str(decision["decision_id"]),
        "campaign_id": campaign_id,
        "action": str(decision.get("action") or "budget"),
        "metric": METRIC,
        "window_days": window_days,
        "applied_at": applied_at.isoformat(),
        "pre_start": w["pre_start"].isoformat(),
        "pre_end": w["pre_end"].isoformat(),
        "post_start": w["post_start"].isoformat(),
        "post_end": w["post_end"].isoformat(),
        "pre_days": pre_arm.days if pre_arm else 0,
        "post_days": 0,
        "pre_spend": _round(pre_arm.spend) if pre_arm else None,
        "pre_contribution_margin": _round(pre_arm.contribution_margin) if pre_arm else None,
        "pre_mpd": _round(pre_arm.mpd) if pre_arm else None,
        "post_spend": None,
        "post_contribution_margin": None,
        "post_mpd": None,
        "control_used": False,
        "control_pre_spend": _round(ctrl_pre.spend) if ctrl_pre else None,
        "control_pre_contribution_margin": _round(ctrl_pre.contribution_margin) if ctrl_pre else None,
        "control_pre_mpd": _round(ctrl_pre.mpd) if ctrl_pre else None,
        "control_post_spend": None,
        "control_post_contribution_margin": None,
        "control_post_mpd": None,
        "counterfactual_mpd": _round(pre_arm.mpd) if pre_arm else None,
        "lift_estimate": None,
        "lift_naive": None,
        "lift_abs": None,
        "incremental_contribution_margin": None,
        "sufficient_data": False,
        "verdict": "pending_post_window",
        "shadow": bool(shadow),
        "evaluated_at": stamp,
        "evaluator_version": EVALUATOR_VERSION,
        "would_be_budget": None if would_be_budget is None else round(float(would_be_budget), 2),
        "projected_lift": projected_lift,
        "projected_mpd_delta": projected_mpd_delta,
    }
    missing = [c for c in OUTCOME_COLUMNS if c not in row]
    if missing:  # pragma: no cover - structural guard
        raise AssertionError(f"pending outcome row missing columns: {missing}")
    return row


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


class OutcomeWriter(Protocol):
    def write(self, rows: Sequence[Mapping]) -> None: ...


@dataclass
class InMemoryOutcomeWriter:
    """Test / dry-run sink."""

    rows: list[dict] = field(default_factory=list)

    def write(self, rows: Sequence[Mapping]) -> None:
        self.rows.extend(dict(r) for r in rows)


class BigQueryOutcomeWriter:
    """Append rows to ``darpa.decision_outcomes``.

    Append (not merge) is deliberate: the same decision scored at two different
    windows is two legitimate observations. Callers score a decision once per
    window, and the promotion gate de-duplicates on
    (decision_id, window_days) taking the latest.
    """

    def __init__(self, project: str = "darpa-pipeline", dataset: str = "darpa", table: str = OUTCOMES_TABLE):
        self.table = f"{project}.{dataset}.{table}"
        self._client = None

    def _bq(self):
        if self._client is None:
            from google.cloud import bigquery  # imported lazily: tests never get here

            self._client = bigquery.Client(project=self.table.split(".")[0])
        return self._client

    def write(self, rows: Sequence[Mapping]) -> None:
        if not rows:
            return
        errors = self._bq().insert_rows_json(self.table, [dict(r) for r in rows])
        if errors:
            raise RuntimeError(f"decision_outcomes insert failed: {errors}")


# ---------------------------------------------------------------------------
# Promotion gate: shadow -> live
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PromotionState:
    ready: bool
    measured: int
    wins: int
    losses: int
    flats: int
    insufficient: int
    win_rate: float | None
    median_lift: float | None
    total_incremental_contribution_margin: float
    reasons: tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "ready": self.ready,
            "measured": self.measured,
            "wins": self.wins,
            "losses": self.losses,
            "flats": self.flats,
            "insufficient": self.insufficient,
            "win_rate": self.win_rate,
            "median_lift": self.median_lift,
            "total_incremental_contribution_margin": self.total_incremental_contribution_margin,
            "reasons": list(self.reasons),
        }


def promotion_ready(
    outcomes: Iterable[Mapping],
    *,
    min_decisions: int = PROMOTION_MIN_DECISIONS,
    min_win_rate: float = PROMOTION_MIN_WIN_RATE,
    min_median_lift: float = PROMOTION_MIN_MEDIAN_LIFT,
    min_incremental_contribution_margin: float = PROMOTION_MIN_INCREMENTAL_CONTRIBUTION_MARGIN,
) -> PromotionState:
    """Decide whether the evidence supports flipping shadow -> live.

    Only MEASURED rows count: ``shadow=True`` rows and ``sufficient_data=False``
    rows are excluded. If the same (decision_id, window_days) appears twice, the
    latest ``evaluated_at`` wins (re-scoring supersedes).
    """
    latest: dict[tuple[str, int], Mapping] = {}
    for row in outcomes:
        key = (str(row.get("decision_id")), int(row.get("window_days") or 0))
        prev = latest.get(key)
        if prev is None or str(row.get("evaluated_at") or "") >= str(prev.get("evaluated_at") or ""):
            latest[key] = row

    measured_rows = [r for r in latest.values() if not r.get("shadow")]
    insufficient = sum(1 for r in measured_rows if not r.get("sufficient_data"))
    measured = [r for r in measured_rows if r.get("sufficient_data")]
    verdicts = [str(r.get("verdict")) for r in measured]
    wins = verdicts.count("win")
    losses = verdicts.count("loss")
    flats = verdicts.count("flat")
    lifts = [float(r["lift_estimate"]) for r in measured if r.get("lift_estimate") is not None]
    contribution_margin = sum(float(r.get("incremental_contribution_margin") or 0.0) for r in measured)

    reasons: list[str] = []
    if len(measured) < min_decisions:
        reasons.append(f"{len(measured)} measured decisions < required {min_decisions}")
    win_rate = (wins / len(measured)) if measured else None
    if win_rate is None or win_rate < min_win_rate:
        reasons.append(f"win rate {win_rate} < required {min_win_rate}")
    median_lift = statistics.median(lifts) if lifts else None
    if median_lift is None or median_lift <= min_median_lift:
        reasons.append(f"median lift {median_lift} <= required {min_median_lift}")
    if contribution_margin <= min_incremental_contribution_margin:
        reasons.append(f"incremental contribution_margin {contribution_margin:.2f} <= required {min_incremental_contribution_margin}")

    return PromotionState(
        ready=not reasons,
        measured=len(measured),
        wins=wins,
        losses=losses,
        flats=flats,
        insufficient=insufficient,
        win_rate=win_rate,
        median_lift=median_lift,
        total_incremental_contribution_margin=round(contribution_margin, 2),
        reasons=tuple(reasons),
    )


def read_outcomes(project: str = "darpa-pipeline", dataset: str = "darpa") -> list[dict]:
    """Read every outcome row (the promotion gate's input). Lazy BQ import."""
    from google.cloud import bigquery  # lazy: never imported by the offline tests

    client = bigquery.Client(project=project)
    query = f"SELECT * FROM `{project}.{dataset}.{OUTCOMES_TABLE}`"
    return [dict(row) for row in client.query(query).result()]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _source_from_bq(project: str = "darpa-pipeline", dataset: str = "darpa") -> PerformanceSource:
    """BigQuery-backed source over ``daily_contribution_margin`` / ``daily_google_ads``."""

    class _BQSource:
        def __init__(self) -> None:
            from google.cloud import bigquery  # lazy

            self._client = bigquery.Client(project=project)
            self._ids: list[str] | None = None

        def daily_metrics(self, campaign_id: str, start: dt.date, end: dt.date) -> list[dict]:
            from google.cloud import bigquery  # lazy

            query = f"""
                SELECT g.date AS date,
                       SUM(g.spend) AS spend,
                       COALESCE(SUM(m.contribution_margin), 0) AS contribution_margin
                  FROM `{project}.{dataset}.daily_google_ads` g
                  LEFT JOIN `{project}.{dataset}.daily_contribution_margin` m
                         ON m.date = g.date
                       AND m.brand_id = (
                             SELECT brand_id FROM `{project}.{dataset}.dim_campaign`
                              WHERE CAST(campaign_id AS STRING) = @cid LIMIT 1)
                 WHERE CAST(g.campaign_id AS STRING) = @cid
                   AND g.date BETWEEN @start AND @end
                 GROUP BY g.date
            """
            job_config = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("cid", "STRING", campaign_id),
                    bigquery.ScalarQueryParameter("start", "DATE", start),
                    bigquery.ScalarQueryParameter("end", "DATE", end),
                ]
            )
            return [dict(row) for row in self._client.query(query, job_config=job_config).result()]

        def campaign_ids(self) -> list[str]:
            if self._ids is None:
                query = f"SELECT DISTINCT CAST(campaign_id AS STRING) AS campaign_id FROM `{project}.{dataset}.dim_campaign`"
                self._ids = [row["campaign_id"] for row in self._client.query(query).result()]
            return self._ids

    return _BQSource()


def _read_decision(decision_id: str, project: str = "darpa-pipeline", dataset: str = "darpa") -> dict:
    from google.cloud import bigquery

    client = bigquery.Client(project=project)
    query = f"SELECT * FROM `{project}.{dataset}.decisions` WHERE decision_id = @did LIMIT 1"
    job_config = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("did", "STRING", decision_id)]
    )
    rows = [dict(row) for row in client.query(query, job_config=job_config).result()]
    if not rows:
        raise SystemExit(f"no decision {decision_id!r} in decisions")
    return rows[0]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score landed budget decisions (contribution_margin per dollar, before vs after).")
    parser.add_argument("--decision-id", help="score one decision")
    parser.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument("--project", default="darpa-pipeline")
    parser.add_argument("--dataset", default="darpa")
    parser.add_argument("--shadow", action="store_true", help="mark the row as shadow evidence (excluded from the gate)")
    parser.add_argument("--write", action="store_true", help="write to decision_outcomes (default: print only)")
    parser.add_argument("--promotion-check", action="store_true", help="print the shadow->live gate state")
    args = parser.parse_args(argv)

    if args.promotion_check:
        state = promotion_ready(read_outcomes(args.project, args.dataset))
        print(json.dumps(state.as_dict(), indent=2))
        return 0 if state.ready else 1

    if not args.decision_id:
        parser.error("--decision-id or --promotion-check is required")

    decision = _read_decision(args.decision_id, args.project, args.dataset)
    result = evaluate(
        decision,
        _source_from_bq(args.project, args.dataset),
        window_days=args.window_days,
        shadow=args.shadow,
    )
    print(json.dumps(result.as_dict(), indent=2))
    if args.write:
        BigQueryOutcomeWriter(args.project, args.dataset).write([result.row])
        print(f"wrote 1 row to {args.project}.{args.dataset}.{OUTCOMES_TABLE}", file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

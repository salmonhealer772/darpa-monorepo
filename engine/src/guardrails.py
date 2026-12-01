"""Guardrails (§9) — the pure, offline, unit-testable half of the safety system.

Everything in this module is a pure function: no BigQuery, no Google Ads, no
clock, no environment. That is deliberate — the safety rules must be provable
by a unit test that never touches the outside world.

Two things live here:

1. **The ceilings, re-baselined against measured spend.** The old numbers
   ($100 company / $35 campaign) were never measured; they were guesses, and
   the company number was *below* the observed daily peak. The numbers below
   are derived from a query against ``darpa-pipeline.darpa.daily_google_ads``
   (the query is quoted verbatim in ``SOURCE_QUERY`` and in §9 of the system
   design doc) times an explicit multiple. ``rebaseline()`` is the only place
   a ceiling number is ever created.

2. **The clamps.** ``clamp_budget()`` and ``company_projection_ok()`` are what
   ``decide`` and ``apply`` both call, so a proposal and a write can never
   disagree about what is allowed.

3. **The cumulative (rolling 7-day) drift bound.** ``max_shift_pct`` bounds one
   move; it does not bound the sum of moves, and 1.10**7 is +95% in a week, so
   "gradual by construction" was false. ``clamp_budget()`` therefore also
   checks the proposal against every budget observed in the trailing
   ``cumulative_window_days``: for ANY two of them (proposal included) the
   ratio must stay inside ``[1 - c, 1 + c]``. Pairwise, not "drift from the
   window's opening value", so a 30% drop followed by a fast rebuild is caught
   too. ``max_rolling_spend_company_7d`` is the company-level version of the
   same idea: the maximum spend a week of these budgets could produce.

The runtime kill-switch is deliberately **not** here: it is not a number and
it is not a constant. It lives in the ``darpa.control_flags`` table and is
read at runtime by ``apply`` (§9.4). Nothing in this file can switch it off.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Dict, Mapping, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# 1. Measured baseline — the evidence behind the ceilings.
# ---------------------------------------------------------------------------
#
# Measured 2026-11-25 against production data. These are *measurements*, not
# policy: do not hand-edit them to change a ceiling. Change the multiple, or
# re-run the query and replace the measurement.
#
# Both windows are anchored to MAX(date) in the table (2026-11-24), so the
# numbers are reproducible from the warehouse rather than from "today".
#
OBSERVED_SPEND: Dict[str, float] = {
    # --- 30-day window: 2026-10-26 .. 2026-11-24 (30 days, complete) ---
    "company_daily_max_30d": 110.632152,   # busiest single day, all campaigns summed
    "company_daily_avg_30d": 83.594221,
    "campaign_daily_max_30d": 45.955797,   # campaign 12143548 "Activities and Tours"
    "campaign_daily_avg_top_30d": 24.79,   # what the old "$35" was roughly eyeballed from
    # --- 90-day window: 2026-08-27 .. 2026-11-24 (seasonal peak, for context) ---
    "company_daily_max_90d": 159.289248,
    "campaign_daily_max_90d": 78.559360,   # campaign 806052465 "Wine Tours"
    "company_daily_avg_90d": 96.882858,
}

# The multiples are the policy. 1.3x / 1.5x leave room for a normal busy day
# without leaving room for a runaway.
COMPANY_MULTIPLE: float = 1.3
CAMPAIGN_MULTIPLE: float = 1.5

# The rolling 7-day company spend ceiling, as a multiple of the MEASURED AVERAGE
# day (not the max — a max-week would not be a ceiling at all). 1.15 means a
# week may cost up to 15% more than the trailing 30-day average week; the
# per-day company ceiling still allows a single busy day up to 1.3x the max.
ROLLING_MULTIPLE: float = 1.15

# Google Ads will not accept a daily budget below ~$1.
MIN_DAILY_BUDGET_USD: float = 1.00

# The query every number above came from. Kept as a string so the doc, the
# tests and the code cannot drift apart.
SOURCE_QUERY: str = """\
-- §9 ceiling baseline, run against darpa-pipeline (dataset location: US)
-- Measured 2026-11-25. Anchored to MAX(date) so it is reproducible.
WITH anchor AS (
  SELECT MAX(date) AS max_date FROM `darpa-pipeline.darpa.daily_google_ads`
),
win30 AS (
  SELECT g.*
  FROM `darpa-pipeline.darpa.daily_google_ads` g, anchor a
  WHERE g.date BETWEEN DATE_SUB(a.max_date, INTERVAL 29 DAY) AND a.max_date
),
win90 AS (
  SELECT g.*
  FROM `darpa-pipeline.darpa.daily_google_ads` g, anchor a
  WHERE g.date BETWEEN DATE_SUB(a.max_date, INTERVAL 89 DAY) AND a.max_date
),
company30 AS (SELECT date, SUM(spend) AS spend FROM win30 GROUP BY date),
company90 AS (SELECT date, SUM(spend) AS spend FROM win90 GROUP BY date)
SELECT
  (SELECT max_date FROM anchor)                        AS data_through,
  (SELECT MIN(date) FROM company30)                    AS win30_start,
  (SELECT MAX(spend) FROM company30)                   AS company_daily_max_30d,
  (SELECT AVG(spend) FROM company30)                   AS company_daily_avg_30d,
  (SELECT MAX(spend) FROM win30)                       AS campaign_daily_max_30d,
  (SELECT campaign_id FROM win30 ORDER BY spend DESC LIMIT 1)
                                                       AS campaign_daily_max_30d_id,
  (SELECT MAX(spend) FROM company90)                   AS company_daily_max_90d,
  (SELECT MAX(spend) FROM win90)                       AS campaign_daily_max_90d
FROM company30 LIMIT 1
"""


# ---------------------------------------------------------------------------
# 2. The policy object.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Policy:
    """The §9 rules, as data.

    Attributes:
        max_daily_budget_company: Ceiling on the *sum* of managed campaigns'
            daily budgets, in dollars. Not "one campaign may not exceed" —
            the sum is what is enforced (see ``company_projection_ok``).
        max_daily_budget_campaign: Ceiling on any single campaign's daily
            budget, in dollars.
        max_shift_pct: Largest move allowed in one decision, as a fraction of
            the campaign's current budget (0.10 = +/-10%).
        stop_loss_decline_pct: Halt increases when 28-day contribution_margin-per-dollar is
            more than this fraction below baseline.
        stop_loss_window_days: The baseline window for the stop-loss.
        ceiling_breach_mode: What to do when a campaign's *current* budget is
            already above a ceiling (seasonal peak, or a tightening). Only
            ``"freeze"`` is supported: block increases, never force a cut.
            A cut produced by a guardrail is itself an unsupervised spend
            change, so the guardrail does not get to make one.
        max_cumulative_shift_pct_7d: Largest cumulative drift allowed over any
            trailing ``cumulative_window_days`` window. Pairwise: any two
            budgets in the window (proposal included) must be within this
            fraction of each other. This is what makes "gradual" true in the
            aggregate, which the per-move cap alone does not.
        cumulative_window_days: Length of that trailing window, in days.
        max_rolling_spend_company_7d: Ceiling on what a week of the managed
            campaigns' daily budgets could spend (7 x the summed budgets), in
            dollars. The company-level cumulative bound.
        provenance: Where the numbers came from (measurements + multiples).
    """

    max_daily_budget_company: float
    max_daily_budget_campaign: float
    max_shift_pct: float
    stop_loss_decline_pct: float
    stop_loss_window_days: int
    ceiling_breach_mode: str
    provenance: Mapping[str, object]
    # Appended with defaults so any positional construction keeps working.
    max_cumulative_shift_pct_7d: float = 0.30
    cumulative_window_days: int = 7
    max_rolling_spend_company_7d: float = 0.0

    def as_dict(self) -> Dict[str, object]:
        """Return the policy as a plain dict (for logging and the dashboard).

        Returns:
            A dict of every field. ``provenance`` is passed through as-is.
        """
        return {
            "max_daily_budget_company": self.max_daily_budget_company,
            "max_daily_budget_campaign": self.max_daily_budget_campaign,
            "max_shift_pct": self.max_shift_pct,
            "max_cumulative_shift_pct_7d": self.max_cumulative_shift_pct_7d,
            "cumulative_window_days": self.cumulative_window_days,
            "max_rolling_spend_company_7d": self.max_rolling_spend_company_7d,
            "stop_loss_decline_pct": self.stop_loss_decline_pct,
            "stop_loss_window_days": self.stop_loss_window_days,
            "ceiling_breach_mode": self.ceiling_breach_mode,
            "provenance": dict(self.provenance),
        }


def rebaseline(
    observed: Mapping[str, float] = OBSERVED_SPEND,
    company_multiple: float = COMPANY_MULTIPLE,
    campaign_multiple: float = CAMPAIGN_MULTIPLE,
) -> Policy:
    """Derive the ceilings from measured spend.

    This is the ONLY function that may produce a ceiling number. If a test
    wants to prove the ceilings are evidence-based, it calls this with the
    recorded measurements and compares.

    Args:
        observed: Measurements keyed as in ``OBSERVED_SPEND``. Must contain
            ``company_daily_max_30d`` and ``campaign_daily_max_30d``.
        company_multiple: Ceiling as a multiple of the measured company daily
            maximum.
        campaign_multiple: Ceiling as a multiple of the measured busiest
            single-campaign day.

    Returns:
        A ``Policy`` whose ceilings are ``round(measured * multiple, 2)``.

    Raises:
        ValueError: If a measurement is missing or not positive, or if a
            multiple is not greater than 1 (a ceiling must sit above the
            spend it is derived from).
    """
    for key in ("company_daily_max_30d", "campaign_daily_max_30d", "company_daily_avg_30d"):
        if key not in observed:
            raise ValueError(f"missing measurement: {key}")
        if observed[key] <= 0:
            raise ValueError(f"measurement {key} must be positive")
    for name, multiple in (("company", company_multiple), ("campaign", campaign_multiple)):
        if multiple <= 1.0:
            raise ValueError(
                f"{name} multiple must be > 1.0 so the ceiling sits above observed spend"
            )

    rolling_ceiling = round(observed["company_daily_avg_30d"] * 7 * ROLLING_MULTIPLE, 2)

    return Policy(
        max_daily_budget_company=round(observed["company_daily_max_30d"] * company_multiple, 2),
        max_daily_budget_campaign=round(observed["campaign_daily_max_30d"] * campaign_multiple, 2),
        max_shift_pct=0.10,
        stop_loss_decline_pct=0.20,
        stop_loss_window_days=28,
        ceiling_breach_mode="freeze",
        provenance={
            "source_table": "darpa-pipeline.darpa.daily_google_ads",
            "source_query": SOURCE_QUERY,
            "measured_on": "2026-11-25",
            "company_baseline": observed["company_daily_max_30d"],
            "company_multiple": company_multiple,
            "campaign_baseline": observed["campaign_daily_max_30d"],
            "campaign_multiple": campaign_multiple,
            "rolling_baseline": observed["company_daily_avg_30d"],
            "rolling_multiple": ROLLING_MULTIPLE,
            "superseded": {"max_daily_budget_company": 100, "max_daily_budget_campaign": 35},
        },
        max_cumulative_shift_pct_7d=0.30,
        cumulative_window_days=7,
        max_rolling_spend_company_7d=rolling_ceiling,
    )


# The numbers the engine actually runs with. Derived, never typed.
DEFAULT_POLICY: Policy = rebaseline()


# ---------------------------------------------------------------------------
# 3. Runtime tightening (a flag may only make the rules stricter).
# ---------------------------------------------------------------------------
def apply_runtime_overrides(policy: Policy, flags: Mapping[str, str]) -> Policy:
    """Tighten ``policy`` with operator overrides read from ``control_flags``.

    An operator who wants spending to stop *now* flips ``kill_switch`` (§9.4),
    but an operator may also want to squeeze the ceilings without a redeploy.
    This applies ``max_daily_budget_company`` / ``max_daily_budget_campaign``
    rows from ``control_flags``.

    Overrides may only ever **lower** a ceiling. A typo, a stale row or a
    compromised loader therefore cannot raise the guardrail — it can only make
    the engine more conservative, which is the safe failure direction.

    Args:
        policy: The baseline policy (usually ``DEFAULT_POLICY``).
        flags: Flag name -> raw string value, as read from ``control_flags``.

    Returns:
        A ``Policy`` whose ceilings are no higher than ``policy``'s.

    Raises:
        ValueError: If an override is present but is not a usable number.
            Silently ignoring an unparseable safety override is not safe:
            it would leave the operator believing a ceiling was applied.
    """
    overrides = dict(policy.provenance.get("runtime_overrides", {}) or {})
    updates: Dict[str, float] = {}

    for flag_name, attr in (
        ("max_daily_budget_company", "max_daily_budget_company"),
        ("max_daily_budget_campaign", "max_daily_budget_campaign"),
    ):
        raw = flags.get(flag_name)
        if raw is None or str(raw).strip() == "":
            continue
        try:
            value = float(str(raw).strip())
        except ValueError as exc:
            raise ValueError(f"control_flags.{flag_name}={raw!r} is not a number") from exc
        if value <= 0:
            raise ValueError(f"control_flags.{flag_name}={raw!r} must be positive")
        baseline = getattr(policy, attr)
        tightened = min(baseline, value)
        if tightened < baseline:
            updates[attr] = tightened
            overrides[flag_name] = {"requested": value, "applied": tightened}

    if not updates:
        return policy
    new_provenance = dict(policy.provenance)
    new_provenance["runtime_overrides"] = overrides
    return replace(policy, provenance=new_provenance, **updates)


# ---------------------------------------------------------------------------
# 4. The clamps.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ClampResult:
    """What a proposed budget is allowed to become.

    Attributes:
        approved: The dollar value that may actually be written.
        reasons: Human-readable list of every rule that moved the number.
            Empty means the proposal was already legal.
        blocked: True when the proposal cannot be honoured at all (e.g. the
            value is missing or the campaign is already frozen at the ceiling
            and the proposal is an increase).
    """

    approved: float
    reasons: Tuple[str, ...]
    blocked: bool = False


def clamp_budget(
    policy: Policy,
    current_budget: float,
    proposed_budget: float,
    enforce_shift: bool = True,
    *,
    history: Sequence["BudgetObservation"] = (),
    as_of: Optional[date] = None,
    allow_increase: bool = True,
) -> ClampResult:
    """Clamp a proposed daily budget to the §9 rules.

    Order matters and is fixed: floor -> shift cap -> cumulative cap -> freeze
    -> campaign ceiling. The shift cap is computed against the *current*
    budget, never against the previous proposal, so a chain of approvals cannot
    compound; the cumulative cap is what bounds a chain across days.

    Args:
        policy: The policy in force.
        current_budget: The campaign's daily budget right now, in dollars.
        proposed_budget: What ``decide`` wants it to be, in dollars.
        enforce_shift: Whether the +/-``max_shift_pct`` cap applies. ``False``
            is used only by ``apply.revert``, which restores a value the
            campaign already had; a revert must not be capped at 10% or a bad
            40% move could never be undone. Ceilings still apply.
        history: Every budget observed for this campaign in the trailing
            window (``BudgetObservation``), oldest first. Empty is legal — a
            new campaign has no window yet — but a caller with history must
            pass ``as_of`` so the window is well defined.
        as_of: The date the decision is evaluated on. Required whenever
            ``history`` is non-empty; never defaulted to "today" so a run is
            reproducible.
        allow_increase: False when the stop-loss or the rolling spend ceiling
            forbids growing this campaign. Caps at the current value; never
            forces a cut.

    Returns:
        A ``ClampResult``. ``blocked`` is True only for a non-finite or
        negative proposal, which is a caller bug rather than a policy outcome.
    """
    reasons = []
    proposed = float(proposed_budget)

    if proposed != proposed or proposed in (float("inf"), float("-inf")):
        return ClampResult(approved=current_budget, reasons=("proposal is not a finite number",), blocked=True)
    if proposed < 0:
        return ClampResult(approved=current_budget, reasons=("proposal is negative",), blocked=True)

    approved = proposed

    if approved < MIN_DAILY_BUDGET_USD:
        approved = MIN_DAILY_BUDGET_USD
        reasons.append(f"floor {MIN_DAILY_BUDGET_USD:.2f}")

    if enforce_shift and current_budget > 0:
        low = current_budget * (1.0 - policy.max_shift_pct)
        high = current_budget * (1.0 + policy.max_shift_pct)
        if approved > high:
            approved = high
            reasons.append(f"max_shift_pct {policy.max_shift_pct:.0%} (up)")
        elif approved < low:
            approved = low
            reasons.append(f"max_shift_pct {policy.max_shift_pct:.0%} (down)")

    # Cumulative drift: no two budgets inside the trailing window may sit more
    # than max_cumulative_shift_pct_7d apart, the proposal included.
    band = cumulative_band(history, current_budget, as_of, policy)
    if band is not None:
        low_cum, high_cum = band
        if approved > high_cum:
            approved = high_cum
            reasons.append(
                f"max_cumulative_shift_pct_7d {policy.max_cumulative_shift_pct_7d:.0%} "
                f"over {policy.cumulative_window_days}d (up, ceiling {high_cum:.2f})"
            )
        elif approved < low_cum:
            approved = low_cum
            reasons.append(
                f"max_cumulative_shift_pct_7d {policy.max_cumulative_shift_pct_7d:.0%} "
                f"over {policy.cumulative_window_days}d (down, floor {low_cum:.2f})"
            )

    if not allow_increase and current_budget > 0 and approved > current_budget:
        approved = current_budget
        reasons.append("increases frozen (stop-loss or rolling spend ceiling)")

    campaign_ceiling = policy.max_daily_budget_campaign
    if approved > campaign_ceiling:
        if policy.ceiling_breach_mode == "freeze" and current_budget >= campaign_ceiling:
            # Already at/above the ceiling: hold, never force a cut.
            approved = current_budget
            reasons.append("campaign ceiling (freeze: no increase above ceiling)")
        else:
            approved = campaign_ceiling
            reasons.append(f"campaign ceiling {campaign_ceiling:.2f}")

    approved = round(max(approved, MIN_DAILY_BUDGET_USD), 2)
    return ClampResult(approved=approved, reasons=tuple(reasons))


def company_projection_ok(
    policy: Policy,
    budgets: Mapping[str, float],
    campaign_id: str,
    new_budget: float,
) -> Tuple[bool, float, float]:
    """Check the company ceiling as a *sum*, which is what it actually is.

    The old rule was a number nobody ever summed anything against. This is the
    enforcement: the projected total of every managed campaign's daily budget
    after the change must fit under the company ceiling.

    Args:
        policy: The policy in force.
        budgets: Current daily budget in dollars, keyed by campaign_id, for
            every campaign the engine manages. Must include ``campaign_id``.
        campaign_id: The campaign being changed.
        new_budget: The value about to be written for it, in dollars.

    Returns:
        ``(ok, projected_sum, over_by)``. ``over_by`` is 0.0 when ``ok``.

    Raises:
        KeyError: If ``campaign_id`` is absent from ``budgets``. A new campaign
            the engine does not know about is a data problem, not something to
            guess around.
    """
    if campaign_id not in budgets:
        raise KeyError(f"campaign {campaign_id} missing from budget snapshot")
    projected = sum(float(v) for k, v in budgets.items() if k != campaign_id) + float(new_budget)
    ceiling = policy.max_daily_budget_company
    ok = projected <= ceiling
    return ok, round(projected, 2), 0.0 if ok else round(projected - ceiling, 2)


def company_headroom(
    policy: Policy,
    budgets: Mapping[str, float],
    campaign_id: str,
) -> float:
    """Return how much bigger ``campaign_id``'s budget may get, in dollars.

    The company ceiling is a ceiling on the *sum*, so the room left for one
    campaign is the ceiling minus every other campaign's budget. When this is
    negative the account is already over the sum ceiling (seasonal peak, or a
    ceiling that was just tightened) and the freeze rule applies.

    Args:
        policy: The policy in force.
        budgets: Current daily budget in dollars keyed by campaign_id.
        campaign_id: The campaign about to change.

    Returns:
        ``max_daily_budget_company - sum(other campaigns' budgets)``, rounded
        to cents. May be negative.

    Raises:
        KeyError: If ``campaign_id`` is absent from ``budgets``.
    """
    if campaign_id not in budgets:
        raise KeyError(f"campaign {campaign_id} missing from budget snapshot")
    others = sum(float(v) for k, v in budgets.items() if k != campaign_id)
    return round(policy.max_daily_budget_company - others, 2)


def company_sum_at_ceiling(policy: Policy, budgets: Mapping[str, float]) -> bool:
    """Return True when the managed spend is already at or over the ceiling.

    Used for the freeze rule: in this state, increases are refused but
    existing budgets are left alone.

    Args:
        policy: The policy in force.
        budgets: Current daily budget in dollars keyed by campaign_id.

    Returns:
        True when the summed budgets are at or above the company ceiling.
    """
    return sum(float(v) for v in budgets.values()) >= policy.max_daily_budget_company


def stop_loss_triggered(
    policy: Policy,
    contribution_margin_per_dollar_now: float,
    contribution_margin_per_dollar_baseline: float,
) -> bool:
    """Decide whether the stop-loss blocks further increases.

    Args:
        policy: The policy in force.
        contribution_margin_per_dollar_now: Trailing ``stop_loss_window_days`` contribution_margin per
            dollar of spend.
        contribution_margin_per_dollar_baseline: The same metric over the baseline period.

    Returns:
        True when contribution_margin per dollar has fallen more than
        ``stop_loss_decline_pct`` below baseline — increases must stop.
    """
    if contribution_margin_per_dollar_baseline <= 0:
        return True  # no baseline = no evidence = do not spend more
    decline = 1.0 - (contribution_margin_per_dollar_now / contribution_margin_per_dollar_baseline)
    return decline > policy.stop_loss_decline_pct


# ---------------------------------------------------------------------------
# 5. The cumulative (rolling) bounds — §9.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BudgetObservation:
    """One historical campaign budget: the value live on ``day``.

    Attributes:
        day: The date the budget was in force.
        budget: The daily budget in dollars.
    """

    day: date
    budget: float


def window_observations(
    history: Sequence[BudgetObservation],
    as_of: date,
    window_days: int,
) -> list:
    """Return the observations inside the trailing window, inclusive of ``as_of``.

    Args:
        history: Every observation known, oldest first.
        as_of: Last day of the window.
        window_days: Window length in days (7 = the trailing week, today
            included).

    Returns:
        The observations whose ``day`` lies in ``[as_of - (window_days - 1), as_of]``.

    Raises:
        ValueError: If ``window_days`` is less than 1.
    """
    if window_days < 1:
        raise ValueError("window_days must be >= 1")
    start = as_of - timedelta(days=window_days - 1)
    return [o for o in history if start <= o.day <= as_of]


def cumulative_band(
    history: Sequence[BudgetObservation],
    current_budget: float,
    as_of: Optional[date],
    policy: Policy,
) -> Optional[Tuple[float, float]]:
    """Return the allowed range implied by the rolling window, or None.

    The rule is pairwise: every budget observed in the window — the proposal
    included — must be within ``max_cumulative_shift_pct_7d`` of every other.
    For a proposal ``p`` and observations ``O`` that is
    ``p >= max(O) * (1 - c)`` and ``p <= min(O) * (1 + c)``.

    Pairwise rather than "drift from the window's opening value" on purpose: an
    anchor rule permits a 30% drop followed by a 45% rebound inside one window,
    which is not a 30% window.

    Args:
        history: Observations for this campaign.
        current_budget: The live budget (always part of the window).
        as_of: The evaluation date. Required when ``history`` is non-empty.
        policy: The policy in force.

    Returns:
        ``(floor, ceiling)`` or ``None`` when there is nothing to bound
        against yet (a campaign with no prior history).

    Raises:
        ValueError: If history is non-empty but ``as_of`` is missing — the
            window would be undefined, and silently skipping the rule is not
            an option.
    """
    if not history:
        return None
    if as_of is None:
        raise ValueError("as_of is required when budget history is supplied")
    observed = [o.budget for o in window_observations(history, as_of, policy.cumulative_window_days)]
    observed.append(float(current_budget))
    observed = [b for b in observed if b > 0]
    if len(observed) < 2:
        return None
    c = policy.max_cumulative_shift_pct_7d
    return max(observed) * (1.0 - c), min(observed) * (1.0 + c)


def rolling_spend_triggered(policy: Policy, realized_spend_7d: Optional[float]) -> bool:
    """True when the company already spent past the rolling ceiling this week.

    Args:
        policy: The policy in force.
        realized_spend_7d: Actual Google Ads spend over the trailing 7 days,
            or None when it cannot be read. Unknown is treated as *not*
            triggered here (the caller decides); the company sum ceiling and
            the per-day ceilings still apply either way.

    Returns:
        True when realized spend is at or above
        ``max_rolling_spend_company_7d`` — in that state no increase is
        allowed, only cuts.
    """
    if realized_spend_7d is None:
        return False
    return float(realized_spend_7d) >= policy.max_rolling_spend_company_7d

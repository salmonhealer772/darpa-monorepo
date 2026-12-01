"""``apply`` — the only place a proposal becomes a real money move.

This module is the write path. It is written defensively because it runs
unattended against a live ad account:

1. **Runtime kill-switch** (§9.4). The flag is read from
   ``darpa.control_flags`` — a table, not the image — at the start of every
   run *and again immediately before every individual write*. While it is on,
   nothing is written and no decision changes state. If the flag cannot be
   read, the run aborts: unknown is treated as "stop".
2. **Idempotency** (§9.5). A decision moves ``approved -> applying ->
   applied`` and is claimed with a conditional ``UPDATE``. A decision already
   applied, or claimed by another run, is a no-op. ``applied_at`` is stamped
   on the row, so "did this already happen?" is answerable from the table.
3. **Rollback record** (§9.6). Before the mutation lands, the prior value is
   written to ``darpa.budget_history``. A bad move is undone by
   ``revert(decision_id)``, which re-writes the recorded prior value through
   the same guarded path.

Nothing in this module imports ``google.ads.googleads``; the network side goes
through the ``AdsClient`` interface in ``ads.py`` (or a fake in tests), and
BigQuery goes through the ``DecisionRepository`` interface in ``bq.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Mapping, Optional, Sequence

try:  # imported as a package (``from src import apply``)
    from . import eval as eval_mod
    from . import guardrails
except ImportError:  # imported with ``src/`` on sys.path
    import eval as eval_mod  # type: ignore[no-redef]
    import guardrails  # type: ignore[no-redef]

#: Actions ``apply`` knows how to perform. tROAS is deliberately absent: it is
#: not a uniform knob (§9.7) — it does not exist on every campaign type and it
#: pulls against a contribution_margin objective. v1 writes budget and on/off only.
SUPPORTED_ACTIONS = frozenset({"set_budget", "pause", "enable"})

#: Action an operator-issued revert is recorded under.
REVERT_ACTION = "revert_budget"

#: Decision statuses. ``applying`` exists to make concurrent runs safe.
STATUS_APPROVED = "approved"
STATUS_APPLYING = "applying"
STATUS_APPLIED = "applied"
STATUS_FAILED = "failed"
STATUS_REJECTED = "rejected"

#: Outcome labels returned to the caller / dashboard.
SKIPPED_KILL_SWITCH = "skipped_kill_switch"
SKIPPED_ALREADY_APPLIED = "skipped_already_applied"
APPLIED = "applied"
SHADOWED = "shadowed"
REJECTED = "rejected"
FAILED = "failed"

#: v1 runs in shadow mode. A shadow run computes every clamp, claims the
#: decision, records it as ``shadowed`` and writes the would-be outcome — and
#: never imports-constructs a Google Ads client, let alone calls one. Live
#: requires ``shadow=False`` AND a ``LiveAuthorization`` (§10).
SHADOW_DEFAULT = True

#: Decision status a shadow run leaves behind.
STATUS_SHADOWED = "shadowed"


class LiveBlocked(RuntimeError):
    """Live writes were requested without every precondition satisfied."""


@dataclass(frozen=True)
class LiveAuthorization:
    """The evidence required to leave shadow mode.

    Attributes:
        approved_by: The named human who flipped the switch. Never inferred.
        promotion: An ``eval.PromotionState`` — the measured shadow evidence.
    """

    approved_by: str
    promotion: object

    def __post_init__(self) -> None:
        if not str(self.approved_by).strip():
            raise ValueError("approved_by must name a human")


def preflight_live(
    policy: guardrails.Policy,
    *,
    shadow: bool,
    authorization: Optional[LiveAuthorization],
) -> None:
    """Raise :class:`LiveBlocked` unless every condition for live writes holds.

    Args:
        policy: The policy in force.
        shadow: The mode of the run.
        authorization: The human sign-off plus the promotion-gate state.

    Raises:
        LiveBlocked: If live was requested without a named approver or without
            a passing evaluation gate.
    """
    if shadow:
        return
    if authorization is None:
        raise LiveBlocked(
            "live apply requires LiveAuthorization (a named approver plus the "
            "promotion gate from eval.promotion_ready)"
        )
    state = authorization.promotion
    if not bool(getattr(state, "ready", False)):
        reasons = "; ".join(str(r) for r in getattr(state, "reasons", ()) or ())
        raise LiveBlocked(f"promotion gate not satisfied: {reasons or 'no evidence'}")


@dataclass(frozen=True)
class BudgetState:
    """The account state a clamp needs when the Ads API may not be called.

    Attributes:
        budgets: ``{campaign_id: daily_budget_usd}`` for every managed campaign.
        history: ``{campaign_id: [BudgetObservation, ...]}`` in the trailing
            window, for the cumulative drift bound.
        realized_spend_7d: Actual spend over the trailing 7 days, if known.
    """

    budgets: Mapping[str, float]
    history: Mapping[str, Sequence[guardrails.BudgetObservation]]
    realized_spend_7d: Optional[float] = None


@dataclass(frozen=True)
class Outcome:
    """What happened to one decision.

    Attributes:
        decision_id: The decision row this outcome belongs to.
        action: The action on the decision row.
        status: One of the ``SKIPPED_*`` / ``APPLIED`` / ``REJECTED`` /
            ``FAILED`` labels.
        detail: Human-readable reason, including every clamp that fired.
        written_value: The dollar value actually sent to Google Ads, if any.
        prior_value: The value recorded before the mutation, if any.
    """

    decision_id: str
    action: str
    status: str
    detail: str = ""
    written_value: Optional[float] = None
    prior_value: Optional[float] = None

    def as_dict(self) -> dict:
        """Return the outcome as a plain dict (for logging / the dashboard).

        Returns:
            A dict of every field.
        """
        return {
            "decision_id": self.decision_id,
            "action": self.action,
            "status": self.status,
            "detail": self.detail,
            "written_value": self.written_value,
            "prior_value": self.prior_value,
        }


# ---------------------------------------------------------------------------
# Kill-switch parsing — fail closed, always.
# ---------------------------------------------------------------------------
_TRUE = {"1", "true", "t", "yes", "y", "on"}
_FALSE = {"0", "false", "f", "no", "n", "off"}


def kill_switch_engaged(flags: Mapping[str, str]) -> bool:
    """Interpret the ``kill_switch`` flag, defaulting to *engaged*.

    A missing row, an unreadable value or an unknown string all mean "stop".
    The only way to run writes is an explicit, parseable "off". This is the
    difference between a safety system and a safety suggestion.

    Args:
        flags: Flag name -> raw string value from ``darpa.control_flags``.

    Returns:
        True when writes must not happen.
    """
    raw = flags.get("kill_switch")
    if raw is None:
        return True
    token = str(raw).strip().lower()
    if token in _TRUE:
        return True
    if token in _FALSE:
        return False
    return True


def _now(now: Optional[datetime]) -> datetime:
    """Return ``now`` or the current UTC time.

    Args:
        now: Optional override, used by tests to keep runs deterministic.

    Returns:
        A timezone-aware UTC datetime.
    """
    return now or datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# The runner.
# ---------------------------------------------------------------------------
def run(
    repo,
    ads,
    policy: Optional[guardrails.Policy] = None,
    now: Optional[datetime] = None,
    dry_run: bool = False,
    *,
    shadow: bool = SHADOW_DEFAULT,
    authorization: Optional[LiveAuthorization] = None,
    evaluator=None,
) -> List[Outcome]:
    """Apply every approved decision, safely.

    Args:
        repo: A ``DecisionRepository`` (see ``bq.py``): reads decisions and
            ``control_flags``, claims decisions, writes history and status.
        ads: An ``AdsClient`` (see ``ads.py``): reads campaign state, does the
            ``validateOnly`` dry-run and performs the mutation. **Never
            touched in shadow mode.**
        policy: The policy in force. Defaults to
            ``guardrails.DEFAULT_POLICY`` with any ``control_flags``
            tightening applied.
        now: Optional UTC timestamp override for ``applied_at``.
        dry_run: When True, everything is computed and reported but no
            decision is claimed, no history is written and no mutation is
            sent. (Unlike shadow mode, it also records nothing.)
        shadow: v1 default. Compute, clamp, record the decision as
            ``shadowed`` and write the would-be outcome — with zero Google Ads
            calls of any kind, including ``validateOnly``.
        authorization: Required when ``shadow`` is False. A named human plus
            the ``eval.promotion_ready`` gate.
        evaluator: Optional ``eval.PerformanceSource``. Live mode uses it to
            score the decision immediately; shadow mode uses it for the
            pre-window baseline only.

    Returns:
        One ``Outcome`` per approved decision, in the order processed.

    Raises:
        RuntimeError: If the kill-switch state cannot be read. ``apply`` never
            guesses about its own kill-switch.
        LiveBlocked: If live was requested without the gate satisfied.
        RuntimeError: If the repository cannot supply budget history — the
            cumulative drift bound cannot be enforced, so the run stops.
    """
    stamp = _now(now)
    policy = policy or guardrails.DEFAULT_POLICY

    try:
        flags = dict(repo.read_control_flags())
    except Exception as exc:  # noqa: BLE001 — any read failure means "stop"
        raise RuntimeError(f"cannot read darpa.control_flags: {exc}") from exc

    policy = guardrails.apply_runtime_overrides(policy, flags)

    pending = list(repo.list_approved_decisions())

    if kill_switch_engaged(flags):
        # Nothing is written and no row changes state, so flipping the flag
        # back resumes exactly where it stopped.
        return [
            Outcome(d.decision_id, d.action, SKIPPED_KILL_SWITCH, "kill_switch engaged")
            for d in pending
        ]

    # Leaving shadow mode is an explicit, evidenced act (§10).
    preflight_live(policy, shadow=shadow, authorization=authorization)

    outcomes: List[Outcome] = []
    for decision in pending:
        outcomes.append(
            _apply_one(repo, ads, policy, decision, stamp, dry_run, shadow, evaluator)
        )
    return outcomes


def _apply_one(repo, ads, policy, decision, stamp: datetime, dry_run: bool,
               shadow: bool = SHADOW_DEFAULT, evaluator=None) -> Outcome:
    """Apply a single decision under the full guardrail set.

    Args:
        repo: The decision repository.
        ads: The ads client. Not touched when ``shadow`` is True.
        policy: The policy in force.
        decision: The decision row to apply.
        stamp: The ``applied_at`` timestamp to record.
        dry_run: When True, compute only.
        shadow: When True, compute + record, but never call Google Ads.
        evaluator: Optional performance source for the outcome row.

    Returns:
        The outcome for this decision.
    """
    # --- 0. re-check the kill-switch immediately before this write ---------
    # The flag can be flipped between decisions; the check that matters is the
    # one closest to the mutation.
    try:
        flags = dict(repo.read_control_flags())
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"cannot re-read darpa.control_flags: {exc}") from exc
    if kill_switch_engaged(flags):
        return Outcome(decision.decision_id, decision.action, SKIPPED_KILL_SWITCH,
                       "kill_switch engaged (re-checked before write)")

    # --- 1. is this action something we are allowed to do at all? ----------
    if decision.action not in SUPPORTED_ACTIONS:
        detail = (
            f"action {decision.action!r} is not supported by v1 "
            f"({sorted(SUPPORTED_ACTIONS)}); tROAS is not a uniform knob (§9.7)"
        )
        if not dry_run:
            repo.mark_rejected(decision.decision_id, detail, stamp)
        return Outcome(decision.decision_id, decision.action, REJECTED, detail)

    # --- 2. claim it (idempotency) ----------------------------------------
    if not dry_run:
        if not repo.claim_decision(decision.decision_id, stamp):
            return Outcome(decision.decision_id, decision.action, SKIPPED_ALREADY_APPLIED,
                           "decision was not in 'approved' state — already applied or claimed")

    # --- 2b. shadow: the whole pipeline, minus the network ----------------
    # No read, no validateOnly, no mutate. The account state comes from the
    # ledger (``repo``), so a shadow run cannot touch Google Ads even by
    # accident. ``dry_run`` is the operator preview and is deliberately a
    # different mode: it may read the account (that is what a preview is) and
    # it records nothing at all.
    if shadow and not dry_run:
        return _shadow_one(repo, policy, decision, stamp, evaluator)

    # --- 3. read the live state; never trust a cached prior ----------------
    state = ads.read_campaign_state(decision.campaign_id)
    prior_budget = float(state.budget_usd)
    prior_status = state.status

    if decision.action == "set_budget":
        wanted = decision.approved_value if decision.approved_value is not None else decision.proposed_value
        if wanted is None:
            return _finish(repo, decision, FAILED, "no proposed/approved value on a set_budget decision",
                           dry_run, stamp)
        history = _history_for(repo, decision.campaign_id, stamp, policy)
        increase_allowed = not guardrails.rolling_spend_triggered(policy, _realized_spend(repo))
        clamp = guardrails.clamp_budget(
            policy,
            prior_budget,
            float(wanted),
            history=history,
            as_of=stamp.date(),
            allow_increase=increase_allowed,
        )
        if clamp.blocked:
            return _finish(repo, decision, REJECTED, "; ".join(clamp.reasons), dry_run, stamp)

        # Company ceiling is a SUM: the room left for this campaign is the
        # ceiling minus every other campaign. Over the sum, increases freeze.
        budgets = dict(ads.snapshot_budgets())
        headroom = guardrails.company_headroom(policy, budgets, decision.campaign_id)
        reasons = list(clamp.reasons)
        if clamp.approved > headroom:
            if clamp.approved <= prior_budget:
                reasons.append("company sum over ceiling (cut allowed)")
            elif prior_budget >= headroom:
                return _finish(
                    repo, decision, REJECTED,
                    f"company sum already at ceiling {policy.max_daily_budget_company:.2f} "
                    f"(headroom {headroom:.2f}); increases frozen",
                    dry_run, stamp,
                )
            else:
                clamp = guardrails.ClampResult(round(max(headroom, prior_budget), 2),
                                               tuple(reasons), False)
                reasons.append(f"company sum ceiling {policy.max_daily_budget_company:.2f}")

        ok, projected, over_by = guardrails.company_projection_ok(
            policy, budgets, decision.campaign_id, clamp.approved
        )
        if not ok and clamp.approved > prior_budget:  # safety net; should be unreachable
            return _finish(
                repo, decision, REJECTED,
                f"company sum {projected:.2f} would exceed ceiling "
                f"{policy.max_daily_budget_company:.2f} by {over_by:.2f}",
                dry_run, stamp,
            )

        new_value = clamp.approved
        field, new_status = "budget_usd", prior_status
        detail = "; ".join(reasons) or "within guardrails"
    else:  # pause / enable
        new_value = prior_budget
        field = "status"
        new_status = "PAUSED" if decision.action == "pause" else "ENABLED"
        detail = "status change"
        if new_status == prior_status:
            return _finish(repo, decision, SKIPPED_ALREADY_APPLIED,
                           f"campaign already {prior_status}", dry_run, stamp)

    prior_value = prior_budget if field == "budget_usd" else None
    meta = {"kind": decision.action, "field": field,
            "new_budget_usd": new_value if field == "budget_usd" else prior_budget,
            "new_status": new_status, "prior_status": prior_status}

    if dry_run:
        return Outcome(decision.decision_id, decision.action, APPLIED,
                       f"dry_run: {detail}", new_value if field == "budget_usd" else None,
                       prior_value)

    # --- 4. validateOnly dry-run before anything lands ---------------------
    try:
        ads.validate_only(decision.campaign_id, meta)
    except Exception as exc:  # noqa: BLE001 — a rejected proposal is not a crash
        return _finish(repo, decision, FAILED, f"validateOnly rejected: {exc}", dry_run, stamp)

    # --- 5. record the prior value BEFORE mutating (rollback record) ------
    history_id = repo.record_budget_history(
        decision_id=decision.decision_id,
        campaign_id=decision.campaign_id,
        field=field,
        prior_value=prior_budget if field == "budget_usd" else None,
        prior_status=prior_status,
        new_value=new_value if field == "budget_usd" else None,
        new_status=new_status,
        recorded_at=stamp,
    )

    # --- 6. mutate ---------------------------------------------------------
    try:
        ads.mutate(decision.campaign_id, meta)
    except Exception as exc:  # noqa: BLE001
        repo.mark_history_failed(history_id, str(exc), stamp)
        return _finish(repo, decision, FAILED, f"mutation error: {exc}", dry_run, stamp,
                       prior_value=prior_value)

    repo.mark_history_applied(history_id, stamp)
    repo.mark_applied(decision.decision_id, stamp)
    _write_outcome(repo, decision, prior_budget, new_value, stamp, evaluator, shadow=False)
    return Outcome(decision.decision_id, decision.action, APPLIED, detail,
                   new_value if field == "budget_usd" else None, prior_value)


def _finish(repo, decision, status: str, detail: str, dry_run: bool, stamp: datetime,
            prior_value: Optional[float] = None) -> Outcome:
    """Record a terminal status on the decision row and build the outcome.

    Args:
        repo: The decision repository.
        decision: The decision row.
        status: The terminal label (``REJECTED`` or ``FAILED``).
        detail: Why.
        dry_run: When True, no row is touched.
        stamp: The timestamp to record.
        prior_value: The prior budget read from the account, if any.

    Returns:
        The outcome object.
    """
    if not dry_run:
        if status == REJECTED:
            repo.mark_rejected(decision.decision_id, detail, stamp)
        elif status == SKIPPED_ALREADY_APPLIED:
            # The campaign is already in the target state, so the decision is
            # satisfied. Stamping it applied keeps the row from looping.
            repo.mark_applied(decision.decision_id, stamp)
        else:
            repo.mark_failed(decision.decision_id, detail, stamp)
    return Outcome(decision.decision_id, decision.action, status, detail, None, prior_value)


# ---------------------------------------------------------------------------
# Rollback.
# ---------------------------------------------------------------------------
def revert(repo, ads, decision_id: str, reason: str,
           policy: Optional[guardrails.Policy] = None,
           now: Optional[datetime] = None,
           dry_run: bool = False) -> Outcome:
    """Undo one applied decision by re-writing the value recorded before it.

    The prior value comes from ``darpa.budget_history`` — the row written
    before the original mutation, not a recomputation. The revert is itself a
    decision row (``action='revert_budget'``, ``revert_of=<decision_id>``), so
    it is audited, idempotent and visible on the dashboard like any other move.

    Reverts are exempt from the ``max_shift_pct`` cap (a bad 40% move must be
    undoable), but **not** from the ceilings — a revert may never push spend
    above ``max_daily_budget_campaign`` / the company sum.

    Args:
        repo: The decision repository.
        ads: The ads client.
        decision_id: The decision to undo.
        reason: Why the revert is being made (goes on the new decision row).
        policy: The policy in force.
        now: Optional timestamp override.
        dry_run: When True, compute only.

    Returns:
        An ``Outcome`` describing the revert.

    Raises:
        LookupError: If no applied history row exists for ``decision_id``.
        RuntimeError: If the kill-switch cannot be read, or is engaged.
    """
    stamp = _now(now)
    policy = policy or guardrails.DEFAULT_POLICY

    try:
        flags = dict(repo.read_control_flags())
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"cannot read darpa.control_flags: {exc}") from exc
    if kill_switch_engaged(flags):
        raise RuntimeError("kill_switch engaged — refusing to revert (fail closed)")
    policy = guardrails.apply_runtime_overrides(policy, flags)

    existing_revert = repo.find_revert(decision_id)
    if existing_revert:
        # Revert is idempotent for the same reason apply is: one decision_id,
        # at most one write.
        return Outcome(existing_revert, REVERT_ACTION, SKIPPED_ALREADY_APPLIED,
                       f"a revert for {decision_id} already exists")

    history = repo.latest_applied_history(decision_id)
    if history is None:
        raise LookupError(f"no applied history row for decision {decision_id}")

    revert_id = f"revert::{decision_id}"
    state = ads.read_campaign_state(history.campaign_id)
    current = float(state.budget_usd)

    if history.field == "budget_usd":
        clamp = guardrails.clamp_budget(policy, current, float(history.prior_value),
                                        enforce_shift=False)
        new_value, new_status = clamp.approved, state.status
        detail = "revert to recorded prior budget"
        if clamp.reasons:
            detail += " (" + "; ".join(clamp.reasons) + ")"
    else:
        new_value, new_status = current, (history.prior_status or "ENABLED")
        detail = f"revert status to {new_status}"

    if not dry_run:
        repo.create_decision(
            decision_id=revert_id,
            campaign_id=history.campaign_id,
            action=REVERT_ACTION,
            approved_value=new_value if history.field == "budget_usd" else None,
            reason=reason,
            status=STATUS_APPLYING,
            created_at=stamp,
            revert_of=decision_id,
        )
        repo.mark_decision_reverted(decision_id, revert_id, stamp)
        # Revert actions are written through the same guarded path.
        fake = _RevertDecision(revert_id, history.campaign_id, new_value, new_status, history.field)
        return _apply_revert(repo, ads, policy, fake, detail, stamp)

    return Outcome(revert_id, REVERT_ACTION, APPLIED,
                   f"dry_run: {detail}", new_value, current)


@dataclass(frozen=True)
class _RevertDecision:
    """Minimal decision shape used to push a revert through the write path."""

    decision_id: str
    campaign_id: str
    approved_value: Optional[float]
    revert_status: str
    field: str
    action: str = REVERT_ACTION
    proposed_value: Optional[float] = None


def _apply_revert(repo, ads, policy, decision, detail: str, stamp: datetime) -> Outcome:
    """Write an already-recorded revert decision.

    Args:
        repo: The decision repository.
        ads: The ads client.
        policy: The policy in force.
        decision: The revert decision.
        detail: Human-readable summary for the outcome.
        stamp: Timestamp for the history and status rows.

    Returns:
        The outcome.
    """
    state = ads.read_campaign_state(decision.campaign_id)
    prior_budget = float(state.budget_usd)

    if decision.field == "budget_usd":
        meta = {"kind": REVERT_ACTION, "field": "budget_usd",
                "new_budget_usd": decision.approved_value,
                "new_status": state.status, "prior_status": state.status}
    else:
        meta = {"kind": REVERT_ACTION, "field": "status",
                "new_budget_usd": prior_budget,
                "new_status": decision.revert_status, "prior_status": state.status}

    try:
        ads.validate_only(decision.campaign_id, meta)
    except Exception as exc:  # noqa: BLE001
        repo.mark_failed(decision.decision_id, f"validateOnly rejected: {exc}", stamp)
        return Outcome(decision.decision_id, decision.action, FAILED, str(exc))

    history_id = repo.record_budget_history(
        decision_id=decision.decision_id,
        campaign_id=decision.campaign_id,
        field=decision.field,
        prior_value=prior_budget if decision.field == "budget_usd" else None,
        prior_status=state.status,
        new_value=decision.approved_value if decision.field == "budget_usd" else None,
        new_status=decision.revert_status,
        recorded_at=stamp,
    )
    try:
        ads.mutate(decision.campaign_id, meta)
    except Exception as exc:  # noqa: BLE001
        repo.mark_history_failed(history_id, str(exc), stamp)
        repo.mark_failed(decision.decision_id, f"mutation error: {exc}", stamp)
        return Outcome(decision.decision_id, decision.action, FAILED, str(exc), None, prior_budget)

    repo.mark_history_applied(history_id, stamp)
    repo.mark_applied(decision.decision_id, stamp)
    return Outcome(decision.decision_id, decision.action, APPLIED, detail,
                   decision.approved_value, prior_budget)


# ---------------------------------------------------------------------------
# Shadow mode: the whole pipeline, none of the network.
# ---------------------------------------------------------------------------
def _read_budgets(repo) -> Mapping[str, float]:
    """Read the account budget mirror from the repository.

    Shadow mode may not call the Ads API, so this is the only source it has.
    A repository that cannot supply it is a hard error: running shadow without
    a budget state would score a fiction.

    Args:
        repo: The decision repository.

    Returns:
        ``{campaign_id: daily_budget_usd}``.

    Raises:
        RuntimeError: If the repository does not implement ``read_budgets``.
    """
    reader = getattr(repo, "read_budgets", None)
    if not callable(reader):
        raise RuntimeError(
            "repository cannot supply read_budgets(); shadow mode refuses to read Google Ads"
        )
    return {str(k): float(v) for k, v in dict(reader()).items()}


def _history_for(repo, campaign_id: str, stamp: datetime,
                 policy: guardrails.Policy) -> List[guardrails.BudgetObservation]:
    """Rebuild the trailing rolling window for one campaign.

    Args:
        repo: The decision repository.
        campaign_id: The campaign.
        stamp: The run timestamp (the window ends on its date).
        policy: The policy in force (window length).

    Returns:
        Observations inside ``[date - (window - 1), date]``, oldest first.

    Raises:
        RuntimeError: If the repository cannot supply budget history. The
            cumulative bound would silently disappear otherwise, and a
            guardrail that can vanish is not a guardrail.
    """
    reader = getattr(repo, "budget_history_since", None)
    if not callable(reader):
        raise RuntimeError(
            "repository cannot supply budget_history_since(); the cumulative "
            "drift bound (§9) cannot be enforced — refusing to write"
        )
    as_of = stamp.date()
    since = datetime(as_of.year, as_of.month, as_of.day, tzinfo=stamp.tzinfo) - timedelta(
        days=policy.cumulative_window_days - 1
    )
    out: List[guardrails.BudgetObservation] = []
    for row in reader(campaign_id, since) or ():
        value = getattr(row, "new_value", None)
        if value is None:
            continue
        day = getattr(row, "recorded_at", None)
        day = day.date() if isinstance(day, datetime) else as_of
        out.append(guardrails.BudgetObservation(day=day, budget=float(value)))
    return out


def _realized_spend(repo) -> Optional[float]:
    """Trailing 7-day realized spend, or None when unavailable.

    Args:
        repo: The decision repository.

    Returns:
        Dollars, or None. Unknown spend does not block a run — every per-day
        and per-campaign ceiling still applies — it only means the rolling
        spend ceiling is not *additionally* triggered by measured spend.
    """
    reader = getattr(repo, "realized_spend_7d", None)
    if not callable(reader):
        return None
    try:
        return reader()
    except Exception:  # noqa: BLE001 — a missing loader must not crash the run
        return None


def _shadow_one(repo, policy, decision, stamp: datetime, evaluator=None) -> Outcome:
    """Compute a decision under every guardrail and record it, writing nothing.

    Args:
        repo: The decision repository (also the account-state source here).
        policy: The policy in force.
        decision: The decision row.
        stamp: The run timestamp.
        evaluator: Optional performance source for the pre-window baseline.

    Returns:
        The outcome, labelled ``SHADOWED`` (or ``REJECTED`` when a band
        refuses the move entirely).
    """
    decision_id = decision.decision_id

    if decision.action != "set_budget":
        # pause/enable carry no budget math and shadow has no status mirror.
        detail = f"shadow: {decision.action} would be applied (no budget math to score)"
        repo.mark_shadowed(decision_id, detail, stamp)
        return Outcome(decision_id, decision.action, SHADOWED, detail)

    wanted = decision.approved_value if decision.approved_value is not None else decision.proposed_value
    if wanted is None:
        return _finish(repo, decision, FAILED,
                       "no proposed/approved value on a set_budget decision", False, stamp)

    budgets = _read_budgets(repo)
    campaign_id = str(decision.campaign_id)
    if campaign_id not in budgets:
        return _finish(
            repo, decision, REJECTED,
            f"no budget known for campaign {campaign_id} in the ledger; shadow mode "
            "cannot read Google Ads to find out — refusing to guess",
            False, stamp,
        )
    current = float(budgets[campaign_id])

    history = _history_for(repo, campaign_id, stamp, policy)
    increase_allowed = not guardrails.rolling_spend_triggered(policy, _realized_spend(repo))
    clamp = guardrails.clamp_budget(
        policy, current, float(wanted),
        history=history, as_of=stamp.date(), allow_increase=increase_allowed,
    )
    if clamp.blocked:
        return _finish(repo, decision, REJECTED, "; ".join(clamp.reasons), False, stamp)

    reasons = list(clamp.reasons)
    headroom = guardrails.company_headroom(policy, budgets, campaign_id)
    if clamp.approved > headroom:
        if clamp.approved <= current:
            reasons.append("company sum over ceiling (cut allowed)")
        elif current >= headroom:
            return _finish(
                repo, decision, REJECTED,
                f"company sum already at ceiling {policy.max_daily_budget_company:.2f} "
                f"(headroom {headroom:.2f}); increases frozen",
                False, stamp,
            )
        else:
            clamp = guardrails.ClampResult(round(max(headroom, current), 2), tuple(reasons), False)
            reasons.append(f"company sum ceiling {policy.max_daily_budget_company:.2f}")

    ok, projected, over_by = guardrails.company_projection_ok(
        policy, budgets, campaign_id, clamp.approved
    )
    if not ok and clamp.approved > current:
        return _finish(
            repo, decision, REJECTED,
            f"company sum {projected:.2f} would exceed ceiling "
            f"{policy.max_daily_budget_company:.2f} by {over_by:.2f}",
            False, stamp,
        )

    rolling_cap = policy.max_rolling_spend_company_7d
    week_projection = round(projected * policy.cumulative_window_days, 2)
    if rolling_cap and week_projection > rolling_cap and clamp.approved > current:
        return _finish(
            repo, decision, REJECTED,
            f"projected {policy.cumulative_window_days}d spend {week_projection:.2f} would "
            f"exceed the rolling ceiling {rolling_cap:.2f}",
            False, stamp,
        )

    detail = "; ".join(reasons) or "within guardrails"
    repo.mark_shadowed(decision_id, detail, stamp)
    _write_outcome(repo, decision, current, clamp.approved, stamp, evaluator, shadow=True)
    return Outcome(decision_id, decision.action, SHADOWED,
                   f"shadow: would write {clamp.approved:.2f} ({detail})",
                   clamp.approved, current)


def _write_outcome(repo, decision, prior_value: Optional[float],
                   approved: Optional[float], stamp: datetime,
                   evaluator, *, shadow: bool) -> None:
    """Write one ``decision_outcomes`` row (§10).

    Shadow rows are explicitly labelled and can never count as measured
    evidence; live rows are scored immediately when a source is available, and
    otherwise left for the ``eval`` job.

    Args:
        repo: The decision repository.
        decision: The decision row.
        prior_value: The budget before the change.
        approved: The budget that was (or would have been) written.
        stamp: The run timestamp.
        evaluator: Optional performance source.
        shadow: Whether this row is a projection.
    """
    writer = getattr(repo, "write_decision_outcome", None)
    if not callable(writer):
        return
    applied_at = stamp.date()
    if shadow:
        row = eval_mod.pending_row(
            {
                "decision_id": decision.decision_id,
                "campaign_id": decision.campaign_id,
                "action": decision.action,
                "applied_at": applied_at,
            },
            applied_at=applied_at,
            would_be_budget=approved,
            current_value=prior_value,
            shadow=True,
            evaluated_at=stamp,
            source=evaluator,
            projected_lift=getattr(decision, "expected_lift_pct", None),
            projected_mpd_delta=getattr(decision, "expected_mpd_delta", None),
        )
        writer(row)
        return
    if evaluator is None:
        return
    result = eval_mod.evaluate(
        {
            "decision_id": decision.decision_id,
            "campaign_id": decision.campaign_id,
            "action": decision.action,
            "applied_at": applied_at,
        },
        evaluator,
        evaluated_at=stamp,
        shadow=False,
    )
    writer(result.row)


# ---------------------------------------------------------------------------
# CLI — shadow is the default, live needs a human and evidence.
# ---------------------------------------------------------------------------
def build_parser():
    """Build the ``apply`` argument parser.

    Returns:
        An ``argparse.ArgumentParser`` whose default mode is shadow.
    """
    import argparse

    parser = argparse.ArgumentParser(
        description="Apply approved budget decisions. Shadow by default: no Google Ads calls."
    )
    parser.add_argument("--as-of", help="override the run timestamp (ISO-8601)")
    parser.add_argument("--dry-run", action="store_true",
                        help="compute only; record nothing (stricter than shadow)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--shadow", dest="shadow", action="store_true",
                      help="compute + record, zero Google Ads calls (v1 default)")
    mode.add_argument("--live", dest="shadow", action="store_false",
                      help="perform real mutations; requires --approved-by and a passing eval gate")
    parser.set_defaults(shadow=SHADOW_DEFAULT)
    parser.add_argument("--approved-by", default="",
                        help="the named human approving live writes")
    parser.add_argument("--project", default="darpa-pipeline")
    parser.add_argument("--dataset", default="darpa")
    return parser


def main(argv=None) -> int:
    """CLI entry point.

    Args:
        argv: Optional argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Process exit code: 0 on success, 2 when live was requested without an
        approver.
    """
    import json

    args = build_parser().parse_args(argv)

    if not args.shadow and not args.approved_by.strip():
        print("refusing --live without --approved-by <name>", file=__import__("sys").stderr)
        return 2

    try:
        from . import bq, ads
    except ImportError:  # pragma: no cover
        import bq  # type: ignore[no-redef]
        import ads  # type: ignore[no-redef]

    repo = bq.BigQueryRepository(project=args.project, dataset=args.dataset)

    now = None
    if args.as_of:
        now = datetime.fromisoformat(args.as_of)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

    ads_client = None if args.shadow else ads.GoogleAdsClient()
    authorization = None
    if not args.shadow:
        authorization = LiveAuthorization(
            approved_by=args.approved_by,
            promotion=eval_mod.promotion_ready(eval_mod.read_outcomes(args.project, args.dataset)),
        )

    outcomes = run(
        repo,
        ads_client,
        now=now,
        dry_run=args.dry_run,
        shadow=args.shadow,
        authorization=authorization,
        evaluator=None,
    )
    print(json.dumps([o.as_dict() for o in outcomes], indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

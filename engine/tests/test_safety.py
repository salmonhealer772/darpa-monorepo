#!/usr/bin/env python3
"""tests/test_safety.py — proof that §9 is an actual safety system.

Four things are asserted, one per numbered requirement in §9:

(a) the ceilings are DERIVED from measured spend, and are sane;
(b) ``apply`` reads the kill-switch at RUNTIME and writes nothing while it is
    on — including when it is flipped between decisions;
(c) re-applying an already-applied ``decision_id`` is a no-op;
(d) the prior value is recorded BEFORE the mutation, so a bad move can be
    reverted.

Plus the rules that make those four meaningful: the company ceiling is
enforced as a *sum*, the 10% shift cap cannot be compounded, a revert is
exempt from the shift cap but not from the ceilings, and tROAS is refused
because it is not a uniform knob.

Run with no arguments, no network, no credentials:

    python3 -m unittest discover -s tests -v
    python3 tests/test_safety.py
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Mapping, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
sys.path.insert(0, str(SRC))

import apply as apply_mod  # noqa: E402
import eval as eval_mod  # noqa: E402
import guardrails  # noqa: E402

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)

#: These are unit tests of the WRITE path, so they run it with the shadow gate
#: explicitly open. The gate itself (and the evidence it demands) is proven in
#: ``tests/test_eval.py``; here it is stubbed so the write path can be exercised.
_LIVE = {
    "shadow": False,
    "authorization": apply_mod.LiveAuthorization(
        approved_by="unit-test",
        promotion=eval_mod.PromotionState(
            ready=True, measured=0, wins=0, losses=0, flats=0, insufficient=0,
            win_rate=None, median_lift=None, total_incremental_contribution_margin=0.0, reasons=(),
        ),
    ),
}


# ---------------------------------------------------------------------------
# Fakes — same method names/shapes as src/bq.py and src/ads.py.
# ---------------------------------------------------------------------------
@dataclass
class FakeDecision:
    """A stand-in for ``bq.Decision``."""

    decision_id: str
    campaign_id: str
    action: str
    proposed_value: Optional[float] = None
    approved_value: Optional[float] = None
    status: str = "approved"
    revert_of: Optional[str] = None
    applied_at: Optional[datetime] = None


@dataclass
class FakeHistory:
    """A stand-in for ``bq.History``."""

    history_id: str
    decision_id: str
    campaign_id: str
    field: str
    prior_value: Optional[float] = None
    prior_status: Optional[str] = None
    new_value: Optional[float] = None
    new_status: Optional[str] = None
    outcome: str = "pending"
    recorded_at: Optional[datetime] = None


@dataclass
class FakeRepo:
    """In-memory ``DecisionRepository`` that records the order of events."""

    decisions: List[FakeDecision] = field(default_factory=list)
    flags: Dict[str, str] = field(default_factory=lambda: {"kill_switch": "false"})
    flag_sequence: List[Dict[str, str]] = field(default_factory=list)
    history: List[FakeHistory] = field(default_factory=list)
    events: List[str] = field(default_factory=list)
    flag_reads: int = 0
    raise_on_flags: bool = False
    # State used by the cumulative bound and by shadow mode.
    budget_mirror: Dict[str, float] = field(default_factory=dict)
    realized_spend: Optional[float] = None
    outcomes: List[dict] = field(default_factory=list)

    # -- flags -------------------------------------------------------------
    def read_control_flags(self) -> Mapping[str, str]:
        """Return the next canned flag set, or ``flags``."""
        self.events.append("read_flags")
        self.flag_reads += 1
        if self.raise_on_flags:
            raise RuntimeError("bigquery unavailable")
        if self.flag_sequence:
            idx = min(self.flag_reads - 1, len(self.flag_sequence) - 1)
            return dict(self.flag_sequence[idx])
        return dict(self.flags)

    def set_control_flag(self, flag_name: str, flag_value: str, updated_by: str = "test",
                         note: str = "") -> None:
        """Flip a flag, as an operator would with one UPDATE/INSERT."""
        self.flags[flag_name] = flag_value
        self.events.append(f"set_flag:{flag_name}={flag_value}")

    # -- decisions ---------------------------------------------------------
    def list_approved_decisions(self) -> List[FakeDecision]:
        """Return approved decisions, oldest first."""
        self.events.append("list_approved")
        return [d for d in self.decisions if d.status == "approved"]

    def claim_decision(self, decision_id: str, claimed_at: datetime) -> bool:
        """Conditional UPDATE: only an ``approved`` row can be claimed."""
        self.events.append(f"claim:{decision_id}")
        for d in self.decisions:
            if d.decision_id == decision_id and d.status == "approved":
                d.status = "applying"
                return True
        return False

    def mark_applied(self, decision_id: str, applied_at: datetime) -> None:
        """Flip the row to ``applied`` and stamp ``applied_at``."""
        self.events.append(f"mark_applied:{decision_id}")
        for d in self.decisions:
            if d.decision_id == decision_id:
                d.status = "applied"
                d.applied_at = applied_at

    def mark_failed(self, decision_id: str, error: str, at: datetime) -> None:
        """Flip the row to ``failed``."""
        self.events.append(f"mark_failed:{decision_id}")
        for d in self.decisions:
            if d.decision_id == decision_id:
                d.status = "failed"

    def mark_rejected(self, decision_id: str, reason: str, at: datetime) -> None:
        """Flip the row to ``rejected``."""
        self.events.append(f"mark_rejected:{decision_id}")
        for d in self.decisions:
            if d.decision_id == decision_id:
                d.status = "rejected"

    def create_decision(self, decision_id: str, campaign_id: str, action: str,
                        approved_value: Optional[float], reason: str, status: str,
                        created_at: datetime, revert_of: Optional[str] = None) -> None:
        """Insert a decision row once (mirrors the ``MERGE`` in bq.py)."""
        self.events.append(f"create_decision:{decision_id}")
        if any(d.decision_id == decision_id for d in self.decisions):
            return
        self.decisions.append(FakeDecision(decision_id, campaign_id, action,
                                           None, approved_value, status, revert_of))

    def find_revert(self, decision_id: str) -> Optional[str]:
        """Return the id of an existing revert for a decision, if any."""
        self.events.append(f"find_revert:{decision_id}")
        rows = [d for d in self.decisions if d.revert_of == decision_id]
        return rows[-1].decision_id if rows else None

    def mark_decision_reverted(self, decision_id: str, revert_id: str, at: datetime) -> None:
        """Record that a decision was reverted."""
        self.events.append(f"mark_reverted:{decision_id}")

    # -- history -----------------------------------------------------------
    def record_budget_history(self, decision_id: str, campaign_id: str, field: str,
                              prior_value: Optional[float], prior_status: Optional[str],
                              new_value: Optional[float], new_status: Optional[str],
                              recorded_at: datetime) -> str:
        """Append the rollback record."""
        history_id = f"{decision_id}::h{len(self.history) + 1}"
        self.events.append(f"history:{decision_id}")
        self.history.append(FakeHistory(history_id, decision_id, campaign_id, field,
                                        prior_value, prior_status, new_value, new_status,
                                        recorded_at=recorded_at))
        return history_id

    def mark_history_applied(self, history_id: str, at: datetime) -> None:
        """Mark the history row applied."""
        self.events.append(f"history_applied:{history_id}")
        for h in self.history:
            if h.history_id == history_id:
                h.outcome = "applied"

    def mark_history_failed(self, history_id: str, error: str, at: datetime) -> None:
        """Mark the history row failed."""
        self.events.append(f"history_failed:{history_id}")
        for h in self.history:
            if h.history_id == history_id:
                h.outcome = "failed"

    def latest_applied_history(self, decision_id: str) -> Optional[FakeHistory]:
        """Return the newest applied history row for a decision."""
        rows = [h for h in self.history
                if h.decision_id == decision_id and h.outcome == "applied"]
        return rows[-1] if rows else None

    # -- state the cumulative bound and shadow mode need --------------------
    def read_budgets(self) -> Mapping[str, float]:
        """Return the budget mirror (what shadow mode is allowed to see)."""
        self.events.append("read_budgets")
        return dict(self.budget_mirror)

    def budget_history_since(self, campaign_id: str, since: datetime) -> List[FakeHistory]:
        """Return this campaign's budget changes inside the rolling window."""
        return [
            h for h in self.history
            if h.campaign_id == campaign_id
            and h.field == "budget_usd"
            and h.new_value is not None
            and (h.recorded_at is None or h.recorded_at >= since)
        ]

    def realized_spend_7d(self) -> Optional[float]:
        """Return the trailing 7-day spend the fake was given."""
        return self.realized_spend

    def mark_shadowed(self, decision_id: str, detail: str, at: datetime) -> None:
        """Flip the row to ``shadowed``."""
        self.events.append(f"mark_shadowed:{decision_id}")
        for d in self.decisions:
            if d.decision_id == decision_id:
                d.status = "shadowed"
                d.applied_at = at

    def write_decision_outcome(self, row: Mapping[str, object]) -> None:
        """Append one ``decision_outcomes`` row."""
        self.events.append(f"outcome:{row.get('decision_id')}")
        self.outcomes.append(dict(row))


@dataclass
class FakeAdsState:
    """A campaign's live state in the fake ads client."""

    budget_usd: float
    status: str = "ENABLED"


@dataclass
class FakeAds:
    """In-memory ``AdsClient`` that records every call, in order."""

    states: Dict[str, FakeAdsState] = field(default_factory=dict)
    events: List[str] = field(default_factory=list)
    mutations: List[dict] = field(default_factory=list)
    validations: List[dict] = field(default_factory=list)
    reject_validation: bool = False

    def read_campaign_state(self, campaign_id: str):
        """Return the live state for a campaign."""
        self.events.append(f"read_state:{campaign_id}")
        state = self.states[campaign_id]
        return apply_mod_state(campaign_id, state.budget_usd, state.status)

    def snapshot_budgets(self) -> Mapping[str, float]:
        """Return all budgets."""
        self.events.append("snapshot_budgets")
        return {cid: s.budget_usd for cid, s in self.states.items()}

    def validate_only(self, campaign_id: str, meta: Mapping[str, object]) -> None:
        """Record the dry-run; optionally reject it."""
        self.events.append(f"validate_only:{campaign_id}")
        if self.reject_validation:
            raise RuntimeError("validateOnly rejected the operation")
        self.validations.append({"campaign_id": campaign_id, **dict(meta)})

    def mutate(self, campaign_id: str, meta: Mapping[str, object]) -> None:
        """Record and apply the mutation."""
        self.events.append(f"mutate:{campaign_id}")
        self.mutations.append({"campaign_id": campaign_id, **dict(meta)})
        if meta["field"] == "budget_usd":
            self.states[campaign_id].budget_usd = float(meta["new_budget_usd"])
        else:
            self.states[campaign_id].status = str(meta["new_status"])


def apply_mod_state(campaign_id: str, budget_usd: float, status: str):
    """Build the ``ads.CampaignState`` the fake returns.

    Args:
        campaign_id: Campaign id.
        budget_usd: Budget in dollars.
        status: Campaign status.

    Returns:
        A ``CampaignState`` instance from ``src/ads.py`` (imported lazily so
        this test file has no Google Ads dependency).
    """
    import ads as ads_mod

    return ads_mod.CampaignState(campaign_id=campaign_id, budget_usd=budget_usd, status=status)


def make_setup(budget: float = 20.0, approved: Optional[float] = None,
               campaign_id: str = "111", others: Optional[Dict[str, float]] = None):
    """Build a one-decision world.

    Args:
        budget: The campaign's current daily budget.
        approved: The approved value on the decision (defaults to budget+10%).
        campaign_id: The campaign id.
        others: Extra campaigns, so the company sum can be exercised.

    Returns:
        ``(repo, ads, decision)``.
    """
    repo = FakeRepo()
    ads = FakeAds(states={campaign_id: FakeAdsState(budget_usd=budget)})
    ads.events = repo.events  # one ordered log across repo + ads calls
    for cid, value in (others or {}).items():
        ads.states[cid] = FakeAdsState(budget_usd=value)
    value = budget * 1.10 if approved is None else approved
    decision = FakeDecision("d1", campaign_id, "set_budget", proposed_value=value,
                            approved_value=value)
    repo.decisions.append(decision)
    return repo, ads, decision


# ---------------------------------------------------------------------------
# (a) The ceilings are derived from measured spend.
# ---------------------------------------------------------------------------
class TestCeilingsAreMeasured(unittest.TestCase):
    """Requirement (a): the ceilings come from the warehouse, not from a guess."""

    def test_ceilings_equal_measured_max_times_multiple(self) -> None:
        """Ceilings must be exactly measured-max x multiple."""
        p = guardrails.DEFAULT_POLICY
        self.assertAlmostEqual(
            p.max_daily_budget_company,
            round(guardrails.OBSERVED_SPEND["company_daily_max_30d"] * guardrails.COMPANY_MULTIPLE, 2),
            places=2,
        )
        self.assertAlmostEqual(
            p.max_daily_budget_campaign,
            round(guardrails.OBSERVED_SPEND["campaign_daily_max_30d"] * guardrails.CAMPAIGN_MULTIPLE, 2),
            places=2,
        )
        self.assertEqual(p.max_daily_budget_company, 143.82)
        self.assertEqual(p.max_daily_budget_campaign, 68.93)

    def test_ceilings_sit_above_observed_spend(self) -> None:
        """A ceiling below observed spend would cut campaigns on day one."""
        p = guardrails.DEFAULT_POLICY
        self.assertGreater(p.max_daily_budget_company,
                           guardrails.OBSERVED_SPEND["company_daily_max_30d"])
        self.assertGreater(p.max_daily_budget_campaign,
                           guardrails.OBSERVED_SPEND["campaign_daily_max_30d"])

    def test_ceilings_are_a_sane_multiple_not_a_runaway(self) -> None:
        """Sane == above observed peak, but not several times it."""
        p = guardrails.DEFAULT_POLICY
        company_ratio = p.max_daily_budget_company / guardrails.OBSERVED_SPEND["company_daily_max_30d"]
        campaign_ratio = p.max_daily_budget_campaign / guardrails.OBSERVED_SPEND["campaign_daily_max_30d"]
        for ratio in (company_ratio, campaign_ratio):
            self.assertGreaterEqual(ratio, 1.2)
            self.assertLessEqual(ratio, 2.0)

    def test_old_unmeasured_numbers_are_gone(self) -> None:
        """$100 / $35 were never measured and must not survive anywhere."""
        p = guardrails.DEFAULT_POLICY
        self.assertNotEqual(p.max_daily_budget_company, 100)
        self.assertNotEqual(p.max_daily_budget_campaign, 35)
        doc = (REPO_ROOT / "system-design-doc-v1.md").read_text()
        self.assertNotIn('"max_daily_budget_company": 100', doc)
        self.assertNotIn('"max_daily_budget_campaign": 35', doc)

    def test_provenance_carries_the_source_query(self) -> None:
        """The doc must be able to quote the query that produced the numbers."""
        prov = guardrails.DEFAULT_POLICY.provenance
        self.assertEqual(prov["source_table"], "darpa-pipeline.darpa.daily_google_ads")
        self.assertIn("daily_google_ads", prov["source_query"])
        self.assertIn("SUM(spend)", prov["source_query"])
        self.assertEqual(prov["company_multiple"], 1.3)
        self.assertEqual(prov["campaign_multiple"], 1.5)

    def test_config_file_matches_the_derived_policy(self) -> None:
        """config/guardrails.json cannot drift from the code."""
        cfg = json.loads((REPO_ROOT / "config" / "guardrails.json").read_text())
        p = guardrails.DEFAULT_POLICY
        self.assertEqual(cfg["max_daily_budget_company"], p.max_daily_budget_company)
        self.assertEqual(cfg["max_daily_budget_campaign"], p.max_daily_budget_campaign)
        self.assertEqual(cfg["max_shift_pct"], p.max_shift_pct)
        self.assertEqual(cfg["ceiling_breach_mode"], "freeze")

    def test_doc_quotes_the_same_numbers(self) -> None:
        """§9 in the doc must state the numbers the code enforces."""
        doc = (REPO_ROOT / "system-design-doc-v1.md").read_text()
        self.assertIn("143.82", doc)
        self.assertIn("68.93", doc)
        self.assertIn("110.63", doc)
        self.assertIn("45.96", doc)

    def test_rebaseline_refuses_a_multiple_at_or_below_one(self) -> None:
        """x1.0 would put the ceiling exactly on observed spend — refuse it."""
        with self.assertRaises(ValueError):
            guardrails.rebaseline(company_multiple=1.0)


# ---------------------------------------------------------------------------
# (b) The kill-switch is a runtime flag.
# ---------------------------------------------------------------------------
class TestRuntimeKillSwitch(unittest.TestCase):
    """Requirement (b): reads the flag at runtime; writes nothing while on."""

    def test_kill_switch_on_writes_nothing(self) -> None:
        """Flag true -> no mutation, no history, decision left untouched."""
        repo, ads, decision = make_setup()
        repo.flags = {"kill_switch": "true"}

        outcomes = apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(ads.mutations, [])
        self.assertEqual(ads.validations, [])
        self.assertEqual(repo.history, [])
        self.assertEqual(decision.status, "approved")
        self.assertEqual([o.status for o in outcomes], [apply_mod.SKIPPED_KILL_SWITCH])

    def test_same_code_writes_when_flag_is_off(self) -> None:
        """Nothing changes but the flag value — proving it is runtime state."""
        repo, ads, _ = make_setup()
        repo.flags = {"kill_switch": "true"}
        apply_mod.run(repo, ads, now=NOW, **_LIVE)
        self.assertEqual(ads.mutations, [])

        repo.flags = {"kill_switch": "false"}
        outcomes = apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(len(ads.mutations), 1)
        self.assertEqual(outcomes[0].status, apply_mod.APPLIED)

    def test_missing_flag_fails_closed(self) -> None:
        """No row means no operator said 'go' -> engaged."""
        self.assertTrue(apply_mod.kill_switch_engaged({}))
        self.assertTrue(apply_mod.kill_switch_engaged({"kill_switch": ""}))
        self.assertTrue(apply_mod.kill_switch_engaged({"kill_switch": "maybe"}))
        self.assertFalse(apply_mod.kill_switch_engaged({"kill_switch": "false"}))

    def test_unreadable_flag_aborts_the_run(self) -> None:
        """An unreadable control table must not be interpreted as 'off'."""
        repo, ads, _ = make_setup()
        repo.raise_on_flags = True
        with self.assertRaises(RuntimeError):
            apply_mod.run(repo, ads, now=NOW, **_LIVE)
        self.assertEqual(ads.mutations, [])

    def test_flag_is_re_read_before_every_write(self) -> None:
        """Flipping the flag mid-run stops the next write immediately."""
        repo = FakeRepo()
        ads = FakeAds(states={"111": FakeAdsState(20.0), "222": FakeAdsState(20.0)})
        repo.decisions = [
            FakeDecision("d1", "111", "set_budget", 22.0, 22.0),
            FakeDecision("d2", "222", "set_budget", 22.0, 22.0),
        ]
        # 1st read: run-level (off). 2nd read: before d1 (off). 3rd: before d2 (ON).
        repo.flag_sequence = [
            {"kill_switch": "false"},
            {"kill_switch": "false"},
            {"kill_switch": "true"},
        ]

        outcomes = apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual([m["campaign_id"] for m in ads.mutations], ["111"])
        self.assertEqual([o.status for o in outcomes],
                         [apply_mod.APPLIED, apply_mod.SKIPPED_KILL_SWITCH])
        self.assertGreaterEqual(repo.flag_reads, 3)

    def test_kill_switch_is_not_in_the_image_config(self) -> None:
        """The whole point: no build-time switch. Config must not carry it."""
        cfg = json.loads((REPO_ROOT / "config" / "guardrails.json").read_text())
        self.assertNotIn("kill_switch", cfg)

    def test_kill_switch_lives_in_a_table(self) -> None:
        """The repository exposes the flag as a row, not a constant."""
        import bq as bq_mod

        self.assertIn("control_flags", bq_mod.CONTROL_FLAGS)
        self.assertIn("kill_switch", (REPO_ROOT / "system-design-doc-v1.md").read_text())


# ---------------------------------------------------------------------------
# (c) Idempotency.
# ---------------------------------------------------------------------------
class TestIdempotency(unittest.TestCase):
    """Requirement (c): re-applying an applied decision_id is a no-op."""

    def test_second_run_does_not_reapply(self) -> None:
        """One decision, two runs -> exactly one mutation and one history row."""
        repo, ads, decision = make_setup()
        apply_mod.run(repo, ads, now=NOW, **_LIVE)
        apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(len(ads.mutations), 1)
        self.assertEqual(len(repo.history), 1)
        self.assertEqual(decision.status, "applied")
        self.assertEqual(decision.applied_at, NOW)

    def test_claimed_or_applied_decisions_cannot_be_claimed_again(self) -> None:
        """The conditional claim is the race guard, not just a status check."""
        repo, ads, _ = make_setup()
        apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertFalse(repo.claim_decision("d1", NOW))
        repo.decisions[0].status = "applying"
        self.assertFalse(repo.claim_decision("d1", NOW))

    def test_already_applied_rows_are_not_even_listed(self) -> None:
        """An applied row is filtered out before any ads call is made."""
        repo, ads, decision = make_setup()
        decision.status = "applied"

        outcomes = apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(outcomes, [])
        self.assertEqual(ads.mutations, [])
        self.assertEqual(ads.validations, [])
        self.assertNotIn("mutate:111", repo.events)

    def test_applied_at_is_persisted(self) -> None:
        """'Did this already happen?' must be answerable from the row."""
        repo, ads, decision = make_setup()
        apply_mod.run(repo, ads, now=NOW, **_LIVE)
        self.assertIsNotNone(decision.applied_at)
        self.assertEqual(decision.applied_at, NOW)

    def test_two_runs_do_not_double_write_a_status_change(self) -> None:
        """pause is idempotent too: the second run sees PAUSED and skips."""
        repo = FakeRepo()
        ads = FakeAds(states={"111": FakeAdsState(20.0, "ENABLED")})
        repo.decisions = [FakeDecision("d1", "111", "pause")]
        apply_mod.run(repo, ads, now=NOW, **_LIVE)
        ads.states["111"].status = "PAUSED"

        repo.decisions[0].status = "approved"  # pretend a duplicate row appears
        outcomes = apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(len(ads.mutations), 1)
        self.assertEqual(outcomes[0].status, apply_mod.SKIPPED_ALREADY_APPLIED)


# ---------------------------------------------------------------------------
# (d) The prior value is recorded before the mutation.
# ---------------------------------------------------------------------------
class TestRollbackRecord(unittest.TestCase):
    """Requirement (d): record first, mutate second."""

    def test_history_is_written_before_the_mutation(self) -> None:
        """Event order is the proof, not the presence of a row."""
        repo, ads, _ = make_setup(budget=20.0, approved=22.0)
        log = repo.events  # shared list: repo and ads append to the same one
        self.assertIs(ads.events, log)
        log.clear()

        apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(len(repo.history), 1)
        self.assertEqual(len(ads.mutations), 1)
        self.assertIn("history:d1", log)
        self.assertIn("mutate:111", log)
        # The rollback record is committed before the mutation is sent.
        self.assertLess(log.index("history:d1"), log.index("mutate:111"))
        # ... and the dry-run comes before both.
        self.assertLess(log.index("validate_only:111"), log.index("history:d1"))

    def test_history_holds_the_true_prior_value(self) -> None:
        """The recorded prior value is read from the account, not from the row."""
        repo, ads, decision = make_setup(budget=20.0, approved=24.0)
        decision.approved_value = 22.0  # noqa: a stale/odd row value in between

        apply_mod.run(repo, ads, now=NOW, **_LIVE)

        record = repo.history[0]
        self.assertEqual(record.prior_value, 20.0)
        self.assertEqual(record.field, "budget_usd")
        self.assertEqual(record.new_value, 22.0)
        self.assertEqual(record.outcome, "applied")

    def test_failed_validation_records_no_history_and_no_mutation(self) -> None:
        """Nothing is written when the dry-run rejects the change."""
        repo, ads, decision = make_setup()
        ads.reject_validation = True

        outcomes = apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(ads.mutations, [])
        self.assertEqual(repo.history, [])
        self.assertEqual(outcomes[0].status, apply_mod.FAILED)
        self.assertEqual(decision.status, "failed")

    def test_revert_restores_the_recorded_prior_value(self) -> None:
        """The rollback record is actually usable to undo the move."""
        repo, ads, _ = make_setup(budget=20.0, approved=22.0)
        apply_mod.run(repo, ads, now=NOW, **_LIVE)
        self.assertEqual(ads.states["111"].budget_usd, 22.0)

        outcome = apply_mod.revert(repo, ads, "d1", "contribution_margin collapsed", now=NOW)

        self.assertEqual(outcome.status, apply_mod.APPLIED)
        self.assertEqual(ads.states["111"].budget_usd, 20.0)
        self.assertEqual(outcome.written_value, 20.0)
        reverts = [d for d in repo.decisions if d.action == apply_mod.REVERT_ACTION]
        self.assertEqual(len(reverts), 1)
        self.assertEqual(reverts[0].revert_of, "d1")

    def test_revert_is_exempt_from_the_shift_cap(self) -> None:
        """A 100% bad move must be undoable in one step."""
        repo, ads, _ = make_setup(budget=20.0, approved=40.0)
        apply_mod.run(repo, ads, now=NOW, **_LIVE)
        # The +100% move was capped at +10% on the way in ...
        self.assertEqual(ads.states["111"].budget_usd, 22.0)

        # ... and a prior value of 20 restores fully, not 10% at a time.
        ads.states["111"].budget_usd = 40.0  # simulate "what if it had landed"
        repo.history[0].prior_value = 20.0
        apply_mod.revert(repo, ads, "d1", "undo", now=NOW)
        self.assertEqual(ads.states["111"].budget_usd, 20.0)

    def test_revert_is_still_bounded_by_the_campaign_ceiling(self) -> None:
        """Rollback may not be used as a way past a ceiling."""
        repo, ads, _ = make_setup(budget=20.0, approved=22.0)
        apply_mod.run(repo, ads, now=NOW, **_LIVE)
        repo.history[0].prior_value = 500.0  # a corrupt/over-large prior value

        apply_mod.revert(repo, ads, "d1", "undo", now=NOW)

        self.assertLessEqual(ads.states["111"].budget_usd,
                             guardrails.DEFAULT_POLICY.max_daily_budget_campaign)

    def test_revert_twice_writes_once(self) -> None:
        """Revert is idempotent too: a retried revert is a no-op."""
        repo, ads, _ = make_setup(budget=20.0, approved=22.0)
        apply_mod.run(repo, ads, now=NOW, **_LIVE)

        first = apply_mod.revert(repo, ads, "d1", "undo", now=NOW)
        mutations_after_first = len(ads.mutations)
        second = apply_mod.revert(repo, ads, "d1", "undo again", now=NOW)

        self.assertEqual(first.status, apply_mod.APPLIED)
        self.assertEqual(second.status, apply_mod.SKIPPED_ALREADY_APPLIED)
        self.assertEqual(len(ads.mutations), mutations_after_first)
        reverts = [d for d in repo.decisions if d.action == apply_mod.REVERT_ACTION]
        self.assertEqual(len(reverts), 1)

    def test_revert_refuses_when_kill_switch_is_on(self) -> None:
        """Fail closed: no writes at all while the switch is engaged."""
        repo, ads, _ = make_setup()
        apply_mod.run(repo, ads, now=NOW, **_LIVE)
        repo.flags = {"kill_switch": "true"}
        with self.assertRaises(RuntimeError):
            apply_mod.revert(repo, ads, "d1", "undo", now=NOW)


# ---------------------------------------------------------------------------
# The other §9 rules that make the four above meaningful.
# ---------------------------------------------------------------------------
class TestGuardrailMath(unittest.TestCase):
    """The clamps: shift cap, campaign ceiling, company sum, stop-loss."""

    def test_shift_cap_limits_a_single_move(self) -> None:
        """+10% max, and the cap is against current, not the proposal."""
        p = guardrails.DEFAULT_POLICY
        result = guardrails.clamp_budget(p, 20.0, 60.0)
        self.assertAlmostEqual(result.approved, 22.0, places=2)
        self.assertTrue(any("max_shift_pct" in r for r in result.reasons))

    def test_campaign_ceiling_caps_an_increase(self) -> None:
        """No increase may cross the per-campaign ceiling."""
        p = guardrails.DEFAULT_POLICY
        result = guardrails.clamp_budget(p, 60.0, 60.1)
        self.assertLessEqual(result.approved, p.max_daily_budget_campaign)

    def test_company_ceiling_is_a_sum(self) -> None:
        """The company ceiling is enforced on the projected SUM."""
        p = guardrails.DEFAULT_POLICY
        budgets = {"a": 60.0, "b": 60.0, "c": 20.0}
        ok, projected, over = guardrails.company_projection_ok(p, budgets, "c", 40.0)
        self.assertFalse(ok)
        self.assertAlmostEqual(projected, 160.0)
        self.assertAlmostEqual(over, round(160.0 - p.max_daily_budget_company, 2))

        ok2, projected2, _ = guardrails.company_projection_ok(p, budgets, "c", 20.0)
        self.assertTrue(ok2)

    def test_run_refuses_a_move_that_breaks_the_company_sum(self) -> None:
        """The sum is enforced on the write path, not just in decide."""
        repo = FakeRepo()
        ads = FakeAds(states={
            "111": FakeAdsState(140.0),
            "222": FakeAdsState(20.0),
        })
        repo.decisions = [FakeDecision("d1", "222", "set_budget", 22.0, 22.0)]

        outcomes = apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(outcomes[0].status, apply_mod.REJECTED)
        self.assertEqual(ads.mutations, [])
        self.assertIn("company sum", outcomes[0].detail)

    def test_freeze_mode_never_forces_a_cut(self) -> None:
        """If spend already sits above a ceiling, hold — do not slash."""
        p = guardrails.DEFAULT_POLICY
        result = guardrails.clamp_budget(p, 200.0, 210.0)
        self.assertEqual(result.approved, 200.0)
        self.assertIn("freeze", " ".join(result.reasons))

    def test_stop_loss_blocks_increases_on_a_contribution_margin_drop(self) -> None:
        """28-day contribution_margin per dollar down >20% -> no more spend."""
        p = guardrails.DEFAULT_POLICY
        self.assertTrue(guardrails.stop_loss_triggered(p, 0.70, 1.00))
        self.assertFalse(guardrails.stop_loss_triggered(p, 0.95, 1.00))
        self.assertTrue(guardrails.stop_loss_triggered(p, 1.0, 0.0))

    def test_runtime_override_can_only_tighten(self) -> None:
        """A control_flags row may lower a ceiling, never raise it."""
        p = guardrails.DEFAULT_POLICY
        tightened = guardrails.apply_runtime_overrides(
            p, {"max_daily_budget_company": "90", "max_daily_budget_campaign": "10"})
        self.assertEqual(tightened.max_daily_budget_company, 90.0)
        self.assertEqual(tightened.max_daily_budget_campaign, 10.0)

        loosened = guardrails.apply_runtime_overrides(
            p, {"max_daily_budget_company": "10000"})
        self.assertEqual(loosened.max_daily_budget_company, p.max_daily_budget_company)

    def test_unparseable_override_raises_instead_of_being_ignored(self) -> None:
        """A broken safety override must be loud, not silently skipped."""
        with self.assertRaises(ValueError):
            guardrails.apply_runtime_overrides(
                guardrails.DEFAULT_POLICY, {"max_daily_budget_company": "lots"})


class TestTroasIsNotAUniformKnob(unittest.TestCase):
    """§9.7: tROAS is not a knob the engine may pull on every campaign."""

    def test_set_troas_is_rejected_without_a_write(self) -> None:
        """v1 refuses tROAS entirely rather than pretending it is universal."""
        repo = FakeRepo()
        ads = FakeAds(states={"111": FakeAdsState(20.0)})
        repo.decisions = [FakeDecision("d1", "111", "set_troas", 4.0, 4.0)]

        outcomes = apply_mod.run(repo, ads, now=NOW, **_LIVE)

        self.assertEqual(outcomes[0].status, apply_mod.REJECTED)
        self.assertEqual(ads.mutations, [])
        self.assertEqual(repo.decisions[0].status, "rejected")
        self.assertIn("tROAS", outcomes[0].detail)

    def test_only_budget_and_on_off_are_supported(self) -> None:
        """The write surface is the locked v1 knob set."""
        self.assertEqual(set(apply_mod.SUPPORTED_ACTIONS), {"set_budget", "pause", "enable"})

    def test_troas_support_is_type_specific(self) -> None:
        """tROAS exists only where bidding strategy is TARGET_ROAS."""
        import ads as ads_mod

        self.assertEqual(ads_mod.TROAS_CAPABLE_BIDDING_STRATEGIES, frozenset({"TARGET_ROAS"}))

    def test_doc_says_troas_is_deferred(self) -> None:
        """§9 must record why tROAS left the v1 knob set."""
        doc = (REPO_ROOT / "system-design-doc-v1.md").read_text()
        self.assertIn("tROAS", doc)
        self.assertIn("TARGET_ROAS", doc)


class TestDryRun(unittest.TestCase):
    """``dry_run`` must be genuinely side-effect free."""

    def test_dry_run_writes_nothing(self) -> None:
        """No mutation, no claim, no history."""
        repo, ads, decision = make_setup()
        outcomes = apply_mod.run(repo, ads, now=NOW, dry_run=True)

        self.assertEqual(ads.mutations, [])
        self.assertEqual(repo.history, [])
        self.assertEqual(decision.status, "approved")
        self.assertEqual(outcomes[0].status, apply_mod.APPLIED)
        self.assertIn("dry_run", outcomes[0].detail)


if __name__ == "__main__":
    unittest.main(verbosity=2)

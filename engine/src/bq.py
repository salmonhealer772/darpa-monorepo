"""BigQuery side of ``apply``: decisions, control flags, and history.

Three tables, created by ``ensure_schema()`` (idempotent ``CREATE TABLE IF NOT
EXISTS``, so a fresh project bootstraps itself):

``darpa.decisions``
    One row per proposed change. ``decide`` writes ``status='approved'``;
    ``apply`` moves it ``approved -> applying -> applied|failed|rejected`` and
    stamps ``applied_at``. The ``applying`` state plus the conditional claim
    ``UPDATE`` is the idempotency mechanism (§9.5).

``darpa.control_flags``
    The operator's runtime switches — most importantly ``kill_switch``. One
    row per flag name; the newest row wins. Flipping it is a single
    ``UPDATE``/``INSERT``, no rebuild, no redeploy (§9.4).

``darpa.budget_history``
    Written immediately before every mutation, with the value that was there
    beforehand. This is the rollback record (§9.6).

Nothing here is imported by the tests: they use a fake repository with the
same method names, which keeps ``tests/test_safety.py`` offline.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import List, Mapping, Optional, Sequence

PROJECT = "darpa-pipeline"
DATASET = "darpa"
LOCATION = "US"

DECISIONS = f"`{PROJECT}.{DATASET}.decisions`"
CONTROL_FLAGS = f"`{PROJECT}.{DATASET}.control_flags`"
BUDGET_HISTORY = f"`{PROJECT}.{DATASET}.budget_history`"

DDL = (
    f"""
    CREATE TABLE IF NOT EXISTS {DECISIONS} (
      decision_id     STRING    NOT NULL OPTIONS(description="stable id; dedup key for apply"),
      created_at      TIMESTAMP,
      campaign_id     STRING,
      campaign_name   STRING,
      action          STRING    OPTIONS(description="set_budget|pause|enable|revert_budget"),
      current_value   FLOAT64,
      proposed_value  FLOAT64,
      approved_value  FLOAT64,
      reason          STRING,
      guardrail_applied STRING,
      status          STRING    OPTIONS(description="approved|applying|applied|failed|rejected"),
      claimed_at      TIMESTAMP,
      applied_at      TIMESTAMP,
      error           STRING,
      revert_of       STRING,
      reverted_by     STRING
    )
    PARTITION BY DATE(created_at)
    CLUSTER BY campaign_id
    """,
    f"""
    CREATE TABLE IF NOT EXISTS {CONTROL_FLAGS} (
      flag_name   STRING NOT NULL,
      flag_value  STRING,
      updated_at  TIMESTAMP,
      updated_by  STRING,
      note        STRING
    )
    """,
    f"""
    CREATE TABLE IF NOT EXISTS {BUDGET_HISTORY} (
      history_id      STRING NOT NULL,
      decision_id     STRING,
      campaign_id     STRING,
      field           STRING OPTIONS(description="budget_usd|status"),
      prior_value     FLOAT64,
      prior_status    STRING,
      new_value       FLOAT64,
      new_status      STRING,
      recorded_at     TIMESTAMP,
      outcome         STRING OPTIONS(description="pending|applied|failed"),
      error           STRING,
      reverted_at     TIMESTAMP,
      reverted_by_decision_id STRING
    )
    PARTITION BY DATE(recorded_at)
    CLUSTER BY campaign_id
    """,
)


@dataclass(frozen=True)
class Decision:
    """One row of ``darpa.decisions``.

    Attributes:
        decision_id: Stable id, the idempotency key.
        campaign_id: The campaign the change applies to.
        action: ``set_budget`` / ``pause`` / ``enable`` / ``revert_budget``.
        proposed_value: What ``decide`` wanted, in dollars.
        approved_value: What survived the guardrails in ``decide``, in dollars.
        status: Current lifecycle status.
        revert_of: Set when this row is itself a revert.
    """

    decision_id: str
    campaign_id: str
    action: str
    proposed_value: Optional[float] = None
    approved_value: Optional[float] = None
    status: str = "approved"
    revert_of: Optional[str] = None


@dataclass(frozen=True)
class History:
    """One row of ``darpa.budget_history``.

    Attributes:
        history_id: Row id.
        decision_id: The decision this recorded a prior value for.
        campaign_id: The campaign.
        field: ``budget_usd`` or ``status``.
        prior_value: The budget before the mutation, in dollars.
        prior_status: The status before the mutation.
        outcome: ``pending`` / ``applied`` / ``failed``.
        new_value: The budget after the mutation, in dollars. Populated by
            ``budget_history_since`` so the rolling window can be rebuilt.
        recorded_at: When the row was written. Populated by
            ``budget_history_since``; the window is keyed on it.
    """

    history_id: str
    decision_id: str
    campaign_id: str
    field: str
    prior_value: Optional[float] = None
    prior_status: Optional[str] = None
    outcome: str = "pending"
    new_value: Optional[float] = None
    recorded_at: Optional[datetime] = None


class BigQueryRepository:
    """``DecisionRepository`` on BigQuery.

    Implements exactly the methods ``apply`` calls, nothing more.

    Args:
        project: GCP project that holds the dataset.
        dataset: Dataset name.
        location: Dataset location (this dataset is in ``US``).
        client: Optional pre-built ``bigquery.Client`` (used by tests /
            callers that already have one authenticated).
    """

    def __init__(self, project: str = PROJECT, dataset: str = DATASET,
                 location: str = LOCATION, client=None) -> None:
        self.project = project
        self.dataset = dataset
        self.location = location
        self._client = client

    # -- plumbing -----------------------------------------------------------
    @property
    def client(self):
        """Return a lazily created ``bigquery.Client``.

        Returns:
            The BigQuery client.
        """
        if self._client is None:
            from google.cloud import bigquery  # lazy: tests never get here

            self._client = bigquery.Client(project=self.project, location=self.location)
        return self._client

    def ensure_schema(self) -> None:
        """Create the three tables if they do not exist (idempotent)."""
        for statement in DDL:
            self.client.query(statement).result()

    def _rows(self, sql: str, params: Optional[Mapping[str, object]] = None) -> List[dict]:
        """Run a query and return its rows as dicts.

        Args:
            sql: Standard-SQL query with ``@named`` parameters.
            params: Parameter values.

        Returns:
            A list of ``{column: value}`` dicts.
        """
        from google.cloud import bigquery

        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter(name, _bq_type(value), value)
                for name, value in (params or {}).items()
            ]
        )
        return [dict(row) for row in self.client.query(sql, job_config=job_config).result()]

    def _dml(self, sql: str, params: Optional[Mapping[str, object]] = None) -> int:
        """Run a DML statement and return the affected row count.

        Args:
            sql: Standard-SQL DML with ``@named`` parameters.
            params: Parameter values.

        Returns:
            The number of affected rows.
        """
        from google.cloud import bigquery

        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter(name, _bq_type(value), value)
                for name, value in (params or {}).items()
            ]
        )
        job = self.client.query(sql, job_config=job_config)
        job.result()
        return int(job.num_dml_affected_rows or 0)

    # -- control flags ------------------------------------------------------
    def read_control_flags(self) -> Mapping[str, str]:
        """Read the newest value of every runtime flag.

        Returns:
            ``{flag_name: flag_value}``. An empty dict when no flags exist —
            which ``apply`` interprets as "kill-switch engaged".
        """
        rows = self._rows(
            f"""
            SELECT flag_name, flag_value
            FROM (
              SELECT flag_name, flag_value,
                     ROW_NUMBER() OVER (PARTITION BY flag_name ORDER BY updated_at DESC) AS rn
              FROM {CONTROL_FLAGS}
            )
            WHERE rn = 1
            """
        )
        return {r["flag_name"]: r["flag_value"] for r in rows}

    def set_control_flag(self, flag_name: str, flag_value: str, updated_by: str,
                         note: str = "") -> None:
        """Append a new value for a flag (the newest row wins).

        Args:
            flag_name: e.g. ``kill_switch``.
            flag_value: e.g. ``"true"``.
            updated_by: Who flipped it (email / service name).
            note: Free-text reason.
        """
        self._dml(
            f"""
            INSERT INTO {CONTROL_FLAGS} (flag_name, flag_value, updated_at, updated_by, note)
            VALUES (@flag_name, @flag_value, CURRENT_TIMESTAMP(), @updated_by, @note)
            """,
            {"flag_name": flag_name, "flag_value": flag_value,
             "updated_by": updated_by, "note": note},
        )

    # -- decisions ----------------------------------------------------------
    def list_approved_decisions(self) -> Sequence[Decision]:
        """Return every decision waiting to be applied, oldest first.

        Returns:
            A list of ``Decision`` rows with ``status='approved'``.
        """
        rows = self._rows(
            f"""
            SELECT decision_id, campaign_id, action, proposed_value, approved_value,
                   status, revert_of
            FROM {DECISIONS}
            WHERE status = 'approved'
            ORDER BY created_at
            """
        )
        return [Decision(**r) for r in rows]

    def claim_decision(self, decision_id: str, claimed_at: datetime) -> bool:
        """Atomically claim a decision for this run.

        The conditional ``UPDATE`` is the idempotency gate: exactly one caller
        can move a row out of ``approved``, so two overlapping runs cannot both
        write the same budget change.

        Args:
            decision_id: The decision to claim.
            claimed_at: Timestamp for ``claimed_at``.

        Returns:
            True when this caller won the claim, False when the decision was
            already applied or claimed.
        """
        return self._dml(
            f"""
            UPDATE {DECISIONS}
            SET status = 'applying', claimed_at = @claimed_at
            WHERE decision_id = @decision_id AND status = 'approved'
            """,
            {"decision_id": decision_id, "claimed_at": claimed_at},
        ) == 1

    def mark_applied(self, decision_id: str, applied_at: datetime) -> None:
        """Mark a decision applied and stamp ``applied_at``.

        Args:
            decision_id: The decision.
            applied_at: When the mutation landed.
        """
        self._dml(
            f"""
            UPDATE {DECISIONS}
            SET status = 'applied', applied_at = @applied_at, error = NULL
            WHERE decision_id = @decision_id
            """,
            {"decision_id": decision_id, "applied_at": applied_at},
        )

    def mark_failed(self, decision_id: str, error: str, at: datetime) -> None:
        """Mark a decision failed with the error text.

        Args:
            decision_id: The decision.
            error: What went wrong.
            at: Timestamp of the failure.
        """
        self._dml(
            f"""
            UPDATE {DECISIONS}
            SET status = 'failed', error = @error, applied_at = @at
            WHERE decision_id = @decision_id
            """,
            {"decision_id": decision_id, "error": error, "at": at},
        )

    def mark_rejected(self, decision_id: str, reason: str, at: datetime) -> None:
        """Mark a decision rejected by a guardrail (no write happened).

        Args:
            decision_id: The decision.
            reason: Which guardrail refused it.
            at: Timestamp.
        """
        self._dml(
            f"""
            UPDATE {DECISIONS}
            SET status = 'rejected', error = @reason, applied_at = @at
            WHERE decision_id = @decision_id
            """,
            {"decision_id": decision_id, "reason": reason, "at": at},
        )

    def create_decision(self, decision_id: str, campaign_id: str, action: str,
                        approved_value: Optional[float], reason: str, status: str,
                        created_at: datetime, revert_of: Optional[str] = None) -> None:
        """Insert a decision row once (used for operator-issued reverts).

        A ``MERGE`` rather than an ``INSERT``: the decisions table has no
        primary-key constraint in BigQuery, so a retried revert must not be
        able to create a second row with the same ``decision_id`` — that row
        would be applied a second time. Insert-if-absent makes the write
        itself idempotent.

        Args:
            decision_id: New id (``revert::<original>``).
            campaign_id: Campaign.
            action: ``revert_budget``.
            approved_value: The value to restore.
            reason: Why.
            status: Lifecycle status (``applying`` for a revert being written
                in this run; ``approved`` otherwise).
            created_at: Timestamp.
            revert_of: The decision being undone.
        """
        self._dml(
            f"""
            MERGE {DECISIONS} AS target
            USING (SELECT @decision_id AS decision_id) AS source
            ON target.decision_id = source.decision_id
            WHEN NOT MATCHED THEN
              INSERT (decision_id, created_at, campaign_id, action, approved_value, reason,
                      guardrail_applied, status, revert_of)
              VALUES (@decision_id, @created_at, @campaign_id, @action, @approved_value,
                      @reason, 'revert', @status, @revert_of)
            """,
            {"decision_id": decision_id, "campaign_id": campaign_id, "action": action,
             "approved_value": approved_value, "reason": reason, "status": status,
             "created_at": created_at, "revert_of": revert_of},
        )

    def find_revert(self, decision_id: str) -> Optional[str]:
        """Return the id of an existing revert for ``decision_id``, if any.

        Args:
            decision_id: The decision that may already have been reverted.

        Returns:
            The revert's ``decision_id``, or None.
        """
        rows = self._rows(
            f"""
            SELECT decision_id
            FROM {DECISIONS}
            WHERE revert_of = @decision_id
            ORDER BY created_at DESC
            LIMIT 1
            """,
            {"decision_id": decision_id},
        )
        return rows[0]["decision_id"] if rows else None

    def mark_decision_reverted(self, decision_id: str, revert_id: str, at: datetime) -> None:
        """Point the original decision at the revert that undid it.

        Args:
            decision_id: The original decision.
            revert_id: The revert decision.
            at: Timestamp.
        """
        self._dml(
            f"""
            UPDATE {DECISIONS}
            SET reverted_by = @revert_id
            WHERE decision_id = @decision_id
            """,
            {"decision_id": decision_id, "revert_id": revert_id},
        )

    # -- history ------------------------------------------------------------
    def record_budget_history(self, decision_id: str, campaign_id: str, field: str,
                              prior_value: Optional[float], prior_status: Optional[str],
                              new_value: Optional[float], new_status: Optional[str],
                              recorded_at: datetime) -> str:
        """Record the pre-mutation state. Called BEFORE the mutation.

        Args:
            decision_id: The decision being applied.
            campaign_id: The campaign.
            field: ``budget_usd`` or ``status``.
            prior_value: Budget before, in dollars.
            prior_status: Status before.
            new_value: Budget after, in dollars.
            new_status: Status after.
            recorded_at: When the row was written.

        Returns:
            The generated ``history_id``.
        """
        history_id = f"{decision_id}::{int(recorded_at.timestamp() * 1000)}"
        self._dml(
            f"""
            INSERT INTO {BUDGET_HISTORY}
              (history_id, decision_id, campaign_id, field, prior_value, prior_status,
               new_value, new_status, recorded_at, outcome)
            VALUES
              (@history_id, @decision_id, @campaign_id, @field, @prior_value, @prior_status,
               @new_value, @new_status, @recorded_at, 'pending')
            """,
            {"history_id": history_id, "decision_id": decision_id,
             "campaign_id": campaign_id, "field": field, "prior_value": prior_value,
             "prior_status": prior_status, "new_value": new_value,
             "new_status": new_status, "recorded_at": recorded_at},
        )
        return history_id

    def mark_history_applied(self, history_id: str, at: datetime) -> None:
        """Mark a history row as successfully applied.

        Args:
            history_id: The history row.
            at: Timestamp.
        """
        self._dml(
            f"UPDATE {BUDGET_HISTORY} SET outcome = 'applied' WHERE history_id = @history_id",
            {"history_id": history_id},
        )

    def mark_history_failed(self, history_id: str, error: str, at: datetime) -> None:
        """Mark a history row as failed (the mutation did not land).

        Args:
            history_id: The history row.
            error: The mutation error.
            at: Timestamp.
        """
        self._dml(
            f"""
            UPDATE {BUDGET_HISTORY}
            SET outcome = 'failed', error = @error
            WHERE history_id = @history_id
            """,
            {"history_id": history_id, "error": error},
        )

    def latest_applied_history(self, decision_id: str) -> Optional[History]:
        """Return the applied history row for a decision, if there is one.

        Args:
            decision_id: The decision to look up.

        Returns:
            A ``History`` or None.
        """
        rows = self._rows(
            f"""
            SELECT history_id, decision_id, campaign_id, field, prior_value,
                   prior_status, outcome
            FROM {BUDGET_HISTORY}
            WHERE decision_id = @decision_id AND outcome = 'applied'
            ORDER BY recorded_at DESC
            LIMIT 1
            """,
            {"decision_id": decision_id},
        )
        return History(**rows[0]) if rows else None

    # -- state the cumulative bounds and shadow mode need --------------------
    def read_budgets(self) -> Mapping[str, float]:
        """Current daily budget per campaign, from the write ledger.

        Shadow mode may not call the Google Ads API at all, so its view of the
        account comes from here: the newest applied budget value per campaign
        in ``budget_history``. Live mode uses the account itself
        (``ads.snapshot_budgets``); this is only the offline mirror.

        Returns:
            ``{campaign_id: daily_budget_usd}``.
        """
        rows = self._rows(
            f"""
            SELECT campaign_id, new_value
            FROM (
              SELECT campaign_id, new_value,
                     ROW_NUMBER() OVER (PARTITION BY campaign_id
                                        ORDER BY recorded_at DESC) AS rn
              FROM {BUDGET_HISTORY}
              WHERE field = 'budget_usd' AND new_value IS NOT NULL
            )
            WHERE rn = 1
            """
        )
        return {str(r["campaign_id"]): float(r["new_value"]) for r in rows}

    def current_budget(self, campaign_id: str) -> Optional[float]:
        """Return the last budget written for one campaign, or None.

        Args:
            campaign_id: The campaign.

        Returns:
            The most recent applied/written value, in dollars.
        """
        return self.read_budgets().get(str(campaign_id))

    def budget_history_since(self, campaign_id: str, since: datetime) -> Sequence[History]:
        """Return budget changes for a campaign since ``since`` (the window).

        Used to reconstruct the rolling window for the cumulative drift bound
        without calling the Ads API.

        Args:
            campaign_id: The campaign.
            since: Earliest ``recorded_at`` to include.

        Returns:
            ``History`` rows, oldest first. ``new_value`` carries the budget
            that was put in force.
        """
        rows = self._rows(
            f"""
            SELECT history_id, decision_id, campaign_id, field, prior_value,
                   prior_status, outcome, new_value, recorded_at
            FROM {BUDGET_HISTORY}
            WHERE campaign_id = @campaign_id
              AND field = 'budget_usd'
              AND new_value IS NOT NULL
              AND recorded_at >= @since
            ORDER BY recorded_at
            """,
            {"campaign_id": campaign_id, "since": since},
        )
        return [History(**r) for r in rows]

    def realized_spend_7d(self) -> Optional[float]:
        """Actual Google Ads spend over the trailing 7 complete days.

        Returns:
            Dollars, or None when the loader has not landed yet.
        """
        rows = self._rows(
            f"""
            SELECT SUM(spend) AS spend
            FROM `{PROJECT}.{DATASET}.daily_google_ads`
            WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL 7 DAY)
            """
        )
        if not rows or rows[0].get("spend") is None:
            return None
        return float(rows[0]["spend"])

    def mark_shadowed(self, decision_id: str, detail: str, at: datetime) -> None:
        """Record that a decision was computed but deliberately not written.

        ``shadowed`` is terminal for a run: a decision that did not land must
        not be re-proposed forever, and flipping shadow -> live is an operator
        action on the policy, not on thousands of stale rows.

        Args:
            decision_id: The decision.
            detail: The clamp/binding explanation.
            at: Timestamp.
        """
        self._dml(
            f"""
            UPDATE {DECISIONS}
            SET status = 'shadowed', reason = @detail, applied_at = @at
            WHERE decision_id = @decision_id AND status = 'applying'
            """,
            {"decision_id": decision_id, "detail": detail, "at": at},
        )

    def write_decision_outcome(self, row: Mapping[str, object]) -> None:
        """Append one row to ``darpa.decision_outcomes`` (§10).

        Args:
            row: The row produced by ``eval.evaluate`` / ``eval.pending_row``.
        """
        errors = self.client.insert_rows_json(
            f"{PROJECT}.{DATASET}.decision_outcomes", [dict(row)]
        )
        if errors:
            raise RuntimeError(f"decision_outcomes insert failed: {errors}")


def _bq_type(value) -> str:
    """Map a Python value to a BigQuery scalar parameter type.

    Args:
        value: Any parameter value.

    Returns:
        ``"STRING"``, ``"FLOAT64"``, ``"INT64"`` or ``"TIMESTAMP"``.
    """
    from datetime import datetime as _dt

    if isinstance(value, bool):
        return "BOOL"
    if isinstance(value, int):
        return "INT64"
    if isinstance(value, float):
        return "FLOAT64"
    if isinstance(value, _dt):
        return "TIMESTAMP"
    return "STRING"

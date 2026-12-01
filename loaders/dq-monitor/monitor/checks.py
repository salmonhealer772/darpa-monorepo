"""DARPA data-quality check registry.

One entry per check. Every check is a SQL file that SELECTs exactly one row with the columns
``status`` (PASS|WARN|FAIL|INFO), ``value`` (FLOAT64) and ``detail`` (STRING). The check reads the
actual warehouse data - never a job exit code - which is the whole point: the Meta pipe reported
"success" every hour for 49 days while writing nothing.

``known_issue`` labels a defect that is already owned by another work item. Those statuses are
reported (WARN / INFO with the tag) but never drive DOWN.
"""

from dataclasses import dataclass
from pathlib import Path

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


@dataclass(frozen=True)
class Check:
    """A single data-quality check backed by one SQL file."""

    name: str
    check_type: str          # freshness | uniqueness | completeness | heartbeat | schema | liveness | selfcheck
    table: str               # warehouse table the check reads ("" for monitor-internal checks)
    sql_file: str
    known_issue: str = ""

    @property
    def sql(self) -> str:
        return (SQL_DIR / self.sql_file).read_text(encoding="utf-8")

    @property
    def needs_run_id(self) -> bool:
        return "@run_id" in self.sql


# Known, already-owned defects. Reported, never escalated to DOWN.
ISSUE_ADS_DUP = ("B3_ADS_DUP: historically the Ads loader MERGEed on campaign.name, leaving 269 dup "
                 "rows; B3 added campaign_id and rekeyed the MERGE (0 dups as of 2026-11-20)")
ISSUE_META_DUP = ("B4_META_DUP: Meta backfill-window MERGE leaves 3 dup rows; "
                  "B4 fixes the window")
ISSUE_META_WINTER = ("WINTER_META_ZERO: Meta spend is $0 Nov-Mar by design, "
                     "so a stale daily_meta is expected and is not a failure")

CHECKS: tuple[Check, ...] = (
    # --- dead-man's switch (runs first, before this run's rows exist) ---------------------------------
    Check("liveness.monitor", "liveness", "", "liveness_monitor.sql"),

    # --- freshness: MAX(date) of the DATA, never table metadata ---------------------------------------
    Check("freshness.ga4", "freshness", "darpa.daily_ga4", "freshness_ga4.sql"),
    Check("freshness.google_ads", "freshness", "darpa.daily_google_ads", "freshness_google_ads.sql"),
    Check("freshness.meta", "freshness", "darpa.daily_meta", "freshness_meta.sql", ISSUE_META_WINTER),
    Check("freshness.clientco", "freshness", "darpa.daily_clientco", "freshness_clientco.sql"),

    # --- uniqueness: duplicate key rows ---------------------------------------------------------------
    Check("uniqueness.ga4", "uniqueness", "darpa.daily_ga4", "uniqueness_ga4.sql"),
    Check("uniqueness.google_ads", "uniqueness", "darpa.daily_google_ads", "uniqueness_google_ads.sql",
          ISSUE_ADS_DUP),
    Check("uniqueness.meta", "uniqueness", "darpa.daily_meta", "uniqueness_meta.sql", ISSUE_META_DUP),
    Check("uniqueness.clientco", "uniqueness", "darpa.daily_clientco", "uniqueness_clientco.sql"),

    # --- completeness: daily volume vs same-weekday 4-week median -------------------------------------
    Check("completeness.ga4", "completeness", "darpa.daily_ga4", "completeness_ga4.sql"),
    Check("completeness.google_ads", "completeness", "darpa.daily_google_ads",
          "completeness_google_ads.sql"),
    Check("completeness.meta", "completeness", "darpa.daily_meta", "completeness_meta.sql",
          ISSUE_META_WINTER),
    Check("completeness.zero_days", "completeness", "darpa.*", "completeness_zero_days.sql"),

    # --- write heartbeat: "job exited 0 but wrote nothing" --------------------------------------------
    Check("heartbeat.ga4", "heartbeat", "darpa.daily_ga4", "heartbeat_ga4.sql"),
    Check("heartbeat.google_ads", "heartbeat", "darpa.daily_google_ads", "heartbeat_google_ads.sql"),
    Check("heartbeat.meta", "heartbeat", "darpa.daily_meta", "heartbeat_meta.sql", ISSUE_META_WINTER),
    Check("heartbeat.clientco", "heartbeat", "darpa.daily_clientco", "heartbeat_clientco.sql"),

    # --- schema drift + monitor self-check ------------------------------------------------------------
    Check("schema.drift", "schema", "darpa.*", "schema_drift.sql"),
    Check("selfcheck.accumulation", "selfcheck", "", "selfcheck_accumulation.sql"),
)

"""Proof for the continuous attribution stream (`infra/recheck/main.py`).

The recheck used to be a daily point-in-time check of ONE hardcoded conversion
action. It is now the inbound leg of the attribution loop: the FULL Google Ads
campaign report (every campaign x every conversion action x every day) is streamed
into `darpa.attribution_report`, MERGE-idempotent on
(date, campaign, conversion_action), with no action filter anywhere.

These tests pin the four things code review must see:

  (a) the report query has NO conversion_action filter (and is day-keyed);
  (b) the raw stream rows are MERGE-idempotent on the natural key;
  (c) the summary row still carries `attributed` + the baseline delta;
  (d) a second, hypothetical conversion action still produces stream rows.

Plus a housekeeping guard: no `except: pass` anywhere (every failure logs).

Run: python3 -m pytest tests/test_recheck_stream.py -q
"""
import datetime as dt
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE_PATH = ROOT / "infra" / "recheck" / "main.py"

_spec = importlib.util.spec_from_file_location("recheck_main", MODULE_PATH)
assert _spec and _spec.loader
recheck = importlib.util.module_from_spec(_spec)
sys.modules["recheck_main"] = recheck
_spec.loader.exec_module(recheck)

OURS = recheck.CONVERSION_ACTION_ID
OTHER = "9999999999"  # hypothetical second action, e.g. a backfill landing elsewhere
T0 = dt.datetime(2026, 11, 28, 10, 0, tzinfo=dt.timezone.utc)
T1 = dt.datetime(2026, 11, 28, 11, 0, tzinfo=dt.timezone.utc)


def ads_row(day, campaign, action, conversions, value, name=""):
    return {
        "report_date": day,
        "campaign": campaign,
        "campaign_id": f"id-{campaign}",
        "conversion_action": action,
        "conversion_action_name": name,
        "conversions": conversions,
        "conversions_value": value,
    }


def sample_report():
    return [
        ads_row("2026-11-26", "Brand Search", OURS, 2.0, 800.0, "Booking (offline, hashed)"),
        ads_row("2026-11-27", "Brand Search", OURS, 3.0, 1200.0, "Booking (offline, hashed)"),
        ads_row("2026-11-26", "Brand Search", OTHER, 1.0, 250.0, "Booking (web)"),
        ads_row("2026-11-27", "Meta Lookalike", OTHER, 4.0, 900.0, "Booking (web)"),
        ads_row("2026-11-27", "Meta Lookalike", "1234567890", 1.0, 100.0, "Newsletter signup"),
    ]


# (a) ---------------------------------------------------------------------------
def test_report_query_has_no_conversion_action_filter():
    q = recheck.REPORT_QUERY
    where = q.split("WHERE", 1)[1]
    assert "conversion_action" not in where.lower(), (
        "the stream query must not filter on a conversion action: " + where)
    assert "campaign.id =" not in where.lower()
    # still a campaign report, still day-keyed
    assert "FROM campaign" in q
    assert "segments.date" in q
    assert "DURING" in q
    # and no hardcoded action id leaked into the SQL
    assert OURS not in q
    assert "conversionAction/" not in q


def test_report_query_selects_day_grain():
    select = recheck.REPORT_QUERY.split("FROM", 1)[0]
    assert "segments.date" in select, "stream must be keyed by day, not a 30d rollup"
    for col in ("campaign.name", "segments.conversion_action",
                "segments.conversion_action_name",
                "metrics.conversions", "metrics.conversions_value"):
        assert col in select


# (b) ---------------------------------------------------------------------------
def test_stream_key_is_date_campaign_action():
    assert tuple(recheck.STREAM_KEY) == ("report_date", "campaign", "conversion_action")


def test_stream_rows_are_merge_idempotent_on_natural_key():
    incoming = recheck.stream_rows(sample_report(), T0, "test")
    first = recheck.merge_rows([], incoming)
    second = recheck.merge_rows(first, incoming)

    keys = [recheck.stream_key(r) for r in first]
    assert len(keys) == len(set(keys)), "duplicate natural keys in one batch"
    assert len(second) == len(first), "re-applying the same stream appended rows"
    assert [recheck.stream_key(r) for r in second] == keys


def test_dup_keys_inside_one_batch_collapse():
    day = "2026-11-27"
    dup = [
        ads_row(day, "Brand Search", OURS, 1.0, 100.0),
        ads_row(day, "Brand Search", OURS, 2.0, 200.0),  # same key, refreshed
    ]
    merged = recheck.merge_rows([], recheck.stream_rows(dup, T0, "test"))
    assert len(merged) == 1
    assert merged[0]["conversions"] == 2.0


def test_merge_refreshes_metrics_but_preserves_first_seen():
    key = ("2026-11-27", "Brand Search", OURS)
    first = recheck.merge_rows(
        [], recheck.stream_rows([ads_row("2026-11-27", "Brand Search", OURS, 3.0, 1200.0)],
                                T0, "test"))
    # next hourly pull: same key, attribution accrued, metrics refreshed
    second = recheck.merge_rows(
        first,
        recheck.stream_rows([ads_row("2026-11-27", "Brand Search", OURS, 5.0, 2000.0)],
                            T1, "test"))

    assert len(second) == 1, "an hourly refresh must not append a row"
    row = second[0]
    assert recheck.stream_key(row) == key
    assert row["conversions"] == 5.0
    assert row["conversions_value"] == 2000.0
    assert row["first_seen_at"] == T0, "first_seen_at must survive a refresh"
    assert row["last_seen_at"] == T1


def test_stream_readback_sql_avoids_reserved_aliases():
    # `COUNT(*) AS rows` is a BigQuery syntax error ("Unexpected keyword ROWS").
    sql = recheck.stream_readback_sql()
    for reserved in ("AS rows", "AS days", "AS campaigns", "AS actions"):
        assert reserved not in sql
    assert "AS row_count" in sql and "AS action_count" in sql


def test_stream_merge_sql_targets_the_natural_key():
    sql = recheck.stream_merge_sql("proj.dataset.staging")
    assert f"MERGE `{recheck.STREAM_TABLE}`" in sql
    assert "T.report_date = S.report_date" in sql
    assert "T.campaign = S.campaign" in sql
    assert "T.conversion_action = S.conversion_action" in sql
    assert "WHEN MATCHED THEN UPDATE" in sql
    assert "WHEN NOT MATCHED THEN INSERT" in sql


def test_stream_table_schema_carries_the_key():
    cols = [c[0] for c in recheck.STREAM_SCHEMA]
    for k in recheck.STREAM_KEY:
        assert k in cols


def test_load_payload_is_json_safe_for_the_load_job():
    # load_table_from_json json.dumps()es rows; datetimes would raise TypeError and
    # BigQuery wants RFC3339 for TIMESTAMP. Regression guard for the first deploy.
    srows = recheck.stream_rows(sample_report(), T0, "test")
    payload = recheck.load_payload(srows)
    for r in payload:
        for f in ("first_seen_at", "last_seen_at"):
            assert isinstance(r[f], str), f"{f} must be an RFC3339 string"
            assert dt.datetime.fromisoformat(r[f]) == T0
        assert isinstance(r["report_date"], str)
    json.dumps(payload)  # must not raise


# (c) ---------------------------------------------------------------------------
def test_summary_keeps_attributed_and_delta():
    rows = sample_report()
    s = recheck.summarize(rows)
    baseline = {"baseline_id": "baseline-x", "captured_at": T0,
                "our_conversions": 2.0, "our_value": 800.0}
    d = recheck.diff_against_baseline(s, baseline)

    # ours only: 2 + 3 = 5 conversions, not the account-wide 11
    assert s["our_conversions"] == 5.0
    assert s["our_value"] == 2000.0
    assert s["account_conversions"] == 11.0
    assert s["our_conversions"] > 0
    assert d["baseline_id"] == "baseline-x"
    assert d["delta_conversions"] == 3.0
    assert d["delta_value"] == 1200.0


def test_summary_not_attributed_when_our_action_is_absent():
    rows = [ads_row("2026-11-27", "Brand Search", OTHER, 4.0, 900.0)]
    s = recheck.summarize(rows)
    assert s["our_conversions"] == 0.0
    assert not (s["our_conversions"] > 0)  # the `attributed` rule
    d = recheck.diff_against_baseline(s, {})
    assert d["delta_conversions"] == 0.0


# (d) ---------------------------------------------------------------------------
def test_second_conversion_action_produces_stream_rows(monkeypatch):
    rows = sample_report()
    srows = recheck.merge_rows([], recheck.stream_rows(rows, T0, "test"))
    actions = {r["conversion_action"] for r in srows}
    assert OURS in actions
    assert OTHER in actions, "no hardcoded single-action filter may drop another action"
    assert len(actions) == 3
    assert recheck.summarize(rows)["actions_in_report"] == 3
    # the full stream sees the other action's numbers, per day
    other_rows = [r for r in srows if r["conversion_action"] == OTHER]
    assert sum(r["conversions"] for r in other_rows) == 5.0
    assert {r["report_date"] for r in other_rows} == {"2026-11-26", "2026-11-27"}

    # pointing CONVERSION_ACTION_ID elsewhere changes only the SUMMARY selection,
    # never the query text
    monkeypatch.setattr(recheck, "CONVERSION_ACTION_ID", OTHER)
    assert "conversion_action" not in recheck.REPORT_QUERY.split("WHERE", 1)[1].lower()
    assert recheck.summarize(rows)["our_conversions"] == 5.0


# housekeeping ------------------------------------------------------------------
def test_no_silent_except_pass():
    src = MODULE_PATH.read_text()
    assert not re.search(r"except[^\n]*:\s*\n\s*pass\b", src), (
        "every except must log; found a silent `pass`")

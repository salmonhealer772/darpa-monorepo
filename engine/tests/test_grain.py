"""Grain + timestamp + campaign-set contracts for the MMM target.

Run with ``pytest -q`` from the repo root. Tests that touch BigQuery need
``GOOGLE_APPLICATION_CREDENTIALS`` and are skipped otherwise.

What is asserted:
(a) a 2-activity group booking (tour + ferry upsell) produces exactly ONE
    ``daily_contribution_margin`` row keyed on ``booking_number``, with revenue/contribution_margin computed
    once per booking and the party counted once;
(a2) two bookings on the same departure share one fixed-cost block (no overcharge);
(b) ``daily_contribution_margin`` is dated by ``booking_created_at`` — never by the trip ``date``;
(c) the live ENABLED campaign set (9) and the shared budget (ref_count=2) match
    SDD §11 and the write-path registry;
(d) the ``booking_created_at`` backfill covers every ``daily_clientco`` row.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src import campaigns as campaign_mod  # noqa: E402
from src.contribution_margin_builder import ACTIVITY_CONTRIBUTION_MARGIN_SEED, build_contribution_margin_sql  # noqa: E402

PROJECT = "darpa-pipeline"
DATASET = "darpa"
TRIP_DATE = "2026-03-15"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _have_bq() -> bool:
    if not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        return False
    try:
        import google.cloud.bigquery  # noqa: F401
    except ImportError:
        return False
    return True


requires_bq = pytest.mark.skipif(not _have_bq(), reason="no BigQuery credentials/client")


@pytest.fixture(scope="module")
def bq():
    from google.cloud import bigquery
    return bigquery.Client(project=PROJECT)


def _dim_literal() -> str:
    """The documented §2 dim rows as an inline relation (no table needed)."""
    rows = []
    for (activity_id, name, brand_id, price_model, price_adult, price_child,
         fixed_cost, per_guest_cost, is_tour, has_cost_source, cost_source) in ACTIVITY_CONTRIBUTION_MARGIN_SEED:
        rows.append(
            f"('{activity_id}', '{name}', {brand_id}, '{price_model}', "
            f"{float(price_adult)}, {float(price_child)}, {float(price_adult)}, "
            f"{float(price_adult)}, {float(fixed_cost)}, {float(per_guest_cost)}, "
            f"{str(bool(is_tour)).upper()}, {str(bool(has_cost_source)).upper()}, "
            f"'{cost_source}')"
        )
    return (
        "SELECT * FROM UNNEST(ARRAY<STRUCT<activity_id STRING, activity_name STRING, "
        "brand_id INT64, price_model STRING, price_adult FLOAT64, price_child FLOAT64, "
        "price_senior FLOAT64, price_student FLOAT64, fixed_cost FLOAT64, "
        "per_guest_cost FLOAT64, is_tour BOOL, has_cost_source BOOL, cost_source STRING>>[\n    "
        + ",\n    ".join(rows)
        + "\n  ])"
    )


def _clientco_literal(rows: list[dict]) -> str:
    """Build a ``daily_clientco``-shaped inline relation from dicts."""
    def ts(value):
        return "CAST(NULL AS TIMESTAMP)" if value is None else f"TIMESTAMP '{value}'"

    defs = []
    for r in rows:
        source = "CAST(NULL AS STRING)" if r.get("booking_created_at") is None \
            else f"'{r.get('booking_created_at_source', 'manifest')}'"
        defs.append(
            "STRUCT<booking_number STRING, activity_id STRING, date DATE, adults INT64, "
            "children INT64, seniors INT64, students INT64, infants INT64, "
            "activity_time STRING, ingested_at TIMESTAMP, booking_created_at TIMESTAMP, "
            "booking_created_at_source STRING>("
            f"'{r['booking_number']}', '{r['activity_id']}', DATE '{r['date']}', "
            f"{r.get('adults', 0)}, {r.get('children', 0)}, {r.get('seniors', 0)}, "
            f"{r.get('students', 0)}, {r.get('infants', 0)}, "
            f"{'CAST(NULL AS STRING)' if r.get('activity_time') is None else repr(r['activity_time'])}, "
            f"{ts(r.get('ingested_at'))}, {ts(r.get('booking_created_at'))}, {source})"
        )
    return "SELECT * FROM UNNEST([\n  " + ",\n  ".join(defs) + "\n])"


def _run(bq, rows: list[dict]):
    sql = build_contribution_margin_sql(clientco_source=_clientco_literal(rows), dim_source=_dim_literal(),
                           include_close=False)
    return [dict(r) for r in bq.query(sql).result()]


# --------------------------------------------------------------------------- #
# (a) one contribution_margin row per group reservation
# --------------------------------------------------------------------------- #

@requires_bq
def test_two_activity_group_booking_is_one_contribution_margin_row(bq):
    """Tour 6 + ferry 197 for one booking_number must yield exactly ONE row."""
    ts = "2026-01-01 18:00:00+00"
    rows = _run(bq, [
        # one group reservation, two activity legs, same party of 2 adults
        {"booking_number": "GRP-2LEG", "activity_id": "6", "date": TRIP_DATE,
         "adults": 2, "activity_time": "09:00:00",
         "ingested_at": ts, "booking_created_at": ts},
        {"booking_number": "GRP-2LEG", "activity_id": "197", "date": TRIP_DATE,
         "adults": 2, "activity_time": "08:00:00",
         "ingested_at": ts, "booking_created_at": ts},
        # a single-leg booking, for contrast (a different sailing)
        {"booking_number": "GRP-1LEG", "activity_id": "6", "date": TRIP_DATE,
         "adults": 2, "activity_time": "13:00:00",
         "ingested_at": ts, "booking_created_at": ts},
    ])

    assert len([r for r in rows if r["booking_number"] == "GRP-2LEG"]) == 1, rows
    assert len(rows) == len({r["booking_number"] for r in rows}), "grain is not booking_number"

    two = next(r for r in rows if r["booking_number"] == "GRP-2LEG")
    assert two["legs"] == 2
    # party counted once (2), not once per leg (4)
    assert two["passengers"] == 2
    # revenue = 2*122 (Gaviota) + 2*72 (ferry) = 388
    assert two["revenue"] == pytest.approx(388.00, abs=0.02)
    # contribution_margin = (244 - (161 + 2*1))  [Gaviota departure]  +  (144 - 2*66.96)  [ferry]
    assert two["contribution_margin"] == pytest.approx(81.00 + 10.08, abs=0.02)
    assert two["data_quality"] == "OK"


@requires_bq
def test_shared_departure_charges_the_block_once(bq):
    """Two bookings on the same 9am sailing pay ONE $499.55 block, allocated by guests."""
    ts = "2026-01-01 18:00:00+00"
    rows = _run(bq, [
        {"booking_number": "DEP-A", "activity_id": "168", "date": TRIP_DATE,
         "adults": 2, "activity_time": "10:30:00", "ingested_at": ts, "booking_created_at": ts},
        {"booking_number": "DEP-B", "activity_id": "168", "date": TRIP_DATE,
         "adults": 2, "activity_time": "10:30:00", "ingested_at": ts, "booking_created_at": ts},
    ])
    by_id = {r["booking_number"]: r for r in rows}
    assert set(by_id) == {"DEP-A", "DEP-B"}
    # departure: 4 guests, revenue 876, cost 499.55 + 4*32.85, contribution_margin 245.05
    assert sum(r["contribution_margin"] for r in by_id.values()) == pytest.approx(245.05, abs=0.02)
    assert by_id["DEP-A"]["contribution_margin"] == pytest.approx(122.525, abs=0.02)
    assert sum(r["revenue"] for r in by_id.values()) == pytest.approx(876.00, abs=0.02)


# --------------------------------------------------------------------------- #
# (b) dated by booking_created_at, not trip date
# --------------------------------------------------------------------------- #

@requires_bq
def test_daily_contribution_margin_is_dated_by_booking_created_at(bq):
    trip = "2026-06-14"  # tour departs in June
    created = "2026-01-05 08:00:00+00"  # booked in January (00:00 America/Los_Angeles)
    rows = _run(bq, [
        {"booking_number": "GRP-JAN", "activity_id": "6", "date": trip,
         "adults": 1, "activity_time": "09:00:00",
         "ingested_at": created, "booking_created_at": created},
        # no manifest timestamp -> derive from earliest ingested_at and say so
        {"booking_number": "GRP-DERIVED", "activity_id": "6", "date": trip,
         "adults": 1, "activity_time": "09:00:00",
         "ingested_at": "2026-02-03 12:00:00+00", "booking_created_at": None},
    ])
    by_id = {r["booking_number"]: r for r in rows}

    jan = by_id["GRP-JAN"]
    assert str(jan["date"]) == "2026-01-05", jan
    assert str(jan["date"]) != trip, "contribution_margin is still dated by the trip date"
    assert jan["booking_created_at_source"] == "manifest"

    derived = by_id["GRP-DERIVED"]
    assert str(derived["date"]) == "2026-02-03", derived
    assert derived["booking_created_at_source"] == "derived_min_ingested_at"


@requires_bq
def test_warehouse_contribution_margin_grain_has_no_duplicate_bookings(bq):
    """The live daily_contribution_margin, once built, holds exactly one row per booking_number."""
    table = f"{PROJECT}.{DATASET}.daily_contribution_margin"
    try:
        bq.get_table(table)
    except Exception:  # noqa: BLE001 - table not built yet
        pytest.skip("daily_contribution_margin has not been built yet")

    sql = f"""
    SELECT COUNT(*) AS rows_, COUNT(DISTINCT booking_number) AS bookings,
           COUNTIF(data_quality != 'CLOSE_WON'
                   AND date != DATE(booking_created_at, 'America/Los_Angeles')) AS wrong_date
    FROM `{table}`
    """
    row = dict(next(iter(bq.query(sql).result())))
    assert row["rows_"] == row["bookings"], row
    assert row["wrong_date"] == 0, row


# --------------------------------------------------------------------------- #
# (c) live campaign set + shared budget vs SDD §11
# --------------------------------------------------------------------------- #

def _sdd_text() -> str:
    return (REPO_ROOT / "system-design-doc-v1.md").read_text(encoding="utf-8")


def test_campaign_registry_matches_s11():
    doc = _sdd_text()
    assert "9 ENABLED campaigns" in doc, "§11 does not say 9 ENABLED campaigns"
    for campaign in campaign_mod.CAMPAIGNS:
        assert campaign.campaign_id in doc, f"§11 is missing campaign {campaign.campaign_id}"
        assert campaign.name.replace("...", "") in doc, f"§11 is missing {campaign.name}"
    assert campaign_mod.CAMPAIGN_COUNT == 9
    # the shared budget must be called out explicitly, with its reference count
    assert "13478857808" in doc
    assert "ref_count=2" in doc or "reference_count=2" in doc
    assert "shared budget" in doc.lower()


@requires_bq
def test_live_enabled_campaign_count_matches_s11(bq):
    """The live ENABLED set in the warehouse equals the registry and §11."""
    sql = f"""
    SELECT campaign_id FROM `{PROJECT}.{DATASET}.dim_google_ads_campaign`
    WHERE status = 'ENABLED'
    """
    live_ids = {r["campaign_id"] for r in bq.query(sql).result()}
    assert len(live_ids) == campaign_mod.CAMPAIGN_COUNT == 9, live_ids
    assert live_ids == set(campaign_mod.CAMPAIGN_IDS), live_ids ^ set(campaign_mod.CAMPAIGN_IDS)


def test_shared_budget_campaign_is_not_individually_settable():
    """12143548's $25/day budget is shared with a paused campaign; never per-campaign."""
    with pytest.raises(campaign_mod.SharedBudgetWriteError):
        campaign_mod.plan_budget_write("12143548", 30_000_000)

    shared = campaign_mod.plan_budget_write("12143548", 30_000_000, allow_shared_budget=True)
    assert shared.shared is True
    assert shared.budget_id == "13478857808"
    assert set(shared.affects_campaign_ids) == {"12143548", "14541808"}

    own = campaign_mod.plan_budget_write("806052465", 20_000_000)
    assert own.shared is False
    assert own.budget_id == "1082394164"
    assert own.affects_campaign_ids == ("806052465",)


@requires_bq
def test_live_spend_campaigns_are_in_the_registry(bq):
    """Every campaign with 30-day spend is in the 9-campaign registry."""
    sql = f"""
    SELECT COUNT(*) AS n
    FROM (SELECT DISTINCT campaign_id FROM `{PROJECT}.{DATASET}.daily_google_ads`
          WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY))
    """
    n = dict(next(iter(bq.query(sql).result())))["n"]
    assert n == 8, n  # the 9th (Video) has $0 spend, so it has no rows
    assert n <= campaign_mod.CAMPAIGN_COUNT


def test_live_ads_snapshot_matches_registry_and_s11():
    """The checked-in live Ads pull (2026-11-25) must match the registry and §11."""
    snap = json.loads((REPO_ROOT / "tests/fixtures/ads_enabled_20261125.json")
                      .read_text(encoding="utf-8"))
    enabled = snap["enabled_campaigns"]

    assert len(enabled) == campaign_mod.CAMPAIGN_COUNT == 9
    assert {c["campaign_id"] for c in enabled} == set(campaign_mod.CAMPAIGN_IDS)

    # each campaign's budget + bidding strategy in the snapshot equals the registry
    for c in enabled:
        mine = campaign_mod.CAMPAIGNS_BY_ID[c["campaign_id"]]
        assert mine.budget_id == c["budget_id"], c["campaign_id"]
        assert mine.bidding_strategy_type == c["bidding_strategy_type"], c["campaign_id"]
        assert mine.channel == c["channel"], c["campaign_id"]

    # exactly one shared budget, ref_count=2, and it is the one we guard
    shared = [c for c in enabled if c["budget_explicitly_shared"]]
    assert [c["campaign_id"] for c in shared] == ["12143548"]
    sb = snap["shared_budget"]
    assert sb["budget_id"] == "13478857808"
    assert sb["reference_count"] == "2"
    assert set(sb["campaign_ids"]) == set(
        campaign_mod.SHARED_BUDGETS["13478857808"].campaign_ids)

    # bidding-strategy count, as measured (not the 6 the brief assumed)
    assert len({c["bidding_strategy_type"] for c in enabled}) == 5

    doc = _sdd_text()
    assert "9 ENABLED campaigns" in doc
    assert "13478857808" in doc and ("ref_count=2" in doc or "reference_count=2" in doc)


# --------------------------------------------------------------------------- #
# (d) booking_created_at backfill
# --------------------------------------------------------------------------- #

@requires_bq
def test_daily_clientco_booking_created_at_backfilled(bq):
    sql = f"""
    SELECT COUNT(*) AS rows_,
           COUNTIF(booking_created_at IS NOT NULL) AS stamped,
           COUNT(DISTINCT booking_number) AS bookings,
           COUNTIF(booking_created_at_source IS NULL) AS missing_source
    FROM `{PROJECT}.{DATASET}.daily_clientco`
    """
    row = dict(next(iter(bq.query(sql).result())))
    assert row["rows_"] > 0
    assert row["stamped"] == row["rows_"], row
    assert row["missing_source"] == 0, row
    # every row of a booking carries the same booking timestamp
    sql2 = f"""
    SELECT COUNT(*) AS bad
    FROM (
      SELECT booking_number
      FROM `{PROJECT}.{DATASET}.daily_clientco`
      GROUP BY booking_number
      HAVING COUNT(DISTINCT booking_created_at) > 1
    )
    """
    assert dict(next(iter(bq.query(sql2).result())))["bad"] == 0

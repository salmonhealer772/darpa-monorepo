"""The live-feed contract for the SEND job (dispatch-3).

Five behaviours are asserted, each one a bug that was actually shipping to
production before this change:

  (a) a booking whose tour was previously unpriced (activity 170, priced by
      dispatch-1's imputation) is emitted at a positive value;
  (b) a booking that ARRIVED since the last run is selected even when its trip
      date is far in the future — it must not wait for the trip date;
  (c) the conversion is timestamped at `booking_created_at` when present, and
      falls back to the trip date (flagged) when it is null;
  (d) a Meta event older than its 7-day ceiling is dropped while the same
      Google event is kept — event_time is never re-dated to force it through;
  (e) an id already in the ledger is excluded per platform.

Everything runs offline: BigQuery is a monkeypatched `bq_query`, no HTTP.

Run: python3 -m pytest tests/test_send_incremental.py -q
"""
import datetime as dt
import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "run-job"))

main = importlib.import_module("main")

UTC = dt.timezone.utc
NOW = dt.datetime.now(UTC)


def epoch(ts: dt.datetime) -> str:
    """BigQuery REST serialises TIMESTAMP as seconds-since-epoch — and in
    scientific notation for large values (e.g. "1.795416913554291E9")."""
    return f"{ts.timestamp():.15E}"


def test_parse_bq_ts_accepts_the_live_bigquery_rest_formats():
    # exact string shape returned by jobs.query for a TIMESTAMP column
    live = "1.795416913554291E9"
    assert main.parse_bq_ts(live) == dt.datetime(2026, 11, 23, 6, 55, 13,
                                                 554291, tzinfo=UTC)
    assert main.parse_bq_ts("1795416913.554291") is not None
    assert main.parse_bq_ts("2026-11-23T14:15:13Z") is not None
    assert main.parse_bq_ts(None) is None
    assert main.parse_bq_ts("") is None


def bq_row(booking_number, activity_id, pax, email="redacted@example.com",
           trip_date="2026-11-01", booking_created_at=None, ingested_at=None):
    return {
        "booking_number": booking_number,
        "date": trip_date,
        "activity_id": str(activity_id),
        "passenger_count": pax,
        "email": email,
        "mobile": "+18055551234",
        "guest_first_name": "Ada",
        "guest_last_name": "Lovelace",
        "booking_created_at": (epoch(booking_created_at)
                               if booking_created_at is not None else None),
        "ingested_at": epoch(ingested_at or NOW - dt.timedelta(hours=1)),
    }


def fake_bq(monkeypatch, rows):
    """Capture the SQL and return the fake rows, with no network."""
    captured = {"sql": []}

    def _q(sql):
        captured["sql"].append(sql)
        return rows

    monkeypatch.setattr(main, "bq_query", _q)
    return captured


def one(monkeypatch, rows, **kwargs):
    fake_bq(monkeypatch, rows)
    candidates, meta = main.pick_clientco(90, 0, **kwargs)
    return candidates, meta


# --- (a) every real tour is sent -------------------------------------------

def test_imputed_tour_activity_170_is_emitted_at_a_positive_value(monkeypatch):
    """Discovery Sea Caves (170) had no static clientco basePrice before dispatch-1;
    it must now be valued from margin_imputation and sent, not dropped."""
    rows = [bq_row("B-170", 170, 2, booking_created_at=NOW - dt.timedelta(hours=3))]
    candidates, meta = one(monkeypatch, rows)
    assert len(candidates) == 1
    assert candidates[0]["value"] == pytest.approx(318.00)   # 2 x $159
    assert candidates[0]["value"] > 0
    assert meta["retail_only_skipped"] == 0


def test_retail_only_booking_is_still_excluded(monkeypatch):
    """Gratuity/gear/shipping must never become a conversion."""
    rows = [bq_row("B-TIP", 145, 1, booking_created_at=NOW - dt.timedelta(hours=3))]
    candidates, meta = one(monkeypatch, rows)
    assert candidates == []
    assert meta["retail_only_skipped"] == 1
    assert "145" in meta["unpriced_activity_ids"]


# --- (b) incremental on arrival, not trip date -----------------------------

def test_booking_arrived_since_last_run_is_selected_despite_future_trip(monkeypatch):
    """A tourist books next July today: the next run must send it now."""
    booked = NOW - dt.timedelta(minutes=45)
    rows = [bq_row("B-FUTURE", 170, 1, trip_date="2027-07-15",
                   booking_created_at=booked)]
    candidates, meta = one(monkeypatch, rows,
                           watermark=NOW - dt.timedelta(hours=24))
    assert [c["id"] for c in candidates] == ["B-FUTURE"]
    assert meta["event_ts_booking"] == 1

    sql = " ".join(meta_sql(monkeypatch, rows))
    lowered = sql.lower()
    assert "booking_created_at" in lowered
    assert "ingested_at" in lowered
    # the exact bug: no trip-date window in the read
    assert "date between" not in lowered
    assert "date_sub" not in lowered


def meta_sql(monkeypatch, rows):
    captured = fake_bq(monkeypatch, rows)
    main.pick_clientco(90, 0)
    return captured["sql"]


def test_read_window_uses_watermark_when_it_reaches_further_back(monkeypatch):
    """Watermark older than the 90d safety window widens the read (gap rescue)."""
    watermark = NOW - dt.timedelta(days=150)
    captured = fake_bq(monkeypatch, [])
    main.pick_clientco(90, 0, watermark=watermark)
    sql = captured["sql"][0]
    assert watermark.astimezone(UTC).isoformat() in sql


def test_read_window_uses_safety_floor_without_a_watermark(monkeypatch):
    captured = fake_bq(monkeypatch, [])
    main.pick_clientco(90, 0, watermark=None)
    sql = captured["sql"][0]
    assert (NOW - dt.timedelta(days=90)).strftime("%Y-%m-%d") in sql


# --- (c) conversion timestamped at booking time ----------------------------

def test_event_ts_uses_booking_created_at(monkeypatch):
    booked = NOW - dt.timedelta(days=3)
    rows = [bq_row("B-TS", 170, 1, trip_date="2027-01-01",
                   booking_created_at=booked)]
    candidates, meta = one(monkeypatch, rows)
    assert meta["event_ts_booking"] == 1
    assert meta["event_ts_trip_fallback"] == 0
    assert candidates[0]["event_ts_source"] == "booking_created_at"
    assert abs(candidates[0]["event_ts"] - booked) < dt.timedelta(milliseconds=1)


def test_event_ts_falls_back_to_trip_date_and_flags_when_null(monkeypatch):
    trip = (NOW - dt.timedelta(days=20)).astimezone(main.PACIFIC).date()
    rows = [bq_row("B-NULL", 170, 1, trip_date=trip.isoformat(),
                   booking_created_at=None)]
    candidates, meta = one(monkeypatch, rows)
    assert meta["event_ts_trip_fallback"] == 1
    assert candidates[0]["event_ts_source"] == "trip_date_fallback"
    expected = dt.datetime(trip.year, trip.month, trip.day, 12, 0,
                           tzinfo=main.PACIFIC).astimezone(UTC)
    assert candidates[0]["event_ts"] == expected


def test_payload_events_use_the_booking_timestamp(monkeypatch):
    booked = NOW - dt.timedelta(hours=6)
    rows = [bq_row("B-PAYLOAD", 170, 1, booking_created_at=booked)]
    candidates, _ = one(monkeypatch, rows)
    rec = candidates[0]

    g = main.google_event(rec)
    assert g["eventTimestamp"].endswith("Z")
    assert abs(dt.datetime.fromisoformat(
        g["eventTimestamp"].replace("Z", "+00:00")) - booked) < dt.timedelta(milliseconds=1)

    m = main.meta_event(rec)
    assert m["event_time"] == int(booked.timestamp())


# --- (d) per-platform event-time ceiling -----------------------------------

def rec(id_, event_ts):
    return {"id": id_, "source": "clientco", "event_ts": event_ts}


def test_meta_drops_older_than_7d_while_google_keeps_up_to_90d():
    old10 = rec("B-10D", NOW - dt.timedelta(days=10))
    old100 = rec("B-100D", NOW - dt.timedelta(days=100))
    fresh = rec("B-NOW", NOW - dt.timedelta(minutes=5))

    to_g, to_m, stats = main.select_send_sets([old10, old100, fresh], set(), set(),
                                              use_ledger=False, now=NOW)
    assert [r["id"] for r in to_g] == ["B-10D", "B-NOW"]
    assert [r["id"] for r in to_m] == ["B-NOW"]
    assert stats["meta_too_old"] == 2
    assert stats["google_too_old"] == 1
    # and the timestamp itself was never moved forward
    assert old10["event_ts"] == NOW - dt.timedelta(days=10)


def test_meta_event_time_is_not_clamped_forward():
    old = rec("B-OLD", NOW - dt.timedelta(days=30))
    to_g, to_m, _ = main.select_send_sets([old], set(), set(),
                                          use_ledger=False, now=NOW)
    assert to_g and not to_m
    assert old["event_ts"] == NOW - dt.timedelta(days=30)


# --- (e) idempotency -------------------------------------------------------

def test_already_ledgered_id_is_excluded_per_platform():
    a = rec("B1", NOW - dt.timedelta(hours=2))
    b = rec("B2", NOW - dt.timedelta(hours=3))
    to_g, to_m, stats = main.select_send_sets([a, b], {"B1"}, set(), now=NOW)
    assert [r["id"] for r in to_g] == ["B2"]
    assert [r["id"] for r in to_m] == ["B1", "B2"]   # meta never saw B1
    assert stats["ledger_google"] == 1
    assert stats["ledger_meta"] == 0


def test_safety_window_is_90_days():
    assert main.LOOKBACK_DAYS == 90
    assert main.GOOGLE_EVENT_MAX_AGE_DAYS == 90
    assert main.META_EVENT_MAX_AGE_DAYS == 7

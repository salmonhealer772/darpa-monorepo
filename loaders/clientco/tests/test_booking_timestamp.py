"""Offline tests for the REAL booking-creation timestamp path.

No network, no BigQuery: fixtures are hand-written clientco XML. Run with
`pytest -q` from the repository root.

What these prove (the review gate for dispatch-2):
  (a) `booking_created_at` reflects the clientco booking's own creation time — the
      earliest transaction on the booking — and NOT `ingested_at` (when this
      pipeline first saw the row).
  (b) `booking_created_at_source` is set, and it is never a disguised
      `MIN(ingested_at)`.
  (c) The MERGE grain is unchanged: (date, activity_id, booking_attribute_id).
"""
import datetime

import pytest

import main


# --------------------------------------------------------------------------- #
# Fixtures: what clientcoSearchBookings actually returns (verified live 2026-11-28)
# --------------------------------------------------------------------------- #

SEARCH_RESPONSE = """<?xml version="1.0" encoding="utf-8"?>
<response>
  <clientcoVersion>2.1</clientcoVersion>
  <error>0</error>
  <message>OK</message>
  <methodResponse>
    <methodName>clientcoSearchBookings</methodName>
    <methodErrorCode>0</methodErrorCode>
    <methodErrorMessage/>
    <searchType>103</searchType>
    <verboseResponse>true</verboseResponse>
    <totalSearchResults>1</totalSearchResults>
    <bookedByUserId/>
    <requestedSearchResults>1</requestedSearchResults>
    <allBookings>
      <booking>
        <bookingNumber>116273</bookingNumber>
        <timeZone><![CDATA[America/Los_Angeles]]></timeZone>
        <bookingReference>35KGK6J</bookingReference>
        <lastName><![CDATA[Turkal]]></lastName>
        <firstName><![CDATA[Diana]]></firstName>
        <email><![CDATA[redacted@example.com]]></email>
        <mobilePhone><![CDATA[7186662645]]></mobilePhone>
        <isCancelled>0</isCancelled>
        <total>$582.00</total>
        <activities>
          <activity>
            <activityId>197</activityId>
            <activityName><![CDATA[Ferry Ticket (Round-Trip)]]></activityName>
            <activityDate>2026-11-25</activityDate>
          </activity>
        </activities>
        <transactions>
          <transaction>
            <transactionId>186519</transactionId>
            <transactionName><![CDATA[Credit Card]]></transactionName>
            <transactionMethod>2000</transactionMethod>
            <transactionDate>2026-06-30 10:32:54</transactionDate>
          </transaction>
        </transactions>
      </booking>
    </allBookings>
  </methodResponse>
</response>
"""

# A booking created first, then refunded months later: the creation time is the
# EARLIEST transaction, not the latest (a refund must never move a booking date).
MULTI_TRANSACTION_RESPONSE = SEARCH_RESPONSE.replace(
    """        <transactions>
          <transaction>""",
    """        <transactions>
          <transaction>
            <transactionId>192941</transactionId>
            <transactionName><![CDATA[Credit Card Refund]]></transactionName>
            <transactionMethod>2009</transactionMethod>
            <transactionDate>2026-11-24 09:14:00</transactionDate>
          </transaction>
          <transaction>""",
)

NO_TRANSACTION_RESPONSE = SEARCH_RESPONSE.replace(
    """        <transactions>
          <transaction>
            <transactionId>186519</transactionId>
            <transactionName><![CDATA[Credit Card]]></transactionName>
            <transactionMethod>2000</transactionMethod>
            <transactionDate>2026-06-30 10:32:54</transactionDate>
          </transaction>
        </transactions>""",
    "        <transactions/>",
)

EMPTY_SEARCH_RESPONSE = """<?xml version="1.0" encoding="utf-8"?>
<response><clientcoVersion>2.1</clientcoVersion><error>0</error><message>OK</message>
<methodResponse><methodName>clientcoSearchBookings</methodName>
<methodErrorCode>0</methodErrorCode><methodErrorMessage/>
<searchType>103</searchType><totalSearchResults>0</totalSearchResults>
<allBookings/></methodResponse></response>"""

clientco_ERROR_RESPONSE = """<?xml version="1.0" encoding="utf-8"?>
<response><clientcoVersion>2.1</clientcoVersion><error>1</error>
<message>Validation error. Check your login credentials</message></response>"""

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<response>
  <clientcoVersion>2.1</clientcoVersion>
  <error>0</error>
  <message>OK</message>
  <methodResponse>
    <methodName>clientcoGetManifestEntireDayByDate</methodName>
    <manifestDate>2026-11-25</manifestDate>
    <totalGuests>2</totalGuests>
    <activities>
      <activity>
        <activityId>197</activityId>
        <activityName><![CDATA[Ferry Ticket (Round-Trip)]]></activityName>
        <availability>0</availability>
        <capacity>12</capacity>
        <guides/>
        <allBookings>
          <booking>
            <bookingNumber>116273</bookingNumber>
            <bookingAttributeId>194171</bookingAttributeId>
            <activityTime>09:00:00</activityTime>
            <activityTypeId>503</activityTypeId>
            <notes/>
            <guestFirstName>Diana</guestFirstName>
            <guestLastName>Turkel</guestLastName>
            <mobile>7186662645</mobile>
            <email>redacted@example.com</email>
            <outstandingBalance>0</outstandingBalance>
            <bookingBalance>
              <hasOutstandingBalance>false</hasOutstandingBalance>
              <balance>0</balance>
              <balanceFormated>$0.00</balanceFormated>
            </bookingBalance>
            <passengers>
              <seniors>0</seniors><adults>2</adults><students>0</students>
              <children>0</children><infants>0</infants>
              <passengersAsString><![CDATA[2 Adults]]></passengersAsString>
            </passengers>
            <checkedInStatus>Not Checked In</checkedInStatus>
            <pickupLocation/><pickupTime/><pickupLocationTime><![CDATA[ ]]></pickupLocationTime>
            <dropoffLocation/><dropoffTime/><dropoffLocationTime><![CDATA[ ]]></dropoffLocationTime>
            <Airlines/>
          </booking>
        </allBookings>
      </activity>
    </activities>
    <totalGuestsCheckedIn>0</totalGuestsCheckedIn>
    <methodErrorCode>0</methodErrorCode>
    <methodErrorMessage/>
  </methodResponse>
</response>
"""

INGESTED_AT = "2026-11-28T07:00:24+00:00"  # when WE first saw the row


def _rows():
    rows, _header = main.parse_manifest(MANIFEST.encode("utf-8"), "2026-11-25")
    for row in rows:
        row["ingested_at"] = INGESTED_AT
    return rows


def _fake_fetcher(responses, calls=None):
    """Stand-in for fetch_booking_search: returns XML per booking number."""
    def fetcher(token, account_id, user_id, booking_number, **kwargs):
        if calls is not None:
            calls.append(booking_number)
        value = responses[booking_number]
        if isinstance(value, Exception):
            raise value
        return value.encode("utf-8")
    return fetcher


# --------------------------------------------------------------------------- #
# (a) real booking time, not ingest time
# --------------------------------------------------------------------------- #

def test_parses_earliest_transaction_in_booking_timezone():
    timestamp, reason = main.parse_booking_created_at(
        MULTI_TRANSACTION_RESPONSE.encode("utf-8"), "116273")
    # 2026-06-30 10:32:54 America/Los_Angeles (PDT, UTC-7) -> 17:32:54Z
    assert timestamp == "2026-06-30T17:32:54+00:00"
    assert "earliest transactionDate" in reason


def test_timezone_is_applied_not_ignored():
    summer = SEARCH_RESPONSE.replace("2026-06-30 10:32:54", "2026-07-01 09:00:00")
    summer_ts, _ = main.parse_booking_created_at(
        summer.encode("utf-8"), "116273")
    # July is PDT (UTC-7); November would be PST (UTC-8) for the same wall clock.
    assert summer_ts == "2026-07-01T16:00:00+00:00"
    winter = SEARCH_RESPONSE.replace("2026-06-30 10:32:54", "2026-11-20 09:00:00")
    winter_ts, _ = main.parse_booking_created_at(winter.encode("utf-8"), "116273")
    assert winter_ts == "2026-11-20T17:00:00+00:00"


def test_booking_created_at_is_the_booking_time_not_ingest_time():
    """The whole point of the dispatch: a booking made in June, first seen by us
    in November, must carry June."""
    calls = []
    resolved, unresolved = main.resolve_booking_times(
        ["116273"], "TOKEN", "1", "REDACTED", workers=1,
        fetcher=_fake_fetcher({"116273": SEARCH_RESPONSE}, calls))
    assert unresolved == {}
    rows = _rows()
    stamped = main.apply_booking_times(rows, resolved)

    assert stamped == 1
    row = rows[0]
    assert row["booking_created_at"] == "2026-06-30T17:32:54+00:00"
    assert row["booking_created_at"] != row["ingested_at"]
    assert row["ingested_at"] == INGESTED_AT
    # The trip date is a third, different date: the three must not be conflated.
    assert row["date"] == "2026-11-25"
    lead_days = (datetime.date.fromisoformat(row["date"])
                 - datetime.date.fromisoformat(row["booking_created_at"][:10])).days
    assert lead_days == 148


def test_one_search_per_distinct_booking_number():
    calls = []
    rows = _rows() * 3  # three passenger rows of the same booking
    resolved, _ = main.resolve_booking_times(
        {r["booking_number"] for r in rows}, "TOKEN", "1", "REDACTED",
        workers=1, fetcher=_fake_fetcher({"116273": SEARCH_RESPONSE}, calls))
    main.apply_booking_times(rows, resolved)
    assert calls == ["116273"]
    assert {r["booking_created_at"] for r in rows} == {"2026-06-30T17:32:54+00:00"}


# --------------------------------------------------------------------------- #
# (b) provenance is explicit
# --------------------------------------------------------------------------- #

def test_source_column_is_set_to_the_clientco_label():
    resolved, _ = main.resolve_booking_times(
        ["116273"], "TOKEN", "1", "REDACTED", workers=1,
        fetcher=_fake_fetcher({"116273": SEARCH_RESPONSE}))
    rows = _rows()
    main.apply_booking_times(rows, resolved)
    assert rows[0]["booking_created_at_source"] == main.SOURCE_clientco == "clientcoSearchBookings"


def test_unresolved_booking_is_left_null_not_faked_as_derived():
    """A booking we cannot resolve must NOT be written as `derived_min_ingested_at`
    under a real-looking timestamp."""
    rows = _rows()
    main.apply_booking_times(rows, {})
    assert rows[0]["booking_created_at"] is None
    assert rows[0]["booking_created_at_source"] is None


def test_booking_without_transactions_is_unresolved_and_logged(caplog):
    with caplog.at_level("WARNING"):
        resolved, unresolved = main.resolve_booking_times(
            ["116273"], "TOKEN", "1", "REDACTED", workers=1,
            fetcher=_fake_fetcher({"116273": NO_TRANSACTION_RESPONSE}))
    assert resolved == {}
    assert unresolved["116273"] == "no transactions"
    assert any("no real creation time" in rec.message for rec in caplog.records)


def test_empty_search_result_is_unresolved():
    resolved, unresolved = main.resolve_booking_times(
        ["999999"], "TOKEN", "1", "REDACTED", workers=1,
        fetcher=_fake_fetcher({"999999": EMPTY_SEARCH_RESPONSE}))
    assert resolved == {}
    assert unresolved["999999"] == "no search result"


def test_clientco_error_response_raises_not_silently_ignored():
    with pytest.raises(main.BookingSearchError, match="Validation error"):
        main.parse_booking_created_at(clientco_ERROR_RESPONSE.encode("utf-8"), "116273")


def test_unrelated_search_hit_raises():
    with pytest.raises(main.BookingSearchError, match="unrelated"):
        main.parse_booking_created_at(SEARCH_RESPONSE.encode("utf-8"), "424242")


def test_throttle_response_is_retryable_not_a_hard_error():
    throttled = clientco_ERROR_RESPONSE.replace(
        "Validation error. Check your login credentials",
        "clientco request throttle limit reached, try again shortly")
    # It must be distinguishable from a credential failure so the caller retries.
    with pytest.raises(main.BookingThrottledError):
        main.parse_booking_created_at(throttled.encode("utf-8"), "116273")
    assert issubclass(main.BookingThrottledError, main.BookingSearchError)


def test_throttle_is_retried_and_then_resolves():
    throttled = clientco_ERROR_RESPONSE.replace(
        "Validation error. Check your login credentials",
        "clientco request throttle limit reached, try again shortly")
    calls = []

    def fetcher(token, account_id, user_id, booking_number, **kwargs):
        calls.append(booking_number)
        # clientco answers a throttle with HTTP 200 and <error>2</error>, so the
        # payload — not the status — is what the loader must react to.
        return (throttled if len(calls) == 1 else SEARCH_RESPONSE).encode("utf-8")

    resolved, unresolved = main.resolve_booking_times(
        ["116273"], "TOKEN", "1", "REDACTED", workers=1, retries=2, delay=0,
        fetcher=fetcher)
    assert len(calls) == 2, "the throttled call must be retried"
    assert resolved == {"116273": "2026-06-30T17:32:54+00:00"}
    assert unresolved == {}


def test_lookup_failure_is_logged_never_swallowed(caplog):
    boom = RuntimeError("clientco HTTP 503")
    with caplog.at_level("ERROR"):
        resolved, unresolved = main.resolve_booking_times(
            ["116273", "120695"], "TOKEN", "1", "REDACTED", workers=1,
            fetcher=_fake_fetcher({"116273": SEARCH_RESPONSE, "120695": boom}))
    assert list(resolved) == ["116273"]
    assert "clientco HTTP 503" in unresolved["120695"]
    assert any(rec.levelname == "ERROR" and "120695" in rec.getMessage()
               for rec in caplog.records)


# --------------------------------------------------------------------------- #
# (c) MERGE grain unchanged
# --------------------------------------------------------------------------- #

def test_merge_key_is_unchanged_and_excludes_booking_number():
    assert main.KEY_COLUMNS == ("date", "activity_id", "booking_attribute_id")
    sql = main.build_merge_sql("p.d.t")
    assert "T.date = S.date AND T.activity_id = S.activity_id" in sql
    assert "T.booking_attribute_id = S.booking_attribute_id" in sql
    assert "T.booking_number = S.booking_number" not in sql
    # The timestamp is a column value, never part of the join.
    assert "booking_created_at = S.booking_created_at" not in sql.split("ON ")[1]


def test_timestamp_columns_never_clobber_existing_values():
    sql = main.build_merge_sql("p.d.t")
    assert "booking_created_at = COALESCE(S.booking_created_at, T.booking_created_at)" in sql
    assert ("booking_created_at_source = COALESCE(S.booking_created_at_source, "
            "T.booking_created_at_source)") in sql


def test_backfill_merge_only_touches_the_timestamp_columns():
    sql = main.build_timestamp_merge_sql("p.d.t")
    update_block = sql.split("UPDATE SET")[1]
    assert "booking_created_at = S.booking_created_at" in update_block
    assert "booking_created_at_source = S.booking_created_at_source" in update_block
    assert update_block.count("=") == 2
    # Keyed on the booking, so every passenger row of it is updated.
    assert "ON T.booking_number = S.booking_number" in sql
    for unrelated in ("balance", "passenger_count", "ingested_at", "email"):
        assert unrelated not in sql


def test_rows_still_match_the_declared_schema():
    expected = [name for name, _typ in main.SCHEMA]
    for row in _rows():
        assert list(row) == expected


def test_request_body_asks_for_search_type_103_verbosely():
    body = main.build_booking_search_body("TOKEN", "1", "REDACTED", "116273").decode()
    assert "<methodName>clientcoSearchBookings</methodName>" in body
    assert "<searchType>103</searchType>" in body
    assert "<searchText>116273</searchText>" in body
    assert "<verboseMode>True</verboseMode>" in body
    assert "<clientcoAccountId>1</clientcoAccountId>" in body
    assert "<clientcoUserId>REDACTED</clientcoUserId>" in body


# --------------------------------------------------------------------------- #
# Housekeeping: no PII in logs
# --------------------------------------------------------------------------- #

def test_redacts_email_and_phone():
    text = "guest redacted@example.com called from 718-666-2645"
    redacted = main.redact(text)
    assert "dzt2024" not in redacted
    assert "2645" not in redacted
    assert "<email>" in redacted and "<phone>" in redacted


def test_log_formatter_redacts_before_emitting(caplog):
    with caplog.at_level("WARNING"):
        main.log.warning("lookup failed for redacted@example.com / 7186662645")
    assert "redacted@example.com" not in caplog.text
    assert "7186662645" not in caplog.text


# --------------------------------------------------------------------------- #
# Pacing: never trip clientco's throttle, and space the calls when asked
# --------------------------------------------------------------------------- #
# clientco throttles a burst with HTTP 200 + <error>2</error>. A sweep must pace
# itself rather than discover the limit with retries against a vendor API.

def test_pacer_spaces_successive_calls():
    import time as _time
    pacer = main.CallPacer(0.05)
    started = _time.monotonic()
    for _ in range(3):
        pacer.wait()
    elapsed = _time.monotonic() - started
    # 3 slots at 50ms: the first is immediate, so >= 100ms of waiting.
    assert elapsed >= 0.09, elapsed


def test_pacer_is_disabled_at_zero_interval():
    import time as _time
    pacer = main.CallPacer(0)
    started = _time.monotonic()
    for _ in range(50):
        pacer.wait()
    assert _time.monotonic() - started < 0.05


def test_resolve_booking_times_honours_min_interval():
    import time as _time
    calls = []

    def fake_fetch(token, account, user, number, retries=0, delay=0):
        calls.append(number)
        return SEARCH_RESPONSE.replace("<bookingNumber>116273</bookingNumber>",
                                       f"<bookingNumber>{number}</bookingNumber>")

    started = _time.monotonic()
    resolved, unresolved = main.resolve_booking_times(
        ["116273", "116274", "116275"], "T", "1", "REDACTED",
        workers=3, fetcher=fake_fetch, min_interval=0.05)
    elapsed = _time.monotonic() - started
    assert len(resolved) == 3 and not unresolved
    assert sorted(calls) == ["116273", "116274", "116275"]
    assert elapsed >= 0.09, elapsed


def test_resolve_booking_times_paces_by_default_from_env(monkeypatch):
    monkeypatch.setenv("BOOKING_TIME_MIN_INTERVAL_SECONDS", "0.05")
    import time as _time

    def fake_fetch(token, account, user, number, retries=0, delay=0):
        return SEARCH_RESPONSE.replace("<bookingNumber>116273</bookingNumber>",
                                       f"<bookingNumber>{number}</bookingNumber>")

    started = _time.monotonic()
    main.resolve_booking_times(["1", "2"], "T", "1", "REDACTED", workers=1,
                               fetcher=fake_fetch)
    assert _time.monotonic() - started >= 0.045

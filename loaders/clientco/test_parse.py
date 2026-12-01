"""Offline tests for darpa-clientco-loader parsing + MERGE assembly.

No network, no BigQuery: synthetic manifests only. Run with `pytest -q`.
"""
import json

import pytest

import main

SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<response>
  <clientcoVersion>2.1</clientcoVersion>
  <error>0</error>
  <message>OK</message>
  <methodResponse>
    <methodName>clientcoGetManifestEntireDayByDate</methodName>
    <manifestDate>2026-11-21</manifestDate>
    <totalGuests>4</totalGuests>
    <activities>
      <activity>
        <activityId>168</activityId>
        <activityName><![CDATA[Adventure Sea Caves Kayak Tour]]></activityName>
        <availability>10</availability>
        <capacity>48</capacity>
        <guides>
          <guide><userId>18797</userId><firstName>Chuck</firstName><lastName>Graham</lastName></guide>
          <guide><userId>68975</userId><firstName>Vehicle-</firstName><lastName>Beaky</lastName></guide>
        </guides>
        <allBookings>
          <booking>
            <bookingNumber>120548</bookingNumber>
            <bookingAttributeId>201577</bookingAttributeId>
            <groupName/>
            <supplierConfirmationNumber/>
            <voucherId>V-9</voucherId>
            <hasSignedWaiver>1</hasSignedWaiver>
            <activityTime>10:30:00</activityTime>
            <activityTypeId>500</activityTypeId>
            <notes><![CDATA[allergic to shellfish "shellfish" — call first!]]></notes>
            <clientId>112231</clientId>
            <guestFirstName><![CDATA[Hein]]></guestFirstName>
            <guestLastName><![CDATA[Aung]]></guestLastName>
            <mobile>6462988328</mobile>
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
              <passengersAsString><![CDATA[2 Adult]]></passengersAsString>
            </passengers>
            <checkedInStatus>Checked In</checkedInStatus>
            <pickupLocation/>
            <pickupTime>10:30:00</pickupTime>
            <pickupLocationTime><![CDATA[ ]]></pickupLocationTime>
            <dropoffLocation/>
            <dropoffTime/>
            <dropoffLocationTime><![CDATA[ ]]></dropoffLocationTime>
            <Airlines/>
          </booking>
          <booking>
            <bookingNumber>120549</bookingNumber>
            <bookingAttributeId>201578</bookingAttributeId>
            <groupName>Smith party</groupName>
            <supplierConfirmationNumber>SC-77</supplierConfirmationNumber>
            <voucherId/>
            <hasSignedWaiver>0</hasSignedWaiver>
            <activityTime>10:30</activityTime>
            <activityTypeId>503</activityTypeId>
            <notes/>
            <clientId>112232</clientId>
            <guestFirstName>Ann</guestFirstName>
            <guestLastName>Smith</guestLastName>
            <mobile/>
            <email>redacted@example.com</email>
            <outstandingBalance>125.5</outstandingBalance>
            <bookingBalance>
              <hasOutstandingBalance>true</hasOutstandingBalance>
              <balance>125.5</balance>
              <balanceFormated>$125.50</balanceFormated>
            </bookingBalance>
            <passengers>
              <seniors>1</seniors><adults>0</adults><students>0</students>
              <children>1</children><infants>0</infants>
              <passengersAsString><![CDATA[1 Senior, 1 Child]]></passengersAsString>
            </passengers>
            <checkedInStatus>Not Checked In</checkedInStatus>
            <pickupLocation>Hotel Californian</pickupLocation>
            <pickupTime>09:45:00</pickupTime>
            <pickupLocationTime>09:40:00</pickupLocationTime>
            <dropoffLocation>Hotel Californian</dropoffLocation>
            <dropoffTime>14:00:00</dropoffTime>
            <dropoffLocationTime>14:00:00</dropoffLocationTime>
            <Airlines>UA1234</Airlines>
          </booking>
        </allBookings>
      </activity>
      <activity>
        <activityId>197</activityId>
        <activityName>Ferry Ticket</activityName>
        <availability>0</availability>
        <capacity>12</capacity>
        <guides/>
        <allBookings/>
      </activity>
    </activities>
    <totalGuestsCheckedIn>2</totalGuestsCheckedIn>
    <methodErrorCode>0</methodErrorCode>
    <methodErrorMessage/>
  </methodResponse>
</response>
"""

ERROR_MSG = """<?xml version="1.0" encoding="utf-8"?>
<response><clientcoVersion>2.1</clientcoVersion><error>1</error>
<message>Validation error. Check your login credentials</message>
</response>"""


@pytest.fixture()
def manifest():
    return main.parse_manifest(SAMPLE.encode("utf-8"), "2026-11-21")


def test_header_totals(manifest):
    _rows, header = manifest
    assert header["total_guests"] == 4
    assert header["total_guests_checked_in"] == 2
    assert header["manifest_date"] == "2026-11-21"
    assert header["method"] == main.METHOD


def test_one_row_per_booking(manifest):
    rows, _header = manifest
    # The ferry activity has no bookings and must not invent a row.
    assert len(rows) == 2
    assert [r["booking_number"] for r in rows] == ["120548", "120549"]
    assert {r["activity_id"] for r in rows} == {"168"}


def test_field_mapping_and_types(manifest):
    rows, _header = manifest
    first, second = rows

    assert first["date"] == "2026-11-21"
    assert first["activity_name"] == "Adventure Sea Caves Kayak Tour"
    assert first["availability"] == 10 and first["capacity"] == 48
    assert first["guide_count"] == 2
    assert json.loads(first["guides_json"])[0] == {
        "user_id": "18797", "first_name": "Chuck", "last_name": "Graham"}
    assert first["has_signed_waiver"] is True
    assert first["has_outstanding_balance"] is False
    assert first["balance"] == 0.0
    assert first["outstanding_balance"] == 0.0
    assert first["notes"].startswith("allergic to shellfish")
    # empty elements and whitespace-only CDATA become NULL, never ""
    assert first["group_name"] is None
    assert first["voucher_id"] == "V-9"
    assert first["pickup_location"] is None
    assert first["pickup_location_time"] is None
    assert first["airlines"] is None
    assert first["passenger_count"] == 2
    assert (first["adults"], first["seniors"], first["children"]) == (2, 0, 0)
    assert first["activity_time"] == "10:30:00"

    assert second["has_signed_waiver"] is False
    assert second["has_outstanding_balance"] is True
    assert second["balance"] == 125.5
    assert second["balance_formatted"] == "$125.50"
    assert second["passenger_count"] == 2
    assert second["activity_time"] == "10:30"  # raw, not normalised
    assert second["activity_type_id"] == "503"


def test_clientco_error_raises():
    with pytest.raises(main.ManifestError, match="Validation error"):
        main.parse_manifest(ERROR_MSG.encode("utf-8"), "2026-11-21")


def test_manifest_date_mismatch_raises():
    with pytest.raises(main.ManifestError, match="manifest date mismatch"):
        main.parse_manifest(SAMPLE.encode("utf-8"), "2026-11-20")


def test_empty_day_is_zero_rows():
    empty = """<?xml version="1.0" encoding="utf-8"?>
    <response><clientcoVersion>2.1</clientcoVersion><error>0</error><message>OK</message>
    <methodResponse><methodName>clientcoGetManifestEntireDayByDate</methodName>
    <manifestDate>2026-12-25</manifestDate><totalGuests>0</totalGuests>
    <activities/><totalGuestsCheckedIn>0</totalGuestsCheckedIn>
    <methodErrorCode>0</methodErrorCode><methodErrorMessage/></methodResponse></response>"""
    rows, header = main.parse_manifest(empty.encode("utf-8"), "2026-12-25")
    assert rows == []
    assert header["total_guests"] == 0


def test_dedupe_collapses_identical(manifest):
    rows, _ = manifest
    doubled = rows + [dict(r) for r in rows]
    assert len(main.dedupe_rows(doubled)) == 2


def test_dedupe_raises_on_conflict(manifest):
    rows, _ = manifest
    clash = dict(rows[0], balance=99.0)
    with pytest.raises(main.ConflictingDuplicateError):
        main.dedupe_rows(rows + [clash])


def test_merge_sql_shape():
    sql = main.build_merge_sql("p.d.t")
    assert "MERGE `p.d.t` AS T" in sql
    assert "T.date = S.date AND T.activity_id = S.activity_id" in sql
    assert "T.booking_attribute_id = S.booking_attribute_id" in sql
    assert "T.booking_number = S.booking_number" not in sql
    assert "PARSE_JSON(@rows_json)" in sql
    # every declared column is selected and inserted exactly once
    for name, _typ in main.SCHEMA:
        assert f" AS {name}" in sql
        assert name in sql.split("INSERT (")[1]
    assert sql.count("CAST(JSON_VALUE(r, '$.passenger_count') AS INT64)") == 1


def test_rows_match_schema(manifest):
    rows, _ = manifest
    expected = [name for name, _typ in main.SCHEMA]
    for row in rows:
        row["ingested_at"] = "2026-11-21T07:00:00+00:00"
        assert list(row) == expected, "row keys must match the declared schema order"


def test_request_body_shape():
    body = main.build_request_body("TOKEN", "1", "REDACTED", "2026-11-21").decode()
    assert body.startswith("<request>")
    assert "<methodName>clientcoGetManifestEntireDayByDate</methodName>" in body
    assert "<clientcoAccountId>1</clientcoAccountId>" in body
    assert "<clientcoUserId>REDACTED</clientcoUserId>" in body
    assert "<date>2026-11-21</date>" in body


def test_resolve_dates_window():
    days = main.resolve_dates(7, 0, "America/Los_Angeles")
    assert len(days) == 8
    assert days[0] < days[-1]
    assert main.resolve_dates(0, 0, "UTC", "2026-11-21") == ["2026-11-21"]
    assert len(main.resolve_dates(0, 2, "UTC")) == 3

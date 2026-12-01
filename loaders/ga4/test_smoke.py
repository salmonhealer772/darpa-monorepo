"""Offline smoke tests for main.py (no network, no GCP calls).

Run: python -m pytest -q test_smoke.py    (or: python test_smoke.py)
"""
import io
import json
import os
import types

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.api_core.exceptions import BadRequest

import main


def _keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    pub = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    return priv, pub


def _resp(payload: dict):
    class _R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

    return _R(json.dumps(payload).encode())


def test_mint_access_token_builds_rs256_jwt_bearer():
    priv, pub = _keypair()
    sa_key = {"client_email": "redacted@example.com", "private_key": priv}
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = req.data.decode()
        captured["ct"] = req.headers.get("Content-type")
        return _resp({"access_token": "tok-123", "expires_in": 3599})

    orig = main.urllib.request.urlopen
    main.urllib.request.urlopen = fake_urlopen
    try:
        token = main.mint_access_token(sa_key, main.SCOPE)
    finally:
        main.urllib.request.urlopen = orig

    assert token == "tok-123"
    assert captured["url"] == "https://oauth2.googleapis.com/token"
    assert captured["ct"] == "application/x-www-form-urlencoded"
    form = dict(x.split("=", 1) for x in captured["body"].split("&"))
    assert form["grant_type"] == "urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer"
    assertion = form["assertion"]
    assertion = assertion.replace("%2E", ".").replace("%2D", "-").replace("%5F", "_")
    claims = jwt.decode(
        assertion, pub, algorithms=["RS256"], audience="https://oauth2.googleapis.com/token"
    )
    assert claims["iss"] == "redacted@example.com"
    assert claims["scope"] == "https://www.googleapis.com/auth/analytics.readonly"
    assert claims["aud"] == "https://oauth2.googleapis.com/token"
    assert claims["exp"] - claims["iat"] == 3600


def test_fetch_ga4_daily_request_shape_offset_pagination_and_date_conversion():
    calls = []

    def fake_post(token, url, body, retries=4):
        calls.append((url, body, token))
        if body["offset"] == 0:
            return {
                "rowCount": 2,
                "dimensionHeaders": [{"name": "date"}, {"name": "sessionDefaultChannelGroup"}],
                "metricHeaders": [{"name": n} for n in main.METRICS],
                "rows": [
                    {
                        "dimensionValues": [{"value": "20261117"}, {"value": "Direct"}],
                        "metricValues": [
                            {"value": "194"}, {"value": "187"},
                            {"value": "582.5"}, {"value": "3"},
                        ],
                    }
                ],
            }
        return {
            "rowCount": 2,
            "dimensionHeaders": [{"name": "date"}, {"name": "sessionDefaultChannelGroup"}],
            "metricHeaders": [{"name": n} for n in main.METRICS],
            "rows": [
                {
                    "dimensionValues": [{"value": "20261118"}, {"value": "Paid Search"}],
                    "metricValues": [
                        {"value": "60"}, {"value": "44"}, {"value": "0"}, {"value": "1.0"},
                    ],
                }
            ],
        }

    orig = main._ga4_post
    main._ga4_post = fake_post
    try:
        rows = main.fetch_ga4_daily("tok", "REDACTED", "Adventure Co", "2026-11-15", "2026-11-18")
    finally:
        main._ga4_post = orig

    url, body, token = calls[0]
    assert url == "https://analyticsdata.googleapis.com/v1beta/properties/REDACTED:runReport"
    assert token == "tok"
    assert body["dateRanges"] == [{"startDate": "2026-11-15", "endDate": "2026-11-18"}]
    assert [d["name"] for d in body["dimensions"]] == ["date", "sessionDefaultChannelGroup"]
    assert [m["name"] for m in body["metrics"]] == [
        "sessions", "activeUsers", "totalRevenue", "keyEvents",
    ]
    # second page requested via offset, not a page token
    assert calls[1][1]["offset"] == 1
    assert "pageToken" not in calls[1][1]

    assert len(rows) == 2
    assert rows[0] == {
        "date": "2026-11-17",          # YYYYMMDD → ISO
        "property_id": "REDACTED",
        "brand": "Adventure Co",
        "channel": "Direct",
        "sessions": 194,
        "active_users": 187,
        "revenue": 582.5,              # major units, untouched
        "key_events": 3,
    }
    assert rows[1]["date"] == "2026-11-18" and rows[1]["key_events"] == 1


def test_fetch_ga4_daily_drops_rows_outside_window():
    def fake_post(token, url, body, retries=4):
        return {
            "rowCount": 2,
            "rows": [
                {"dimensionValues": [{"value": "20261101"}, {"value": "Direct"}],
                 "metricValues": [{"value": "5"}, {"value": "5"}, {"value": "0"}, {"value": "0"}]},
                {"dimensionValues": [{"value": "20261117"}, {"value": "Direct"}],
                 "metricValues": [{"value": "1"}, {"value": "1"}, {"value": "0"}, {"value": "0"}]},
            ],
        }

    orig = main._ga4_post
    main._ga4_post = fake_post
    try:
        rows = main.fetch_ga4_daily("tok", "1", "B", "2026-11-15", "2026-11-18")
    finally:
        main._ga4_post = orig

    assert [r["date"] for r in rows] == ["2026-11-17"]


def test_merge_sql_keyed_on_four_columns():
    sql = main.MERGE_SQL.format(table="darpa-pipeline.darpa.daily_ga4")
    assert "MERGE `darpa-pipeline.darpa.daily_ga4` AS T" in sql
    for cond in ("T.date = S.date", "T.property_id = S.property_id",
                 "T.brand = S.brand", "T.channel = S.channel"):
        assert cond in sql
    assert "DATE(JSON_VALUE(r, '$.date'))" in sql
    assert "JSON_QUERY_ARRAY(PARSE_JSON(@rows_json))" in sql
    assert "WHEN MATCHED THEN" in sql and "WHEN NOT MATCHED THEN" in sql
    # revenue/key_events mapping
    assert "AS revenue" in sql and "AS key_events" in sql
    assert "AS active_users" in sql


def test_upsert_bq_passes_json_rows_parameter():
    captured = {}

    class FakeJob:
        num_dml_affected_rows = 2
        job_id = "job-1"

        def result(self):
            return self

    class FakeClient:
        def __init__(self, project=None):
            captured["project"] = project

        def query(self, sql, job_config=None):
            captured["sql"] = sql
            captured["params"] = job_config.query_parameters
            return FakeJob()

    orig = main.bigquery.Client
    main.bigquery.Client = FakeClient
    try:
        n = main.upsert_bq(
            [{"date": "2026-11-18", "property_id": "1", "brand": "B", "channel": "Direct",
              "sessions": 1, "active_users": 1, "revenue": 0.0, "key_events": 0}],
            "darpa-pipeline", "darpa",
        )
    finally:
        main.bigquery.Client = orig

    assert n == 2
    assert captured["project"] == "darpa-pipeline"
    assert "MERGE `darpa-pipeline.darpa.daily_ga4` AS T" in captured["sql"]
    param = captured["params"][0]
    assert param.name == "rows_json" and param.type_ == "STRING"
    assert json.loads(param.value)[0]["property_id"] == "1"


def test_upsert_bq_retries_through_streaming_buffer():
    attempts = {"n": 0}

    class FakeJob:
        num_dml_affected_rows = 1
        job_id = "job-2"

        def result(self):
            return self

    class FakeClient:
        def __init__(self, project=None):
            pass

        def query(self, sql, job_config=None):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise BadRequest(
                    "UPDATE or DELETE statement over table "
                    "darpa-pipeline.darpa.daily_ga4 would affect rows in the "
                    "streaming buffer, which is not supported"
                )
            return FakeJob()

    os.environ["MERGE_RETRY_DELAY_SECONDS"] = "1"
    os.environ["MERGE_RETRIES"] = "2"
    orig = main.bigquery.Client
    main.bigquery.Client = FakeClient
    try:
        n = main.upsert_bq(
            [{"date": "2026-11-18", "property_id": "1", "brand": "B", "channel": "Direct",
              "sessions": 1, "active_users": 1, "revenue": 0.0, "key_events": 0}],
            "darpa-pipeline", "darpa",
        )
    finally:
        main.bigquery.Client = orig
        os.environ.pop("MERGE_RETRY_DELAY_SECONDS", None)
        os.environ.pop("MERGE_RETRIES", None)

    assert n == 1
    assert attempts["n"] == 2


def test_upsert_bq_reraises_other_bad_requests():
    class FakeClient:
        def __init__(self, project=None):
            pass

        def query(self, sql, job_config=None):
            raise BadRequest("Syntax error: Unexpected keyword MERGE")

    orig = main.bigquery.Client
    main.bigquery.Client = FakeClient
    try:
        try:
            main.upsert_bq(
                [{"date": "2026-11-18", "property_id": "1", "brand": "B", "channel": "Direct",
                  "sessions": 1, "active_users": 1, "revenue": 0.0, "key_events": 0}],
                "darpa-pipeline", "darpa",
            )
        except BadRequest:
            pass
        else:
            raise AssertionError("non-buffer BadRequest should propagate")
    finally:
        main.bigquery.Client = orig


def test_properties_map_is_the_four_brands():
    assert main.PROPERTIES == {
        "REDACTED": "Adventure Co",
        "REDACTED": "Wine Tours",
        "REDACTED": "clientco",
        "REDACTED": "clientco",
    }


if __name__ == "__main__":
    test_mint_access_token_builds_rs256_jwt_bearer()
    test_fetch_ga4_daily_request_shape_offset_pagination_and_date_conversion()
    test_fetch_ga4_daily_drops_rows_outside_window()
    test_merge_sql_keyed_on_four_columns()
    test_upsert_bq_passes_json_rows_parameter()
    test_upsert_bq_retries_through_streaming_buffer()
    test_upsert_bq_reraises_other_bad_requests()
    test_properties_map_is_the_four_brands()
    print("OK: all smoke tests passed")

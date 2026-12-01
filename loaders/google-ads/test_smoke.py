"""Offline smoke tests for main.py (no network, no GCP calls).

Run: python -m pytest -q test_smoke.py    (or: python test_smoke.py)
"""
import datetime
import io
import json
import types

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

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


def _row(date, cid, name, status="ENABLED", spend=1.5, impressions=10, clicks=1):
    return {"date": date, "campaign_id": cid, "campaign": name,
            "resource_name": f"customers/REDACTED/campaigns/{cid}",
            "status": status, "spend": spend,
            "impressions": impressions, "clicks": clicks}


def test_mint_token_builds_rs256_jwt_bearer():
    priv, pub = _keypair()
    sa_key = {"client_email": "redacted@example.com", "private_key": priv}
    captured = {}

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = req.data.decode()
        captured["ct"] = req.headers.get("Content-type")
        return _Resp(json.dumps({"access_token": "tok-123", "expires_in": 3599}).encode())

    orig = main.urllib.request.urlopen
    main.urllib.request.urlopen = fake_urlopen
    try:
        token = main.mint_token(sa_key, main.SCOPE)
    finally:
        main.urllib.request.urlopen = orig

    assert token == "tok-123"
    assert captured["url"] == "https://oauth2.googleapis.com/token"
    assert captured["ct"] == "application/x-www-form-urlencoded"
    form = dict(x.split("=", 1) for x in captured["body"].split("&"))
    assert form["grant_type"] == "urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer"
    assertion = captured["body"].split("assertion=")[1]
    assertion = assertion.replace("%2E", ".").replace("%2D", "-").replace("%5F", "_")
    claims = jwt.decode(assertion, pub, algorithms=["RS256"],
                        audience="https://oauth2.googleapis.com/token")
    assert claims["iss"] == "redacted@example.com"
    assert claims["scope"] == main.SCOPE
    assert claims["aud"] == "https://oauth2.googleapis.com/token"
    assert claims["exp"] - claims["iat"] == 3600


def test_fetch_ads_daily_selects_campaign_id_and_paginates():
    calls = []

    def fake_post(token, url, body, retries=4):
        calls.append((url, body))
        if "pageToken" not in body:
            return {
                "results": [
                    {
                        "segments": {"date": "2026-11-17"},
                        "campaign": {"id": "12143548", "name": "Brand",
                                     "resourceName": "customers/REDACTED/campaigns/12143548",
                                     "status": "ENABLED"},
                        "metrics": {"costMicros": "13860000", "impressions": "171", "clicks": "16"},
                    },
                    {
                        # no campaign.id -> unusable, must be skipped
                        "segments": {"date": "2026-11-17"},
                        "campaign": {"name": "No Id Campaign", "status": "ENABLED"},
                        "metrics": {"costMicros": "0", "impressions": "1", "clicks": "0"},
                    },
                ],
                "nextPageToken": "PAGE2",
            }
        return {
            "results": [
                {
                    "segments": {"date": "2026-11-18"},
                    "campaign": {"id": "9222446295", "name": "O'Brien's Tour",
                                 "resourceName": "customers/REDACTED/campaigns/9222446295",
                                 "status": "PAUSED"},
                    "metrics": {"costMicros": "0", "impressions": "6", "clicks": "0"},
                }
            ]
        }

    orig = main._ads_post
    main._ads_post = fake_post
    try:
        rows = main.fetch_ads_daily("tok", "199-834-6692", "2026-11-15", "2026-11-18")
    finally:
        main._ads_post = orig

    url, body = calls[0]
    assert url == "https://googleads.googleapis.com/v26/customers/REDACTED/googleAds:search"
    assert "BETWEEN '2026-11-15' AND '2026-11-18'" in body["query"]
    assert "DURING" not in body["query"]
    assert "pageSize" not in body
    assert "campaign.id" in body["query"]
    assert "campaign.resource_name" in body["query"]
    assert calls[1][1]["pageToken"] == "PAGE2"
    assert len(rows) == 2
    assert rows[0] == {
        "date": "2026-11-17",
        "campaign_id": "12143548",
        "campaign": "Brand",
        "resource_name": "customers/REDACTED/campaigns/12143548",
        "status": "ENABLED",
        "spend": 13.86,
        "impressions": 171,
        "clicks": 16,
    }
    assert rows[1]["campaign_id"] == "9222446295"
    assert rows[1]["spend"] == 0.0 and rows[1]["campaign"] == "O'Brien's Tour"


def test_dedupe_collapses_identical_duplicates():
    rows = [
        _row("2026-11-17", "111", "Brand"),
        _row("2026-11-17", "111", "Brand"),          # byte-identical copy
        _row("2026-11-17", "222", "Other", spend=2.0),
        _row("2026-11-18", "111", "Brand"),
    ]
    out = main.dedupe_rows(rows)
    assert len(out) == 3
    assert [(r["date"], r["campaign_id"]) for r in out] == [
        ("2026-11-17", "111"), ("2026-11-17", "222"), ("2026-11-18", "111"),
    ]
    # never keys on the mutable name: same name, different ids stay distinct
    same_name = [_row("2026-11-17", "111", "Brand"), _row("2026-11-17", "999", "Brand")]
    assert len(main.dedupe_rows(same_name)) == 2


def test_dedupe_raises_on_conflicting_duplicates():
    rows = [
        _row("2026-11-17", "111", "Brand", spend=1.5),
        _row("2026-11-17", "111", "Brand", spend=9.9),
    ]
    try:
        main.dedupe_rows(rows)
    except main.ConflictingDuplicateError as exc:
        assert "111" in str(exc)
        assert "conflicting" in str(exc).lower()
    else:
        raise AssertionError("conflicting duplicates must raise, not collapse")


def test_resolve_window_uses_account_timezone():
    """03:00Z on 2026-11-20 is still 2026-11-19 in Los Angeles."""

    class FrozenDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime(2026, 11, 20, 3, 0, tzinfo=datetime.timezone.utc).astimezone(tz)

    orig = main.datetime.datetime
    main.datetime.datetime = FrozenDatetime
    try:
        since, until = main.resolve_window(3, "America/Los_Angeles")
        since_utc, until_utc = main.resolve_window(3, "UTC")
    finally:
        main.datetime.datetime = orig

    assert until == "2026-11-19", until       # Pacific day, not the UTC day
    assert since == "2026-11-16"
    assert until_utc == "2026-11-20"          # what the old code produced


class _MergeJob:
    def __init__(self, dml_stats=None):
        self.dml_stats = dml_stats

    def result(self):
        return self


def _run_upsert(monkeypatch_client, rows):
    orig = main.bigquery.Client
    main.bigquery.Client = monkeypatch_client
    try:
        return main.upsert_bq(rows, "darpa-pipeline", "darpa")
    finally:
        main.bigquery.Client = orig


def test_upsert_bq_merges_on_date_and_campaign_id():
    executed = {}
    deleted = []

    class FakeClient:
        def __init__(self, project=None):
            executed["project"] = project

        def load_table_from_json(self, rows, table_id, job_config=None):
            executed["staging"] = table_id
            executed["rows"] = rows
            executed["schema"] = [f.name for f in job_config.schema]
            return _MergeJob()

        def query(self, sql):
            executed["sql"] = sql
            return _MergeJob(types.SimpleNamespace(inserted_row_count=1, updated_row_count=1))

        def delete_table(self, table_id, not_found_ok=False):
            deleted.append(table_id)

    n = _run_upsert(FakeClient, [_row("2026-11-17", "111", "Brand")])

    assert n == 1
    assert executed["staging"].startswith("darpa-pipeline.darpa._stg_google_ads_")
    assert executed["schema"] == [
        "date", "campaign_id", "campaign", "resource_name",
        "status", "spend", "impressions", "clicks",
    ]
    sql = executed["sql"]
    assert "MERGE `darpa-pipeline.darpa.daily_google_ads` AS T" in sql
    assert "ON T.date = S.date AND T.campaign_id = S.campaign_id" in sql
    assert "T.campaign = S.campaign" in sql
    assert "INSERT (date, campaign, status, spend, impressions, clicks, campaign_id)" in sql
    # the old, name-keyed predicate must be gone
    assert "AND T.campaign = S.campaign" not in sql.split("ON T.date")[1].split("WHEN")[0]
    # never rewrite the whole table
    assert "CREATE OR REPLACE TABLE" not in sql
    assert deleted == [executed["staging"]]


def test_upsert_bq_retries_streaming_buffer_instead_of_rebuilding():
    attempts = {"merge": 0, "other": 0}
    deleted = []

    class BufferError(Exception):
        pass

    class FakeClient:
        def __init__(self, project=None):
            pass

        def load_table_from_json(self, rows, table_id, job_config=None):
            return _MergeJob()

        def query(self, sql):
            assert "CREATE OR REPLACE TABLE" not in sql
            if sql.lstrip().startswith("MERGE"):
                attempts["merge"] += 1
                if attempts["merge"] == 1:
                    raise BufferError(
                        "400 UPDATE or DELETE statement over table "
                        "darpa-pipeline.darpa.daily_google_ads would affect rows in the "
                        "streaming buffer, which is not supported")
                return _MergeJob(types.SimpleNamespace(inserted_row_count=1, updated_row_count=0))
            attempts["other"] += 1
            return _MergeJob()

        def delete_table(self, table_id, not_found_ok=False):
            deleted.append(table_id)

    orig_env = main.os.environ.get("MERGE_RETRY_DELAY_SECONDS")
    main.os.environ["MERGE_RETRY_DELAY_SECONDS"] = "0"
    try:
        n = _run_upsert(FakeClient, [_row("2026-11-18", "111", "Brand", spend=0.5)])
    finally:
        if orig_env is None:
            main.os.environ.pop("MERGE_RETRY_DELAY_SECONDS", None)
        else:
            main.os.environ["MERGE_RETRY_DELAY_SECONDS"] = orig_env

    assert n == 1
    assert attempts["merge"] == 2, attempts        # retried, then succeeded
    assert attempts["other"] == 0                  # no rebuild path at all
    assert deleted and deleted[0].startswith("darpa-pipeline.darpa._stg_google_ads_")


def test_upsert_bq_fails_loudly_when_buffer_never_clears():
    class BufferError(Exception):
        pass

    class FakeClient:
        def __init__(self, project=None):
            pass

        def load_table_from_json(self, rows, table_id, job_config=None):
            return _MergeJob()

        def query(self, sql):
            if sql.lstrip().startswith("MERGE"):
                raise BufferError("would affect rows in the streaming buffer")
            return _MergeJob()

        def delete_table(self, table_id, not_found_ok=False):
            pass

    orig_env = main.os.environ.get("MERGE_RETRIES")
    orig_delay = main.os.environ.get("MERGE_RETRY_DELAY_SECONDS")
    main.os.environ["MERGE_RETRIES"] = "2"
    main.os.environ["MERGE_RETRY_DELAY_SECONDS"] = "0"
    try:
        try:
            _run_upsert(FakeClient, [_row("2026-11-18", "111", "Brand")])
        except RuntimeError as exc:
            assert "streaming buffer" in str(exc)
        else:
            raise AssertionError("must raise after retries are exhausted")
    finally:
        for k, v in (("MERGE_RETRIES", orig_env), ("MERGE_RETRY_DELAY_SECONDS", orig_delay)):
            if v is None:
                main.os.environ.pop(k, None)
            else:
                main.os.environ[k] = v


def test_assert_unique_passes_and_fails():
    class FakeClient:
        def __init__(self, n):
            self.n = n
            self.calls = 0

        def query(self, sql):
            self.calls += 1
            flat = " ".join(sql.split())
            assert "GROUP BY date, campaign_id HAVING COUNT(*) > 1" in flat
            n = self.n
            return types.SimpleNamespace(result=lambda: [(n,)])

    ok = FakeClient(0)
    assert main.assert_unique(ok, "p.d.t", "2026-11-17", "2026-11-19") == 0
    assert ok.calls == 1

    bad = FakeClient(3)
    try:
        main.assert_unique(bad, "p.d.t", "2026-11-17", "2026-11-19", max_attempts=2,
                           delay_seconds=0)
    except main.DuplicateKeyError as exc:
        assert "3 duplicate" in str(exc)
        assert bad.calls == 2
    else:
        raise AssertionError("duplicate keys must fail the assertion")

def test_assert_only_does_not_require_secret_or_customer():
    """--assert-only must be runnable without the pull credentials in the env."""
    import sys
    calls = {}

    class FakeClient:
        def __init__(self, project=None):
            calls["project"] = project

    def fake_assert(client, table_id, since, until):
        calls["target"] = (table_id, since, until)
        return 0

    saved_env = dict(main.os.environ)
    saved = (main.bigquery.Client, main.assert_unique, sys.argv)
    for key in ("SECRET_NAME", "CUSTOMER_ID"):
        main.os.environ.pop(key, None)
    main.os.environ["BQ_PROJECT"] = "darpa-pipeline"
    main.os.environ["BQ_DATASET"] = "darpa"
    main.bigquery.Client = FakeClient
    main.assert_unique = fake_assert
    sys.argv = ["main.py", "--assert-only", "--from", "2023-11-18", "--to", "2026-11-19"]
    try:
        main.main()
    finally:
        main.bigquery.Client, main.assert_unique, sys.argv = saved
        main.os.environ.clear()
        main.os.environ.update(saved_env)

    assert calls["project"] == "darpa-pipeline"
    assert calls["target"] == (
        "darpa-pipeline.darpa.daily_google_ads", "2023-11-18", "2026-11-19")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("OK: all smoke tests passed")

"""
darpa-ga4-loader — hourly GA4 daily brand/channel aggregates → BigQuery.

Flow:
  1. Read the clientco-marketing service-account JSON key from Secret Manager
     (SECRET_NAME env, default secret `darpa-google-ads-key`).
  2. Mint an RS256 JWT (iss=client_email, scope=analytics.readonly,
     aud=oauth2 token endpoint) with PyJWT and exchange it for an OAuth2
     access token (jwt-bearer grant).
  3. For each GA4 property call runReport for the last N days (default 3)
     with dimensions date + sessionDefaultChannelGroup and metrics
     sessions, activeUsers, totalRevenue, keyEvents.
  4. MERGE into BigQuery `darpa.daily_ga4` keyed on
     (date, property_id, brand, channel). Idempotent.

Env:
  BQ_PROJECT       (required) e.g. darpa-pipeline
  BQ_DATASET       (required) e.g. darpa
  SECRET_NAME      (required) e.g. darpa-google-ads-key
  LOOKBACK_DAYS    (optional, default 3) size of the refresh window
  REPORT_TIMEZONE  (optional, default America/Los_Angeles) reporting timezone
  GA4_API_VERSION  (optional, default v1beta)

CLI:
  --lookback-days N   overrides LOOKBACK_DAYS (one-off backfills / verification)

Docs followed (2026-11):
  - runReport: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport
      POST https://analyticsdata.googleapis.com/v1beta/properties/{id}:runReport
      body {"dateRanges":[{"startDate","endDate"}],"dimensions":[{"name"}],
            "metrics":[{"name"}],"limit","offset"}
      NOTE: the GA4 Data API has NO v1 surface (the v1 discovery document
      exposes zero methods); v1beta is the stable version.
  - Metric/dimension reference: .../data/v1/api-schema
      dimension `sessionDefaultChannelGroup`, metrics `sessions`, `activeUsers`,
      `totalRevenue`, `keyEvents`. The `date` dimension is returned as YYYYMMDD.
      `totalRevenue` is in major currency units (not micros).
"""
import argparse
import datetime
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

import jwt
from google.api_core.exceptions import BadRequest
from google.cloud import bigquery, secretmanager

TABLE = "daily_ga4"
API_BASE = "https://analyticsdata.googleapis.com"
TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
STREAMING_BUFFER_MSG = "streaming buffer"

DIMENSIONS = ["date", "sessionDefaultChannelGroup"]
METRICS = ["sessions", "activeUsers", "totalRevenue", "keyEvents"]
PAGE_SIZE = 100000

# GA4 property id → brand label written to BigQuery. Keys stay strings: the
# column is STRING and the existing history is keyed on the bare digits.
PROPERTIES: dict[str, str] = {
    "REDACTED": "Adventure Co",
    "REDACTED": "Wine Tours",
    "REDACTED": "clientco",
    "REDACTED": "clientco",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("darpa-ga4-loader")


def get_secret(project_id: str, name: str, version: str = "latest") -> str:
    """Fetch the latest secret value from Secret Manager."""
    client = secretmanager.SecretManagerServiceClient()
    resource = f"projects/{project_id}/secrets/{name}/versions/{version}"
    response = client.access_secret_version(request={"name": resource})
    value = response.payload.data.decode("utf-8").strip()
    if not value:
        raise RuntimeError(f"secret {resource} is empty")
    log.info("read secret %s (version %s, %d chars)", name, version, len(value))
    return value


def mint_access_token(sa_key: dict, scope: str = SCOPE) -> str:
    """Build an RS256 JWT with PyJWT and exchange it for an OAuth2 access token.

    service-account JWT-bearer flow:
      POST https://oauth2.googleapis.com/token
      grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer&assertion=<jwt>
    """
    now = int(time.time())
    claims = {
        "iss": sa_key["client_email"],
        "scope": scope,
        "aud": sa_key.get("token_uri") or TOKEN_URI,
        "iat": now,
        "exp": now + 3600,
    }
    assertion = jwt.encode(claims, sa_key["private_key"], algorithm="RS256")
    if isinstance(assertion, bytes):  # PyJWT < 2 returns bytes
        assertion = assertion.decode("ascii")

    body = urllib.parse.urlencode(
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        sa_key.get("token_uri") or TOKEN_URI,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        raise RuntimeError(f"token exchange failed ({exc.code}): {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"token exchange unreachable: {exc}") from exc

    token = payload.get("access_token")
    if not token:
        raise RuntimeError(f"token exchange returned no access_token: {json.dumps(payload)}")
    log.info(
        "minted access token for %s (scope %s, %s chars)",
        sa_key.get("client_email"), scope, len(token),
    )
    return token


def _ga4_post(token: str, url: str, body: dict, retries: int = 4) -> dict:
    """POST JSON to the GA4 Data API with backoff on 429/5xx."""
    data = json.dumps(body).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    delay = 2.0
    last_err = None
    for attempt in range(1, retries + 1):
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:1500]
            last_err = f"HTTP {exc.code}: {detail}"
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                log.warning(
                    "ga4 api %s on %s — retry %d/%d in %.0fs",
                    exc.code, url.rsplit("/", 1)[-1], attempt, retries, delay,
                )
                time.sleep(delay)
                delay *= 2
                continue
            raise RuntimeError(f"GA4 Data API error on {url}: {last_err}") from exc
        except urllib.error.URLError as exc:
            last_err = f"URLError: {exc}"
            if attempt < retries:
                log.warning("ga4 api network error — retry %d/%d in %.0fs", attempt, retries, delay)
                time.sleep(delay)
                delay *= 2
                continue
            raise RuntimeError(f"GA4 Data API unreachable: {last_err}") from exc
    raise RuntimeError(f"GA4 Data API failed after {retries} attempts: {last_err}")


def _parse_ga4_date(value: str) -> str:
    """GA4 returns the `date` dimension as YYYYMMDD; BigQuery wants YYYY-MM-DD."""
    text = (value or "").strip()
    if len(text) != 8 or not text.isdigit():
        raise ValueError(f"unexpected GA4 date dimension value: {value!r}")
    day = datetime.date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
    return day.isoformat()


def fetch_ga4_daily(
    token: str, property_id: str, brand: str, since: str, until: str
) -> list[dict]:
    """runReport for one property: daily rows per default channel group."""
    version = os.environ.get("GA4_API_VERSION", "v1beta")
    url = f"{API_BASE}/{version}/properties/{property_id}:runReport"
    log.info("runReport property %s (%s) %s → %s", property_id, brand, since, until)

    by_key: dict[tuple[str, str], dict] = {}
    offset = 0
    pages = 0
    while True:
        body = {
            "dateRanges": [{"startDate": since, "endDate": until}],
            "dimensions": [{"name": d} for d in DIMENSIONS],
            "metrics": [{"name": m} for m in METRICS],
            "limit": PAGE_SIZE,
            "offset": offset,
        }
        payload = _ga4_post(token, url, body)
        pages += 1
        rows = payload.get("rows") or []

        for item in rows:
            dims = [d.get("value", "") for d in item.get("dimensionValues") or []]
            values = [m.get("value", "0") for m in item.get("metricValues") or []]
            if len(dims) < 2 or len(values) < len(METRICS):
                log.warning("skipping malformed GA4 row for property %s: %s", property_id, item)
                continue
            day = _parse_ga4_date(dims[0])
            if not (since <= day <= until):
                continue
            channel = dims[1] or "(not set)"
            sessions, active_users, revenue, key_events = values[:4]
            by_key[(day, channel)] = {
                "date": day,
                "property_id": property_id,
                "brand": brand,
                "channel": channel,
                "sessions": int(float(sessions or 0)),
                "active_users": int(float(active_users or 0)),
                "revenue": float(revenue or 0.0),
                "key_events": int(round(float(key_events or 0))),
            }

        total = int(payload.get("rowCount") or 0)
        offset += len(rows)
        if not rows or offset >= total:
            break

    out = [by_key[k] for k in sorted(by_key)]
    log.info(
        "property %s (%s): %d daily channel row(s) across %d page(s)",
        property_id, brand, len(out), pages,
    )
    return out


MERGE_SQL = """
MERGE `{table}` AS T
USING (
  SELECT
    DATE(JSON_VALUE(r, '$.date'))                  AS date,
    JSON_VALUE(r, '$.property_id')                 AS property_id,
    JSON_VALUE(r, '$.brand')                       AS brand,
    JSON_VALUE(r, '$.channel')                     AS channel,
    CAST(JSON_VALUE(r, '$.sessions') AS INT64)     AS sessions,
    CAST(JSON_VALUE(r, '$.active_users') AS INT64) AS active_users,
    CAST(JSON_VALUE(r, '$.revenue') AS FLOAT64)    AS revenue,
    CAST(JSON_VALUE(r, '$.key_events') AS INT64)   AS key_events
  FROM UNNEST(JSON_QUERY_ARRAY(PARSE_JSON(@rows_json))) AS r
) AS S
ON T.date = S.date
   AND T.property_id = S.property_id
   AND T.brand = S.brand
   AND T.channel = S.channel
WHEN MATCHED THEN
  UPDATE SET
    sessions = S.sessions,
    active_users = S.active_users,
    revenue = S.revenue,
    key_events = S.key_events
WHEN NOT MATCHED THEN
  INSERT (date, property_id, brand, channel, sessions, active_users, revenue, key_events)
  VALUES (S.date, S.property_id, S.brand, S.channel,
          S.sessions, S.active_users, S.revenue, S.key_events)
"""


def upsert_bq(rows: list[dict], project: str, dataset: str) -> int:
    """MERGE rows into darpa.daily_ga4, keyed on (date, property_id, brand, channel)."""
    if not rows:
        log.info("no rows to upsert — nothing to do")
        return 0

    client = bigquery.Client(project=project)
    table = f"{project}.{dataset}.{TABLE}"
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            # STRING + PARSE_JSON: a JSON-typed parameter is not reliably parsed into
            # an array by UNNEST(JSON_QUERY_ARRAY(...)) — it silently yields 0 rows.
            bigquery.ScalarQueryParameter("rows_json", "STRING", json.dumps(rows)),
        ]
    )
    sql = MERGE_SQL.format(table=table)
    log.info("MERGE %d row(s) into %s", len(rows), table)

    # BigQuery refuses DML that would touch rows still sitting in the streaming
    # buffer (e.g. a backfill or another loader wrote seconds ago). That window is
    # ~90 minutes, so retry with backoff instead of failing the hourly run.
    attempts = max(1, int(os.environ.get("MERGE_RETRIES", "4")))
    delay = max(1, int(os.environ.get("MERGE_RETRY_DELAY_SECONDS", "60")))
    job = None
    for attempt in range(1, attempts + 1):
        try:
            job = client.query(sql, job_config=job_config)
            job.result()  # wait for completion
            break
        except BadRequest as exc:
            message = str(exc).lower()
            if STREAMING_BUFFER_MSG in message and attempt < attempts:
                log.warning(
                    "MERGE blocked by BigQuery streaming buffer (attempt %d/%d) — retrying in %ds",
                    attempt, attempts, delay,
                )
                time.sleep(delay)
                continue
            raise

    if job is None:  # defensive: loop always sets job or raises
        raise RuntimeError("MERGE was never submitted")

    stats = getattr(job, "num_dml_affected_rows", None)
    log.info("merge complete: %d row(s) affected (job %s)", stats or 0, job.job_id)
    return int(stats or 0)


def _resolve_window(lookback_days: int) -> tuple[str, str]:
    tz_name = os.environ.get("REPORT_TIMEZONE", "America/Los_Angeles")
    today = datetime.datetime.now(ZoneInfo(tz_name)).date()
    since = today - datetime.timedelta(days=max(0, lookback_days))
    return since.isoformat(), today.isoformat()


def main() -> None:
    parser = argparse.ArgumentParser(description="GA4 daily brand/channel → BigQuery")
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=int(os.environ.get("LOOKBACK_DAYS", "3")),
        help="size of the refresh window in days (default 3)",
    )
    args = parser.parse_args()

    project = os.environ["BQ_PROJECT"]          # darpa-pipeline
    dataset = os.environ["BQ_DATASET"]          # darpa
    secret = os.environ["SECRET_NAME"]          # darpa-google-ads-key

    sa_key = json.loads(get_secret(project, secret))
    if sa_key.get("type") != "service_account" or not sa_key.get("private_key"):
        raise RuntimeError(f"secret {secret} is not a service-account JSON key")
    log.info("loaded secret %s for %s", secret, sa_key.get("client_email"))

    token = mint_access_token(sa_key, SCOPE)
    since, until = _resolve_window(args.lookback_days)
    log.info("window %s → %s (%d day lookback)", since, until, args.lookback_days)

    rows: list[dict] = []
    for property_id, brand in PROPERTIES.items():
        rows.extend(fetch_ga4_daily(token, property_id, brand, since, until))

    by_date: dict[str, int] = {}
    for row in rows:
        by_date[row["date"]] = by_date.get(row["date"], 0) + 1
    log.info(
        "fetched %d row(s) across %d propert(ies); per-date: %s",
        len(rows), len(PROPERTIES),
        ", ".join(f"{d}={n}" for d, n in sorted(by_date.items())),
    )

    affected = upsert_bq(rows, project, dataset)
    log.info("done: %d row(s) fetched, %d row(s) merged", len(rows), affected)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - surface the failure in Cloud Run logs
        log.error("FAILED: %s: %s", type(exc).__name__, exc)
        sys.exit(1)

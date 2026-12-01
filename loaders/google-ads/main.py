"""
darpa-google-ads-loader — hourly Google Ads spend -> BigQuery.

Flow:
  1. Read the service-account JSON key from Secret Manager (SECRET_NAME env).
  2. Mint an RS256 JWT (iss=client_email, scope=adwords, aud=oauth2 token endpoint)
     and exchange it for an OAuth2 access token (jwt-bearer grant).
  3. Query Google Ads v26 (googleAds:search) for the last N days of
     segments.date / campaign.id / campaign.name / campaign.resource_name /
     campaign.status / cost_micros / impressions / clicks.
  4. Collapse the fetched rows in-process, keyed on (date, campaign_id).
  5. MERGE into BigQuery `darpa.daily_google_ads` keyed on (date, campaign_id).
  6. Assert the merged window holds no duplicate (date, campaign_id) keys.

Why campaign_id and not campaign name: `campaign.name` is mutable (renames are
routine) and was the source of 269 duplicated (date, campaign) rows in history.
`campaign.id` is stable for the life of the campaign.

Docs followed (2026-11):
  - Search: https://developers.google.com/google-ads/api/rest/common/search
      POST https://googleads.googleapis.com/v26/customers/{id}/googleAds:search
      body {"query": ...}; response {"results": [...], "nextPageToken": ...}
      (10,000-row pages; `pageSize` is not a valid field on search.)
  - Auth: https://developers.google.com/google-ads/api/rest/auth
      service-account JWT-bearer, scope https://www.googleapis.com/auth/adwords,
      no `sub`, no login-customer-id for direct account access.

Env:
  BQ_PROJECT            (required) e.g. darpa-pipeline
  BQ_DATASET            (required) e.g. darpa
  SECRET_NAME           (required) e.g. darpa-google-ads-key
  CUSTOMER_ID           (required) e.g. REDACTED
  DAYS_BACK             (optional, default 3) size of the refresh window
  REPORT_TIMEZONE       (optional, default America/Los_Angeles) ad-account timezone
  MERGE_RETRIES         (optional, default 4) attempts when the streaming buffer blocks us
  MERGE_RETRY_DELAY_SECONDS (optional, default 60) first backoff delay, doubles
  ADS_API_VERSION       (optional, default v26)

CLI:
  --lookback-days N     overrides DAYS_BACK
  --from YYYY-MM-DD     explicit window start (one-off backfills / verification)
  --to   YYYY-MM-DD     explicit window end (default: today in REPORT_TIMEZONE)
  --assert-only         skip the pull+merge and only run the uniqueness assertion
                        over [from, to] (or the default window)
"""
import argparse
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from zoneinfo import ZoneInfo

import jwt
from google.cloud import bigquery, secretmanager

ADS_API_BASE = "https://googleads.googleapis.com"
TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/adwords"
TABLE = "daily_google_ads"
STAGING_PREFIX = "_stg_google_ads_"
STREAMING_BUFFER_MSG = "streaming buffer"

# Column order is the historical one with campaign_id APPENDED, so positional
# readers of the first six columns keep working. `SELECT *` consumers gain one
# trailing column (documented in ARCHITECTURE.md / setup.md).
TABLE_COLUMNS = ("date", "campaign", "status", "spend", "impressions", "clicks", "campaign_id")

ROW_FIELDS = ("status", "spend", "impressions", "clicks")


def log(msg: str) -> None:
    print(msg, flush=True)


class ConflictingDuplicateError(RuntimeError):
    """Same (date, campaign_id) twice with different numbers — never auto-collapse."""


class DuplicateKeyError(RuntimeError):
    """Post-merge uniqueness assertion failed."""


def get_secret(project_id: str, name: str) -> str:
    """Fetch the latest secret value (the SA JSON key) from Secret Manager.

    Secret Manager reference: projects/{project}/secrets/{name}/versions/latest
    """
    client = secretmanager.SecretManagerServiceClient()
    version = f"projects/{project_id}/secrets/{name}/versions/latest"
    response = client.access_secret_version(request={"name": version})
    return response.payload.data.decode("utf-8")


def mint_token(sa_key: dict, scope: str = SCOPE) -> str:
    """Build an RS256 JWT and exchange it for an access token (jwt-bearer grant)."""
    now = int(time.time())
    claims = {
        "iss": sa_key["client_email"],
        "scope": scope,
        "aud": sa_key.get("token_uri", TOKEN_URI),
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

    req = urllib.request.Request(
        sa_key.get("token_uri", TOKEN_URI),
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        raise RuntimeError(f"token exchange failed ({exc.code}): {detail}") from exc
    if "access_token" not in payload:
        raise RuntimeError(f"token exchange returned no access_token: {payload}")
    return payload["access_token"]


def _ads_post(token: str, url: str, body: dict, retries: int = 4) -> dict:
    """POST JSON to the Google Ads REST API with backoff on 429/5xx."""
    data = json.dumps(body).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        # Documented as inert on this endpoint; sent so proxies that expect the
        # header are satisfied. Never a real credential.
        "developer-token": "dev-token-not-used",
    }
    delay = 2.0
    last_err = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:1500]
            last_err = f"HTTP {exc.code}: {detail}"
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                log(f"  ads api {exc.code}, retry {attempt}/{retries} in {delay:.0f}s")
                time.sleep(delay)
                delay *= 2
                continue
            raise RuntimeError(f"google ads api error on {url}: {last_err}") from exc
        except urllib.error.URLError as exc:
            last_err = f"URLError: {exc}"
            if attempt < retries:
                log(f"  ads api network error, retry {attempt}/{retries} in {delay:.0f}s")
                time.sleep(delay)
                delay *= 2
                continue
            raise RuntimeError(f"google ads api unreachable: {last_err}") from exc
    raise RuntimeError(f"google ads api failed after {retries} attempts: {last_err}")


def fetch_ads_daily(token: str, customer: str, since: str, until: str) -> list[dict]:
    """GAQL query for daily spend per campaign over [since, until] (inclusive)."""
    api_version = os.environ.get("ADS_API_VERSION", "v26")
    cust = customer.replace("-", "").strip()
    url = f"{ADS_API_BASE}/{api_version}/customers/{cust}/googleAds:search"

    query = (
        "SELECT segments.date, campaign.id, campaign.name, campaign.resource_name, "
        "campaign.status, metrics.cost_micros, metrics.impressions, metrics.clicks "
        "FROM campaign "
        f"WHERE segments.date BETWEEN '{since}' AND '{until}'"
    )
    log(f"GAQL: {query}")

    rows: list[dict] = []
    page_token = None
    page = 0
    while True:
        body = {"query": query}
        if page_token:
            body["pageToken"] = page_token
        payload = _ads_post(token, url, body)
        page += 1
        results = payload.get("results", []) or []
        for r in results:
            campaign = r.get("campaign", {}) or {}
            metrics = r.get("metrics", {}) or {}
            row = {
                "date": (r.get("segments", {}) or {}).get("date"),
                "campaign_id": str(campaign.get("id") or "").strip(),
                "campaign": campaign.get("name"),
                "resource_name": campaign.get("resourceName"),
                "status": campaign.get("status"),
                "spend": round(int(metrics.get("costMicros", 0) or 0) / 1_000_000.0, 6),
                "impressions": int(metrics.get("impressions", 0) or 0),
                "clicks": int(metrics.get("clicks", 0) or 0),
            }
            if row["date"] and row["campaign_id"]:
                rows.append(row)
        page_token = payload.get("nextPageToken")
        log(f"  page {page}: {len(results)} rows (total {len(rows)})")
        if not page_token:
            break

    log(
        f"fetched {len(rows)} campaign-days for {since}..{until}; "
        f"spend ${sum(r['spend'] for r in rows):.2f}"
    )
    return rows


def dedupe_rows(rows: list[dict]) -> list[dict]:
    """Collapse fetched rows to one per (date, campaign_id).

    Byte-identical duplicates (the same numbers returned twice, e.g. from an
    overlapping window) are collapsed silently. Two rows with the SAME key but
    DIFFERENT numbers are a real conflict — never silently pick one.
    """
    keyed: dict[tuple, dict] = {}
    conflicts: list[str] = []
    for row in rows:
        key = (row["date"], row["campaign_id"])
        payload = tuple(row[f] for f in ROW_FIELDS)
        prior = keyed.get(key)
        if prior is None:
            keyed[key] = row
            continue
        if tuple(prior[f] for f in ROW_FIELDS) != payload:
            conflicts.append(
                f"{key[0]}/{key[1]} ({row.get('campaign')}): "
                f"{dict(zip(ROW_FIELDS, payload))} vs "
                f"{dict(zip(ROW_FIELDS, tuple(prior[f] for f in ROW_FIELDS)))}"
            )
    if conflicts:
        raise ConflictingDuplicateError(
            f"{len(conflicts)} conflicting duplicate (date, campaign_id) key(s) in the "
            f"API response: " + "; ".join(conflicts[:5])
        )
    deduped = [keyed[k] for k in sorted(keyed)]
    if len(deduped) != len(rows):
        log(f"dedupe: collapsed {len(rows) - len(deduped)} identical duplicate row(s) "
            f"({len(rows)} -> {len(deduped)})")
    else:
        log(f"dedupe: {len(deduped)} row(s), no duplicates in the API response")
    return deduped


def assert_unique(
    client: "bigquery.Client",
    table_id: str,
    since: str,
    until: str,
    max_attempts: int = 6,
    delay_seconds: int = 15,
) -> int:
    """Post-merge guard: the merged window must hold one row per (date, campaign_id).

    Retries briefly because the check can race a concurrent writer; a genuine
    duplicate is permanent and will still be caught on the last attempt.
    """
    sql = f"""
        SELECT COUNT(*) AS n FROM (
          SELECT date, campaign_id
          FROM `{table_id}`
          WHERE date BETWEEN DATE('{since}') AND DATE('{until}')
          GROUP BY date, campaign_id
          HAVING COUNT(*) > 1
        )
    """
    n = None
    for attempt in range(1, max_attempts + 1):
        rows = list(client.query(sql).result())
        n = int(rows[0][0]) if rows else 0
        if n == 0:
            log(f"uniqueness assertion PASSED: 0 duplicate (date, campaign_id) keys "
                f"in {since}..{until} (attempt {attempt}/{max_attempts})")
            return 0
        if attempt < max_attempts:
            log(f"uniqueness assertion found {n} duplicate key(s) on attempt "
                f"{attempt}/{max_attempts} — rechecking in {delay_seconds}s")
            time.sleep(delay_seconds)
    raise DuplicateKeyError(
        f"uniqueness assertion FAILED: {n} duplicate (date, campaign_id) key(s) "
        f"in {table_id} between {since} and {until}"
    )


def upsert_bq(rows: list[dict], project: str, dataset: str) -> int:
    """MERGE rows into `<project>.<dataset>.daily_google_ads` keyed on (date, campaign_id).

    Idempotent: re-running with the same (or newer) numbers refreshes rows in
    place instead of duplicating them. Staged through a short-lived table loaded
    with the Python client so no values are string-interpolated into SQL.
    """
    table_id = f"{project}.{dataset}.{TABLE}"
    if not rows:
        log("upsert: no rows to write; nothing to do")
        return 0

    client = bigquery.Client(project=project)
    schema = [
        bigquery.SchemaField("date", "DATE"),
        bigquery.SchemaField("campaign_id", "STRING"),
        bigquery.SchemaField("campaign", "STRING"),
        # kept in staging only, for traceability; not written to the target
        bigquery.SchemaField("resource_name", "STRING"),
        bigquery.SchemaField("status", "STRING"),
        bigquery.SchemaField("spend", "FLOAT"),
        bigquery.SchemaField("impressions", "INTEGER"),
        bigquery.SchemaField("clicks", "INTEGER"),
    ]

    staging_id = f"{project}.{dataset}.{STAGING_PREFIX}{uuid.uuid4().hex[:12]}"
    job_config = bigquery.LoadJobConfig(
        schema=schema,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )
    try:
        load_job = client.load_table_from_json(rows, staging_id, job_config=job_config)
        load_job.result()
        log(f"staged {len(rows)} rows in {staging_id}")

        merge_sql = f"""
        MERGE `{table_id}` AS T
        USING `{staging_id}` AS S
        ON T.date = S.date AND T.campaign_id = S.campaign_id
        WHEN MATCHED THEN
          UPDATE SET
            T.campaign = S.campaign,
            T.status = S.status,
            T.spend = S.spend,
            T.impressions = S.impressions,
            T.clicks = S.clicks
        WHEN NOT MATCHED THEN
          INSERT ({", ".join(TABLE_COLUMNS)})
          VALUES (S.date, S.campaign, S.status, S.spend, S.impressions, S.clicks,
                  S.campaign_id)
        """

        # BigQuery refuses UPDATE/DELETE over rows still held in a streaming
        # buffer (rows written by the legacy streaming API in the last ~90
        # minutes). Retry with backoff — never rewrite the whole table: a
        # full-table rebuild is how bad history got re-published, and it would
        # drop partitioning.
        attempts = max(1, int(os.environ.get("MERGE_RETRIES", "4")))
        delay = max(1, int(os.environ.get("MERGE_RETRY_DELAY_SECONDS", "60")))
        merge_job = None
        for attempt in range(1, attempts + 1):
            try:
                merge_job = client.query(merge_sql)
                merge_job.result()
                break
            except Exception as exc:  # noqa: BLE001
                if STREAMING_BUFFER_MSG not in str(exc).lower():
                    raise
                if attempt >= attempts:
                    raise RuntimeError(
                        f"MERGE still blocked by the BigQuery streaming buffer after "
                        f"{attempts} attempt(s); leaving the table untouched"
                    ) from exc
                log(f"MERGE blocked by the BigQuery streaming buffer "
                    f"(attempt {attempt}/{attempts}) — retrying in {delay}s")
                time.sleep(delay)
                delay *= 2

        stats = getattr(merge_job, "dml_stats", None)
        inserted = getattr(stats, "inserted_row_count", None) if stats else None
        updated = getattr(stats, "updated_row_count", None) if stats else None
        log(f"MERGE done keyed on (date, campaign_id): inserted={inserted} "
            f"updated={updated} (source rows={len(rows)})")
    finally:
        client.delete_table(staging_id, not_found_ok=True)

    return len(rows)


def resolve_window(lookback_days: int, tz_name: str) -> tuple[str, str]:
    """Window in the Google Ads ACCOUNT timezone (America/Los_Angeles by default).

    The account reports in Pacific; computing the window in UTC would ask for a
    day that does not exist yet locally and shift the recent days by one.
    """
    today = datetime.datetime.now(ZoneInfo(tz_name)).date()
    start = today - datetime.timedelta(days=max(0, lookback_days))
    return start.isoformat(), today.isoformat()


def main() -> None:
    parser = argparse.ArgumentParser(description="Google Ads daily spend -> BigQuery")
    parser.add_argument("--lookback-days", type=int, default=None,
                        help="size of the refresh window in days (default DAYS_BACK=3)")
    parser.add_argument("--from", dest="date_from", default=None,
                        help="explicit window start (YYYY-MM-DD)")
    parser.add_argument("--to", dest="date_to", default=None,
                        help="explicit window end (YYYY-MM-DD, default today in REPORT_TIMEZONE)")
    parser.add_argument("--assert-only", action="store_true",
                        help="skip pull+merge; only run the uniqueness assertion")
    args = parser.parse_args()

    project = os.environ["BQ_PROJECT"]        # darpa-pipeline
    dataset = os.environ["BQ_DATASET"]        # darpa
    tz_name = os.environ.get("REPORT_TIMEZONE", "America/Los_Angeles")
    days_back = args.lookback_days if args.lookback_days is not None else int(
        os.environ.get("DAYS_BACK", "3"))

    default_start, default_end = resolve_window(days_back, tz_name)
    since = args.date_from or default_start
    until = args.date_to or default_end
    table_id = f"{project}.{dataset}.{TABLE}"

    if args.assert_only:
        client = bigquery.Client(project=project)
        assert_unique(client, table_id, since, until)
        log(f"SUCCESS: uniqueness assertion clean for {since}..{until}")
        return

    secret = os.environ["SECRET_NAME"]        # darpa-google-ads-key
    customer = os.environ["CUSTOMER_ID"]      # REDACTED

    sa_key = json.loads(get_secret(project, secret))
    log(f"loaded secret {secret} for {sa_key.get('client_email')}")

    token = mint_token(sa_key, SCOPE)

    log(f"window {since}..{until} ({days_back} day lookback, tz {tz_name})")
    fetched = fetch_ads_daily(token, customer, since, until)
    rows = dedupe_rows(fetched)
    written = upsert_bq(rows, project, dataset)

    client = bigquery.Client(project=project)
    assert_unique(client, table_id, since, until)

    log(f"SUCCESS: {written} campaign-day rows merged into {table_id} "
        f"(keyed on date+campaign_id), window {since}..{until} unique")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - surface the failure in Cloud Run logs
        log(f"FAILED: {type(exc).__name__}: {exc}")
        sys.exit(1)

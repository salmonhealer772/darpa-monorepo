"""
darpa-meta-loader — hourly Meta (Facebook/Instagram) spend → BigQuery.

Flow:
  1. Read the Meta system-user token from Secret Manager (SECRET_NAME env).
  2. Pull the last N days (default 3) of `insights` (spend, impressions, clicks)
     via Graph v26.0 with an explicit `time_range` (NOT date_preset).
  3. MERGE into BigQuery `darpa.daily_meta` keyed on (date, account_id).
  4. Gap-heal: scan the trailing GAP_HEAL_DAYS for days missing from an active
     stretch (a hole wider than the 3-day refresh window, e.g. after an outage)
     and re-pull exactly those days, in chunks of at most 90 days, asserting the
     API answered for each chunk.
  5. Uniqueness guard: after the MERGEs, assert no (date, account_id) duplicate
     exists in the scan window (the MERGE key has no unique constraint behind it,
     so a concurrent run could otherwise silently re-introduce duplicates).

Why gap detection is not just "day is absent":
  Meta returns NO row for a $0 day, so a paused campaign looks identical to an
  outage from the data side. Detection therefore only flags *interior* holes —
  a run of missing days bracketed by days that do have delivery, no longer than
  GAP_MAX_RUN_DAYS. Longer absences are campaign pauses / off-season, and the
  49-day silence after 2026-09-30 is genuine winter $0, not data loss.
  For a one-off recovery you can point the loader at a table that holds the
  expected delivery calendar (GAP_RECONCILE_TABLE, e.g. a full-history capture
  in staging); then every expected-but-absent day is healed and a chunk that
  comes back empty is a hard error.

Env:
  BQ_PROJECT            (required) e.g. darpa-pipeline
  BQ_DATASET            (required) e.g. darpa
  SECRET_NAME           (required) e.g. darpa-meta-token
  AD_ACCOUNT_ID         (required) e.g. act_REDACTED
  LOOKBACK_DAYS         (optional, default 3) size of the refresh window
  REPORT_TIMEZONE       (optional, default America/Los_Angeles) ad-account timezone
  GRAPH_VERSION         (optional, default v26.0)
  GAP_HEAL_DAYS         (optional, default 90) how far back the gap scan reaches
  GAP_MAX_RUN_DAYS      (optional, default 14) longest missing run still treated
                        as an interior hole rather than a paused campaign
  GAP_RECENT_SKIP_DAYS  (optional, default 3) leave the newest days to the normal
                        refresh window (today's number is still moving)
  GAP_RECONCILE_TABLE   (optional) project.dataset.table of expected delivery days

CLI:
  --lookback-days N     overrides LOOKBACK_DAYS (one-off backfills / verification)
  --gap-heal-days N     overrides GAP_HEAL_DAYS (0 or --no-gap-heal disables)
  --reconcile-table T   overrides GAP_RECONCILE_TABLE
  --no-gap-heal         skip the gap-heal pass entirely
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

from google.api_core.exceptions import BadRequest
from google.cloud import bigquery, secretmanager

TABLE = "daily_meta"
FIELDS = "spend,impressions,clicks"
STREAMING_BUFFER_MSG = "streaming buffer"
# The Graph API answers HTTP 200 with `data: []` for ranges that are too wide
# (and for a 37-month-plus lookback). Never ask for more than this at once.
MAX_CHUNK_DAYS = 90

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("darpa-meta-loader")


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


def fetch_meta_daily(token: str, ad_account: str, since: str, until: str) -> list[dict]:
    """Pull daily insights from the Meta Marketing API (Graph v26.0).

    GET /v26.0/{ad_account}/insights?fields=spend,impressions,clicks
        &time_range={"since":"YYYY-MM-DD","until":"YYYY-MM-DD"}&time_increment=1&level=account
    """
    graph_version = os.environ.get("GRAPH_VERSION", "v26.0")
    params = {
        "fields": FIELDS,
        "level": "account",
        "time_increment": "1",
        # explicit time_range — date_preset=maximum is unreliable (see ARCHITECTURE.md)
        "time_range": json.dumps({"since": since, "until": until}, separators=(",", ":")),
        "access_token": token,
    }
    url = f"https://graph.facebook.com/{graph_version}/{ad_account}/insights?" + urllib.parse.urlencode(params)
    log.info("GET graph %s %s insights since=%s until=%s", graph_version, ad_account, since, until)

    by_key: dict[tuple[str, str], dict] = {}
    pages = 0
    while url:
        pages += 1
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.load(response)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"Meta Graph API HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Meta Graph API unreachable: {exc}") from exc

        if "error" in payload:
            raise RuntimeError(f"Meta Graph API error: {json.dumps(payload['error'])}")

        for item in payload.get("data", []):
            day = item.get("date_start") or item.get("date_stop")
            if not day:
                continue
            if not (since <= day <= until):
                continue
            by_key[(day, ad_account)] = {
                "date": day,
                "spend": float(item.get("spend") or 0.0),
                "impressions": int(item.get("impressions") or 0),
                "clicks": int(item.get("clicks") or 0),
                "account_id": ad_account,
            }

        url = (payload.get("paging") or {}).get("next")

    rows = [by_key[k] for k in sorted(by_key)]
    log.info("meta returned %d daily row(s) across %d page(s)", len(rows), pages)
    return rows


MERGE_SQL = """
MERGE `{table}` AS T
USING (
  SELECT
    DATE(JSON_VALUE(r, '$.date'))                AS date,
    CAST(JSON_VALUE(r, '$.spend') AS FLOAT64)    AS spend,
    CAST(JSON_VALUE(r, '$.impressions') AS INT64) AS impressions,
    CAST(JSON_VALUE(r, '$.clicks') AS INT64)     AS clicks,
    JSON_VALUE(r, '$.account_id')                AS account_id
  FROM UNNEST(JSON_QUERY_ARRAY(PARSE_JSON(@rows_json))) AS r
) AS S
ON T.date = S.date AND T.account_id = S.account_id
WHEN MATCHED THEN
  UPDATE SET spend = S.spend, impressions = S.impressions, clicks = S.clicks
WHEN NOT MATCHED THEN
  INSERT (date, spend, impressions, clicks, account_id)
  VALUES (S.date, S.spend, S.impressions, S.clicks, S.account_id)
"""


def upsert_bq(rows: list[dict], project: str, dataset: str) -> int:
    """MERGE rows into darpa.daily_meta keyed on (date, account_id). Idempotent."""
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


def _today() -> datetime.date:
    tz_name = os.environ.get("REPORT_TIMEZONE", "America/Los_Angeles")
    return datetime.datetime.now(ZoneInfo(tz_name)).date()


def _resolve_window(lookback_days: int) -> tuple[str, str]:
    today = _today()
    since = today - datetime.timedelta(days=max(0, lookback_days))
    return since.isoformat(), today.isoformat()


# --------------------------------------------------------------------------- #
# Gap healing
# --------------------------------------------------------------------------- #

def _table_dates(client: bigquery.Client, table: str, since: datetime.date,
                 until: datetime.date) -> set[datetime.date]:
    """Distinct dates already present in the warehouse for [since, until]."""
    sql = f"SELECT DISTINCT date FROM `{table}` WHERE date BETWEEN @since AND @until"
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("since", "DATE", since),
            bigquery.ScalarQueryParameter("until", "DATE", until),
        ]
    )
    return {row["date"] for row in client.query(sql, job_config=job_config).result()}


def _reconcile_dates(client: bigquery.Client, table: str, since: datetime.date,
                     until: datetime.date) -> set[datetime.date]:
    """Expected delivery dates, from a full-history capture held in staging."""
    sql = f"SELECT DISTINCT date FROM `{table}` WHERE date BETWEEN @since AND @until"
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("since", "DATE", since),
            bigquery.ScalarQueryParameter("until", "DATE", until),
        ]
    )
    return {row["date"] for row in client.query(sql, job_config=job_config).result()}


def _runs(days: list[datetime.date]) -> list[list[datetime.date]]:
    """Group a sorted day list into contiguous runs."""
    out: list[list[datetime.date]] = []
    for day in days:
        if out and day - out[-1][-1] == datetime.timedelta(days=1):
            out[-1].append(day)
        else:
            out.append([day])
    return out


def detect_gaps(present: set[datetime.date], window_start: datetime.date,
                window_end: datetime.date, max_run_days: int
                ) -> list[list[datetime.date]]:
    """Interior holes: missing runs bracketed by delivery, shorter than a pause.

    A run counts only when the day before it and the day after it both have
    delivery: that is a hole inside an active stretch, not the front of history
    and not an off-season gap. Runs longer than `max_run_days` are campaign
    pauses (Meta emits no row at all for a $0 day) and are left alone.
    """
    missing = [
        window_start + datetime.timedelta(days=offset)
        for offset in range((window_end - window_start).days + 1)
        if (window_start + datetime.timedelta(days=offset)) not in present
    ]
    holes = []
    for run in _runs(missing):
        left = run[0] - datetime.timedelta(days=1)
        right = run[-1] + datetime.timedelta(days=1)
        if left in present and right in present and len(run) <= max_run_days:
            holes.append(run)
    return holes


def detect_expected_gaps(expected: set[datetime.date], present: set[datetime.date],
                         window_start: datetime.date, window_end: datetime.date
                         ) -> list[list[datetime.date]]:
    """Every expected delivery day that the warehouse does not hold."""
    missing = sorted(
        day for day in expected - present if window_start <= day <= window_end
    )
    return _runs(missing)


def chunk_runs(runs: list[list[datetime.date]], max_days: int = MAX_CHUNK_DAYS
               ) -> list[list[datetime.date]]:
    """Split day runs into API-safe chunks of at most `max_days` days."""
    chunks: list[list[datetime.date]] = []
    for run in runs:
        for i in range(0, len(run), max_days):
            chunks.append(run[i:i + max_days])
    return chunks


def assert_unique(client: bigquery.Client, table: str, since: datetime.date,
                  until: datetime.date) -> None:
    """Fail loudly if (date, account_id) is duplicated in the window."""
    sql = f"""
    SELECT COUNT(*) AS dupes FROM (
      SELECT date, account_id FROM `{table}`
      WHERE date BETWEEN @since AND @until
      GROUP BY date, account_id HAVING COUNT(*) > 1
    )
    """
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("since", "DATE", since),
            bigquery.ScalarQueryParameter("until", "DATE", until),
        ]
    )
    dupes = next(iter(client.query(sql, job_config=job_config).result()))["dupes"]
    if dupes:
        raise RuntimeError(
            f"uniqueness check FAILED: {dupes} duplicated (date, account_id) key(s) "
            f"in `{table}` between {since} and {until}"
        )
    log.info("uniqueness check passed: 0 duplicated (date, account_id) key(s) in "
             "%s between %s and %s", table, since, until)


def heal_gaps(token: str, ad_account: str, project: str, dataset: str,
              scan_days: int, max_run_days: int, recent_skip_days: int,
              reconcile_table: str | None) -> int:
    """Re-pull days missing from an active stretch of the trailing window."""
    if scan_days <= 0:
        log.info("gap-heal disabled (scan window 0 days)")
        return 0

    today = _today()
    window_end = today - datetime.timedelta(days=max(0, recent_skip_days))
    window_start = today - datetime.timedelta(days=scan_days)
    if window_start > window_end:
        log.info("gap-heal: scan window empty (%s → %s)", window_start, window_end)
        return 0

    client = bigquery.Client(project=project)
    table = f"{project}.{dataset}.{TABLE}"
    present = _table_dates(client, table, datetime.date(2000, 1, 1), today)

    if reconcile_table:
        expected = _reconcile_dates(client, reconcile_table, window_start, window_end)
        runs = detect_expected_gaps(expected, present, window_start, window_end)
        mode = f"reconcile({reconcile_table})"
    else:
        runs = detect_gaps(present, window_start, window_end, max_run_days)
        mode = f"interior-hole(max run {max_run_days}d)"

    missed = sum(len(r) for r in runs)
    log.info(
        "gap-heal scan %s → %s (%d days) [%s]: %d missing day(s) in %d run(s)",
        window_start, window_end, (window_end - window_start).days + 1, mode, missed, len(runs),
    )
    if not missed:
        log.info("gap-heal: nothing missing — no action")
        return 0

    healed_days = 0
    merged_rows = 0
    for chunk in chunk_runs(runs):
        chunk_start, chunk_end = chunk[0], chunk[-1]
        wanted = {d.isoformat() for d in chunk}
        api_rows = fetch_meta_daily(token, ad_account, chunk_start.isoformat(), chunk_end.isoformat())
        rows = [r for r in api_rows if r["date"] in wanted]

        if not rows:
            # A $0 day has no row at all in the API. With a reconciliation
            # calendar we know these days carried delivery, so emptiness means
            # the pull is broken, not that the day was quiet.
            message = (f"gap-heal chunk {chunk_start} → {chunk_end} ({len(chunk)} day(s), "
                       f"{', '.join(sorted(wanted)[:6])}...) came back EMPTY from Meta")
            if reconcile_table:
                raise RuntimeError(message + " — expected delivery per the reconciliation table")
            log.warning(message + " — treating as a quiet stretch (no delivery, not a defect)")
            continue

        got = {r["date"] for r in rows}
        still_missing = sorted(wanted - got)
        spend = sum(r["spend"] for r in rows)
        log.info(
            "gap-heal chunk %s → %s: re-pulled %d/%d missing day(s), spend $%.2f%s",
            chunk_start, chunk_end, len(rows), len(chunk), spend,
            f", no delivery for {still_missing}" if still_missing else "",
        )
        for r in rows[:6]:
            log.info("  healed %s: spend=%.2f impressions=%d clicks=%d",
                     r["date"], r["spend"], r["impressions"], r["clicks"])

        merged = upsert_bq(rows, project, dataset)
        healed_days += len(rows)
        merged_rows += merged

    if reconcile_table and healed_days == 0:
        raise RuntimeError(
            f"gap-heal found {missed} expected day(s) but the API returned none of them — "
            "refusing to report a heal that did not happen"
        )

    log.info("gap-heal complete: %d day(s) re-pulled, %d row(s) merged into %s",
             healed_days, merged_rows, table)
    return merged_rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Meta daily spend → BigQuery")
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=int(os.environ.get("LOOKBACK_DAYS", "3")),
        help="size of the refresh window in days (default 3)",
    )
    parser.add_argument(
        "--gap-heal-days",
        type=int,
        default=int(os.environ.get("GAP_HEAL_DAYS", "90")),
        help="how far back to look for missing days (default 90; 0 disables)",
    )
    parser.add_argument(
        "--reconcile-table",
        default=os.environ.get("GAP_RECONCILE_TABLE") or None,
        help="project.dataset.table holding the expected delivery calendar",
    )
    parser.add_argument(
        "--no-gap-heal",
        action="store_true",
        help="skip the gap-heal pass (normal refresh window only)",
    )
    args = parser.parse_args()

    project = os.environ["BQ_PROJECT"]          # darpa-pipeline
    dataset = os.environ["BQ_DATASET"]          # darpa
    secret = os.environ["SECRET_NAME"]          # darpa-meta-token
    ad_account = os.environ["AD_ACCOUNT_ID"]    # act_REDACTED

    token = get_secret(project, secret)
    since, until = _resolve_window(args.lookback_days)
    log.info("window %s → %s (%d day lookback)", since, until, args.lookback_days)

    rows = fetch_meta_daily(token, ad_account, since, until)
    affected = upsert_bq(rows, project, dataset)
    log.info("normal refresh: %d row(s) fetched, %d row(s) merged", len(rows), affected)

    scan_days = 0 if args.no_gap_heal else args.gap_heal_days
    heal_gaps(
        token=token,
        ad_account=ad_account,
        project=project,
        dataset=dataset,
        scan_days=scan_days,
        max_run_days=int(os.environ.get("GAP_MAX_RUN_DAYS", "14")),
        recent_skip_days=int(os.environ.get("GAP_RECENT_SKIP_DAYS", "3")),
        reconcile_table=args.reconcile_table,
    )

    # Guard against the duplicate class of defect (MERGE has no unique constraint
    # behind it, so a concurrent execution can still produce a dup key silently).
    client = bigquery.Client(project=project)
    today = _today()
    window = max(scan_days, args.lookback_days, 1)
    assert_unique(
        client,
        f"{project}.{dataset}.{TABLE}",
        today - datetime.timedelta(days=window),
        today,
    )

    log.info("done")


if __name__ == "__main__":
    main()

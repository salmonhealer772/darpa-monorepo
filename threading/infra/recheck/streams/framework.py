"""Shared Google Ads -> BigQuery stream framework (DARPA attribution recheck).

Frozen contract: every `streams/*.py` module imports `Stream` + `run_streams`
from here. One stream = one queryable Google Ads resource = one BigQuery table
in the `google_ads` dataset, MERGE-written on its merge keys so re-running the
job never duplicates rows.

Read-only against the Ads account: only `googleAds:searchStream` POSTs.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import uuid
from dataclasses import dataclass, field

import requests

CUSTOMER_ID = "REDACTED"
DEFAULT_PROJECT = "darpa-pipeline"
DATASET = "google_ads"

ADS_API_VERSION = os.environ.get("ADS_API_VERSION", "v23")
ADS_SCOPE = "https://www.googleapis.com/auth/adwords"
SA_KEY = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "/secrets/ads-key.json")
BQ_LOCATION = os.environ.get("BQ_LOCATION", "US")


def log(msg: str = "") -> None:
    print(msg, flush=True)


@dataclass
class Stream:
    """One Google Ads resource -> one BigQuery table."""

    name: str
    table: str                      # full BQ ref, e.g. "google_ads.click_view"
    mode: str                       # "snapshot" | "ranged" | "single_day"
    query: str                      # GAQL
    schema: list                    # [(column, BQ type, "REQUIRED"|"NULLABLE"), ...]
    merge_keys: list                # column names that identify a row
    days: int = 30
    defaults: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- Ads
_TOKEN: str | None = None


def ads_token() -> str:
    """Bearer token for the Ads API.

    Reuses `main.ads_token()` from the job module when it is importable (same
    service-account key at /secrets/ads-key.json, adwords scope), and only
    replicates that logic when it is not.
    """
    global _TOKEN
    if _TOKEN:
        return _TOKEN

    token = None
    for mod_name in ("main", "__main__"):
        mod = sys.modules.get(mod_name)
        fn = getattr(mod, "ads_token", None) if mod is not None else None
        if callable(fn):
            try:
                token = fn()
            except Exception as exc:  # fall through to local auth
                log(f"[framework] {mod_name}.ads_token failed: {type(exc).__name__}")
            break
    if not token:
        from google.auth.transport.requests import Request as AuthRequest
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_file(
            SA_KEY, scopes=[ADS_SCOPE])
        creds.refresh(AuthRequest())
        token = creds.token
    _TOKEN = token
    return _TOKEN


def _post_search(query: str) -> requests.Response:
    url = (f"https://googleads.googleapis.com/{ADS_API_VERSION}/customers/"
           f"{CUSTOMER_ID}/googleAds:searchStream")
    return requests.post(
        url,
        headers={"Authorization": f"Bearer {ads_token()}",
                 "Content-Type": "application/json"},
        json={"query": query},
        timeout=180,
    )


def ads_search(query: str) -> list[dict]:
    """Run GAQL via googleAds:searchStream and return the raw resource dicts."""
    try:
        resp = _post_search(query)
    except Exception as exc:
        log(f"[framework] ERROR Google Ads request failed: {type(exc).__name__}: {exc}")
        raise
    if resp.status_code == 401:  # cached token expired -> refresh once
        globals()["_TOKEN"] = None
        resp = _post_search(query)
    if resp.status_code != 200:
        raise RuntimeError(
            f"Google Ads API HTTP {resp.status_code}: {resp.text[:800]}")
    rows: list[dict] = []
    for chunk in resp.json() or []:
        rows.extend(chunk.get("results") or [])
    return rows


# ---------------------------------------------------------------------- shaping
_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")


def _snake(name: str) -> str:
    return _CAMEL_BOUNDARY.sub("_", name).lower().replace("-", "_")


def _flatten(obj: dict, prefix: tuple = ()) -> dict:
    """{'clickView': {'gclid': 'x'}} -> {'click_view_gclid': 'x'}"""
    flat: dict = {}
    if not isinstance(obj, dict):
        return flat
    for key, value in obj.items():
        path = prefix + (_snake(str(key)),)
        if isinstance(value, dict):
            if value:
                flat.update(_flatten(value, path))
            else:
                flat["_".join(path)] = None
        else:
            flat["_".join(path)] = value
    return flat


def _resolve(flat: dict, column: str):
    """Map a schema column name onto a flattened GAQL field path.

    Exact full path wins; otherwise the shallowest path ending in "_<column>",
    so `gclid` finds `click_view_gclid` and `date` finds `segments_date`.
    """
    if column in flat:
        return flat[column]
    suffix = "_" + column
    hits = [k for k in flat if k.endswith(suffix)]
    if not hits:
        return None
    hits.sort(key=lambda k: (k.count("_"), len(k)))
    return flat[hits[0]]


def _coerce(value, bq_type: str):
    t = (bq_type or "STRING").upper()
    if value is None:
        return None
    if t in ("INT64", "INTEGER", "INT"):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    if t in ("FLOAT64", "FLOAT", "NUMERIC", "BIGNUMERIC"):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if t in ("BOOL", "BOOLEAN"):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("true", "1", "yes")
    if t == "DATE":
        return str(value)[:10]
    if isinstance(value, str):
        return value
    return json.dumps(value, default=str, sort_keys=True)


def _shape(stream: Stream, raw: dict, now_iso: str) -> dict:
    flat = _flatten(raw)
    types = {col: bq_type for col, bq_type, _mode in stream.schema}
    row: dict = {}
    for col, bq_type, _mode in stream.schema:
        row[col] = _coerce(_resolve(flat, col), bq_type)
    # Defaults fill columns the resource does not return (and back up customer_id).
    for col, value in (stream.defaults or {}).items():
        if col in types and row.get(col) is None:
            row[col] = _coerce(value, types[col])
    row["customer_id"] = str((stream.defaults or {}).get("customer_id") or CUSTOMER_ID)
    row["last_seen_at"] = now_iso
    return row


def _dedupe(rows: list[dict], keys: list[str]) -> list[dict]:
    """One row per merge key (last wins) so MERGE cannot match twice."""
    seen: dict = {}
    for row in rows:
        seen[tuple(row.get(k) for k in keys)] = row
    return list(seen.values())


# ---------------------------------------------------------------------- queries
def _queries(stream: Stream) -> list[str]:
    if stream.mode == "snapshot":
        return [stream.query]
    if stream.mode == "ranged":
        query = stream.query.replace("{days}", str(stream.days))
        return [query]
    if stream.mode == "single_day":
        # click_view rejects range filters (EXPECTED_FILTER_ON_A_SINGLE_DAY),
        # so walk yesterday .. today-days and run one query per day.
        today = dt.datetime.now(dt.timezone.utc).date()
        out = []
        for offset in range(1, stream.days + 1):
            day = (today - dt.timedelta(days=offset)).isoformat()
            out.append(stream.query
                       .replace("'{day}'", f"'{day}'")
                       .replace("{day}", day))
        return out
    raise ValueError(f"stream {stream.name!r}: unknown mode {stream.mode!r}")


# ---------------------------------------------------------------------- BigQuery
def bq_client(project: str = DEFAULT_PROJECT):
    from google.cloud import bigquery
    from google.oauth2 import service_account

    creds_file = os.environ.get("BQ_CREDENTIALS_FILE") or SA_KEY
    if creds_file and os.path.exists(creds_file):
        creds = service_account.Credentials.from_service_account_file(
            creds_file, scopes=["https://www.googleapis.com/auth/bigquery"])
    else:
        import google.auth
        creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/bigquery"])
    return bigquery.Client(project=project, credentials=creds)


def _ensure_table(client, table_fq: str, fields, description: str = ""):
    from google.cloud import bigquery

    dataset_fq = table_fq.rsplit(".", 1)[0]
    client.create_dataset(bigquery.Dataset(dataset_fq), exists_ok=True)
    table = bigquery.Table(table_fq, schema=fields)
    if description:
        table.description = description
    client.create_table(table, exists_ok=True)


def _merge(client, table_fq: str, stream: Stream, rows: list[dict],
           fields, columns: list[str]) -> None:
    from google.cloud import bigquery

    staging = f"{table_fq}__stg_{uuid.uuid4().hex[:8]}"
    job_config = bigquery.LoadJobConfig(
        schema=fields, write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE)
    try:
        client.load_table_from_json(rows, staging, job_config=job_config).result()
        on_clause = " AND ".join(
            f"T.`{key}` IS NOT DISTINCT FROM S.`{key}`" for key in stream.merge_keys)
        insert_cols = ", ".join(f"`{c}`" for c in columns)
        insert_vals = ", ".join(f"S.`{c}`" for c in columns)
        update_cols = [c for c in columns if c not in stream.merge_keys]
        sql = [f"MERGE `{table_fq}` T USING `{staging}` S ON {on_clause}"]
        if update_cols:
            sql.append("WHEN MATCHED THEN UPDATE SET "
                       + ", ".join(f"`{c}` = S.`{c}`" for c in update_cols))
        sql.append(f"WHEN NOT MATCHED THEN INSERT ({insert_cols}) "
                   f"VALUES ({insert_vals})")
        job = client.query("\n".join(sql))
        job.result()
        log(f"[framework] {stream.name}: merged {len(rows)} row(s) "
            f"(dml affected {job.num_dml_affected_rows})")
    finally:
        client.delete_table(staging, not_found_ok=True)


def run_streams(streams: list[Stream], project: str = DEFAULT_PROJECT) -> dict:
    """Run every stream, MERGE into `google_ads`, and never let one kill the run."""
    from google.cloud import bigquery

    client = bq_client(project)
    result: dict = {}
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

    for stream in streams:
        table_fq = f"{project}.{stream.table}"
        try:
            fields = [bigquery.SchemaField(col, bq_type, mode=mode)
                      for col, bq_type, mode in stream.schema]
            names = [f.name for f in fields]
            if "customer_id" not in names:
                fields.append(bigquery.SchemaField("customer_id", "STRING",
                                                   mode="REQUIRED"))
            if "last_seen_at" not in names:
                fields.append(bigquery.SchemaField("last_seen_at", "TIMESTAMP",
                                                   mode="REQUIRED"))
            columns = [f.name for f in fields]
            _ensure_table(
                client, table_fq, fields,
                description=(f"Google Ads {stream.name} stream ({stream.mode}); "
                             f"MERGE-idempotent on {', '.join(stream.merge_keys)}. "
                             "Source: googleAds:searchStream."))

            raw_rows: list[dict] = []
            queries = _queries(stream)
            for query in queries:
                raw_rows.extend(ads_search(query))

            if not raw_rows:
                log(f"[framework] {stream.name}: 0 rows (empty result, table kept)")
                result[stream.name] = 0
                continue

            shaped = _dedupe([_shape(stream, raw, now_iso) for raw in raw_rows],
                             stream.merge_keys)
            kept = [r for r in shaped
                    if all(r.get(k) is not None for k in stream.merge_keys)]
            if len(kept) != len(shaped):
                log(f"[framework] {stream.name}: dropped "
                    f"{len(shaped) - len(kept)} row(s) with a null merge key")
            if not kept:
                log(f"[framework] {stream.name}: 0 usable rows after shaping")
                result[stream.name] = 0
                continue

            _merge(client, table_fq, stream, kept, fields, columns)
            result[stream.name] = len(kept)
            log(f"[framework] {stream.name}: {len(kept)} row(s) written "
                f"from {len(queries)} quer{'y' if len(queries) == 1 else 'ies'}")
        except Exception as exc:  # one bad resource must not kill the run
            log(f"[framework] ERROR {stream.name}: {type(exc).__name__}: {exc}")
            result[stream.name] = 0

    return result

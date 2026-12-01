"""BigQuery side of the Close loader — one generic MERGE helper, no per-object SQL.

Every object module hands this file a schema tuple ``(name, type)`` and a key
tuple; this file builds the idempotent MERGE, keeps the table's columns in step
with the declared schema, and asserts the key stayed unique after the write.

Design rules encoded here (all of them non-negotiable for this pipeline):

  * **One row per key, forever.** Rows ride in as a single JSON string chunk and
    are MERGEd on the declared key, so re-runs update instead of appending.
  * **A key twice with different values is an error**, never a silent pick —
    ``dedupe_rows`` raises ``ConflictingDuplicateError``.
  * **Columns are added, never dropped or retyped.** ``ensure_table`` creates a
    missing table and, on an existing one, ADDs only the columns it is missing
    (``ADD COLUMN IF NOT EXISTS``). An existing column whose type disagrees with
    the declaration is reported as a warning, never altered behind the operator's
    back.
  * **Chunks.** The BigQuery jobs.insert body is capped (~10 MB), so a full pull
    (12k leads with contacts inline) cannot ride one ``@rows_json`` parameter.
    A chunk respects a row COUNT and a BYTE budget (see MERGE_MAX_BYTES).
  * **Wide tables are staged, not chunk-MERGEd.** One MERGE per chunk is fine
    for a handful of chunks; /event/ rows average 47 KB, so its 37k-row feed
    would need ~290 MERGE statements (measured: ~20s each, over an hour). Above
    MERGE_STAGE_AFTER_CHUNKS the rows are written to a staging table with a load
    job and merged once — same idempotent MERGE, one statement.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
import uuid

from google.api_core.exceptions import BadRequest, NotFound
from google.cloud import bigquery

STREAMING_BUFFER_MSG = "streaming buffer"

# The BigQuery jobs.insert request body is capped at 10 MB, and every chunk
# rides in ONE @rows_json STRING parameter. A row count alone is therefore not a
# safe chunk boundary: lead rows are ~2 KB but /event/ rows carry the object's
# full JSON (measured: 47 KB average, 420 KB max), so MERGE_CHUNK_SIZE=1000 is
# a ~47 MB request — rejected outright. Chunks are packed to fit BOTH budgets.
MERGE_MAX_BYTES_DEFAULT = 6_000_000

# One MERGE statement per chunk costs ~20s (DML is heavy). Above this many
# chunks the loader stages instead: write the rows, load them into
# `<table>__stage` with a load job, MERGE once, drop the staging table.
MERGE_STAGE_AFTER_CHUNKS_DEFAULT = 20

log = logging.getLogger("darpa-close-loader")


class ConflictingDuplicateError(RuntimeError):
    """Same MERGE key twice with different values — never auto-collapse."""


class DuplicateKeyError(RuntimeError):
    """Post-merge uniqueness assertion failed."""


# --------------------------------------------------------------------------- #
# Dedupe
# --------------------------------------------------------------------------- #

def dedupe_rows(rows: list[dict], key_columns: tuple[str, ...],
                label: str = "") -> list[dict]:
    """Collapse rows on the MERGE key.

    Identical duplicates (same key, same payload) collapse silently. A key that
    appears twice with DIFFERENT values means the source contradicts itself —
    raise rather than pick one.
    """
    payload_columns = [c for c in rows[0] if c != "ingested_at"] if rows else []
    keyed: dict[tuple, dict] = {}
    conflicts: list[str] = []
    for row in rows:
        key = tuple(row.get(c) for c in key_columns)
        prior = keyed.get(key)
        if prior is None:
            keyed[key] = row
            continue
        if tuple(prior.get(c) for c in payload_columns) != tuple(row.get(c) for c in payload_columns):
            conflicts.append(f"{key}: differs from an earlier occurrence")
    if conflicts:
        raise ConflictingDuplicateError(
            f"{len(conflicts)} conflicting duplicate {key_columns} key(s) in {label}: "
            + "; ".join(conflicts[:5])
        )
    deduped = [keyed[k] for k in sorted(keyed, key=lambda k: tuple(str(p) for p in k))]
    if len(deduped) != len(rows):
        log.info("%s dedupe: collapsed %d identical duplicate row(s) (%d -> %d)",
                 label, len(rows) - len(deduped), len(rows), len(deduped))
    else:
        log.info("%s dedupe: %d row(s), no duplicate keys in the fetched set",
                 label, len(deduped))
    return deduped


# --------------------------------------------------------------------------- #
# SQL generation
# --------------------------------------------------------------------------- #

def schema_fields(schema) -> list[bigquery.SchemaField]:
    return [bigquery.SchemaField(name, typ) for name, typ in schema]


def select_expression(name: str, typ: str) -> str:
    """JSON -> typed column. Rows arrive as a STRING parameter (see upsert_bq)."""
    raw = f"JSON_VALUE(r, '$.{name}')"
    if typ == "STRING":
        return raw
    if typ == "INT64":
        return f"CAST({raw} AS INT64)"
    if typ == "FLOAT64":
        return f"CAST({raw} AS FLOAT64)"
    if typ == "BOOL":
        return f"CAST({raw} AS BOOL)"
    if typ == "DATE":
        return f"DATE({raw})"
    if typ == "TIMESTAMP":
        return f"TIMESTAMP({raw})"
    raise ValueError(f"unsupported column type {typ!r} for {name}")


def build_merge_sql(table: str, schema, key_columns: tuple[str, ...]) -> str:
    columns = [name for name, _ in schema]
    select = ",\n    ".join(
        f"{select_expression(name, typ)} AS {name}" for name, typ in schema
    )
    on = " AND ".join(f"T.{c} = S.{c}" for c in key_columns)
    updates = ", ".join(f"{c} = S.{c}" for c in columns if c not in key_columns)
    insert_columns = ", ".join(columns)
    insert_values = ", ".join(f"S.{c}" for c in columns)
    return f"""
MERGE `{table}` AS T
USING (
  SELECT
    {select}
  FROM UNNEST(JSON_QUERY_ARRAY(PARSE_JSON(@rows_json))) AS r
) AS S
ON {on}
WHEN MATCHED THEN
  UPDATE SET {updates}
WHEN NOT MATCHED THEN
  INSERT ({insert_columns})
  VALUES ({insert_values})
"""


# --------------------------------------------------------------------------- #
# Table + schema reconciliation
# --------------------------------------------------------------------------- #

# BigQuery reports legacy type names; the loader declares the modern ones.
_TYPE_ALIASES = {
    "INTEGER": "INT64",
    "FLOAT": "FLOAT64",
    "BOOLEAN": "BOOL",
}


def _canonical_type(typ: str) -> str:
    return _TYPE_ALIASES.get(str(typ).upper(), str(typ).upper())


def missing_columns(schema, existing: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Declared columns the table does not have yet, in declaration order."""
    present = {name.lower() for name, _ in existing}
    return [(name, typ) for name, typ in schema if name.lower() not in present]


def mismatched_columns(schema, existing: list[tuple[str, str]]) -> list[str]:
    """Declared columns whose table type disagrees (reported, never altered)."""
    by_name = {name.lower(): typ for name, typ in existing}
    out = []
    for name, typ in schema:
        have = by_name.get(name.lower())
        if have is not None and _canonical_type(have) != _canonical_type(typ):
            out.append(f"{name}: table={have} declared={typ}")
    return out


def existing_columns(client: bigquery.Client, table_id: str) -> list[tuple[str, str]]:
    table = client.get_table(table_id)
    return [(field.name, field.field_type) for field in table.schema]


def ensure_table(client: bigquery.Client, table_id: str, schema) -> list[str]:
    """Create the table if absent; otherwise ADD the declared columns it lacks.

    Returns the names of the columns added (empty when the table already
    matched). Never drops a column and never changes a type — the loader owns
    its tables, but a destructive DDL is not something an hourly job should do
    unattended.
    """
    try:
        existing = existing_columns(client, table_id)
    except NotFound:
        table = bigquery.Table(table_id, schema=schema_fields(schema))
        client.create_table(table)
        log.info("created table %s (%d columns)", table_id, len(schema))
        return []

    added: list[str] = []
    for name, typ in missing_columns(schema, existing):
        client.query(f"ALTER TABLE `{table_id}` ADD COLUMN IF NOT EXISTS {name} {typ}").result()
        added.append(name)
        log.info("%s: added column %s %s", table_id, name, typ)
    if added:
        log.info("%s: schema brought forward by %d column(s): %s",
                 table_id, len(added), ", ".join(added))
    for mismatch in mismatched_columns(schema, existing):
        log.warning("%s: column type mismatch — %s (left untouched)", table_id, mismatch)
    return added


# --------------------------------------------------------------------------- #
# Write
# --------------------------------------------------------------------------- #

def iter_merge_chunks(rows: list[dict], chunk_size: int, max_bytes: int):
    """Yield ``@rows_json`` payloads, each within the row AND byte budget.

    Rows are serialized one at a time, so the peak cost is one chunk's worth of
    text rather than a second copy of the whole table. A single row larger than
    ``max_bytes`` is still emitted alone — BigQuery, not the packer, decides
    whether it is too big.
    """
    limit = max(1, max_bytes)
    current: list[str] = []
    size = 0
    for row in rows:
        item = json.dumps(row)
        weight = len(item.encode("utf-8")) + 1          # + the joining comma
        if current and (len(current) >= chunk_size or size + weight > limit):
            yield "[" + ",".join(current) + "]"
            current, size = [], 0
        current.append(item)
        size += weight
    if current:
        yield "[" + ",".join(current) + "]"


def build_merge_from_table_sql(table_id: str, source_id: str, schema,
                               key_columns: tuple[str, ...]) -> str:
    """The same idempotent MERGE, but from a typed staging table.

    No JSON_VALUE round-trip: the staging table was loaded with this schema, so
    the columns arrive already typed.
    """
    columns = [name for name, _ in schema]
    on = " AND ".join(f"T.{c} = S.{c}" for c in key_columns)
    updates = ", ".join(f"{c} = S.{c}" for c in columns if c not in key_columns)
    return f"""
MERGE `{table_id}` AS T
USING `{source_id}` AS S
ON {on}
WHEN MATCHED THEN
  UPDATE SET {updates}
WHEN NOT MATCHED THEN
  INSERT ({', '.join(columns)})
  VALUES ({', '.join('S.' + c for c in columns)})
"""


def stage_and_merge(client: bigquery.Client, rows: list[dict], table_id: str,
                    schema, key_columns: tuple[str, ...]) -> int:
    """Load the rows into a private staging table, MERGE once, drop it.

    For a wide table this replaces hundreds of chunk MERGEs (~20s each) with one
    load job plus one MERGE. Rows stream to a newline-delimited JSON file one at
    a time, so the packer never holds a second copy of the whole table.
    """
    # Unique per attempt: two overlapping executions of the same job must not
    # truncate each other's staging table mid-merge.
    staging_id = f"{table_id}__stage_{uuid.uuid4().hex[:12]}"
    fd, path = tempfile.mkstemp(prefix="close-merge-", suffix=".jsonl")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as out:
            for row in rows:
                out.write(json.dumps(row))
                out.write("\n")
        load_config = bigquery.LoadJobConfig(
            schema=[bigquery.SchemaField(name, typ) for name, typ in schema],
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        )
        with open(path, "rb") as handle:
            load_job = client.load_table_from_file(handle, staging_id,
                                                   job_config=load_config)
            load_job.result()
        log.info("%s: staged %d row(s) via load job %s (%d bytes of NDJSON)",
                 staging_id, len(rows), load_job.job_id,
                 os.path.getsize(path))
        job = client.query(build_merge_from_table_sql(table_id, staging_id,
                                                     schema, key_columns))
        job.result()
        affected = int(getattr(job, "num_dml_affected_rows", 0) or 0)
        log.info("%s MERGE complete (staged): %d row(s) affected (job %s)",
                 table_id.rsplit(".", 1)[-1], affected, job.job_id)
        return affected
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
        try:
            client.delete_table(staging_id, not_found_ok=True)
        except Exception as exc:  # noqa: BLE001 — a leftover stage must not fail the run
            log.warning("%s: could not drop the staging table: %s", staging_id, exc)


def upsert_bq(rows: list[dict], project: str, dataset: str, table: str,
              schema, key_columns: tuple[str, ...]) -> int:
    """MERGE rows into `<project>.<dataset>.<table>`. Idempotent.

    Chunked on BOTH a row count and a byte budget: the BigQuery jobs.insert
    request body is capped (~10 MB) and every chunk rides in one @rows_json
    string, so a wide-JSON table (/event/ rows average 47 KB) cannot use the
    same 1000-row page that suits a 2 KB lead row. Above
    MERGE_STAGE_AFTER_CHUNKS the write switches to a staging load + one MERGE.
    """
    client = bigquery.Client(project=project)
    table_id = f"{project}.{dataset}.{table}"
    ensure_table(client, table_id, schema)
    if not rows:
        log.info("%s: no rows to upsert — table ensured, nothing to MERGE", table)
        return 0

    client = bigquery.Client(project=project)
    table_id = f"{project}.{dataset}.{table}"
    ensure_table(client, table_id, schema)

    chunk_size = max(1, int(os.environ.get("MERGE_CHUNK_SIZE", "1000")))
    max_bytes = max(1, int(os.environ.get("MERGE_MAX_BYTES", str(MERGE_MAX_BYTES_DEFAULT))))
    stage_after = max(1, int(os.environ.get(
        "MERGE_STAGE_AFTER_CHUNKS", str(MERGE_STAGE_AFTER_CHUNKS_DEFAULT))))

    # Estimate the request size from a stride sample (the newest rows are not
    # representative of the whole pull) to choose chunked MERGE vs staging.
    step = max(1, len(rows) // 200)
    sample = rows[::step][:200]
    avg_bytes = sum(len(json.dumps(r).encode("utf-8")) for r in sample) / len(sample)
    est_chunks = max(1, int(avg_bytes * len(rows) / max_bytes) + 1)
    log.info("MERGE %d row(s) into %s keyed on %s (~%d KB avg, ~%d chunk(s) "
             "of up to %d row(s) / %d byte(s))",
             len(rows), table_id, key_columns, int(avg_bytes / 1024), est_chunks,
             chunk_size, max_bytes)
    if est_chunks > stage_after:
        return stage_and_merge(client, rows, table_id, schema, key_columns)

    sql = build_merge_sql(table_id, schema, key_columns)

    attempts = max(1, int(os.environ.get("MERGE_RETRIES", "4")))
    delay = max(1, int(os.environ.get("MERGE_RETRY_DELAY_SECONDS", "60")))
    total_affected = 0
    chunks = 0
    for ci, payload in enumerate(iter_merge_chunks(rows, chunk_size, max_bytes), start=1):
        chunks = ci
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                # STRING + PARSE_JSON: a JSON-typed parameter is not reliably
                # parsed into an array by UNNEST(JSON_QUERY_ARRAY(...)).
                bigquery.ScalarQueryParameter("rows_json", "STRING", payload),
            ]
        )
        job = None
        for attempt in range(1, attempts + 1):
            try:
                job = client.query(sql, job_config=job_config)
                job.result()
                break
            except BadRequest as exc:
                if STREAMING_BUFFER_MSG in str(exc).lower() and attempt < attempts:
                    log.warning("MERGE chunk %d blocked by the BigQuery streaming "
                                "buffer (attempt %d/%d) — retrying in %ds",
                                ci, attempt, attempts, delay)
                    time.sleep(delay)
                    continue
                raise
        if job is None:
            raise RuntimeError(f"MERGE chunk {ci} was never submitted")
        affected = int(getattr(job, "num_dml_affected_rows", 0) or 0)
        total_affected += affected
        log.info("MERGE chunk %d complete: %d row(s) affected, %d byte(s) (job %s)",
                 ci, affected, len(payload.encode("utf-8")), job.job_id)

    log.info("%s MERGE complete: %d total row(s) affected across %d chunk(s)",
             table, total_affected, chunks)
    return total_affected


# --------------------------------------------------------------------------- #
# Post-write assertion
# --------------------------------------------------------------------------- #

def assert_unique(client: bigquery.Client, table_id: str,
                  key_columns: tuple[str, ...],
                  max_attempts: int = 6, delay_seconds: int = 15) -> int:
    """Fail loudly if the MERGE key is duplicated in the table."""
    key_cols = ", ".join(key_columns)
    sql = f"""
    SELECT COUNT(*) AS n FROM (
      SELECT {key_cols}
      FROM `{table_id}`
      GROUP BY {key_cols}
      HAVING COUNT(*) > 1
    )
    """
    n = 0
    for attempt in range(1, max_attempts + 1):
        rows = list(client.query(sql).result())
        n = int(rows[0][0]) if rows else 0
        if n == 0:
            log.info("uniqueness assertion PASSED: 0 duplicate %s key(s) in %s "
                     "(attempt %d/%d)", key_columns, table_id, attempt, max_attempts)
            return 0
        if attempt < max_attempts:
            log.warning("uniqueness assertion found %d duplicate key(s) on attempt "
                        "%d/%d — rechecking in %ds", n, attempt, max_attempts,
                        delay_seconds)
            time.sleep(delay_seconds)
    raise DuplicateKeyError(
        f"uniqueness assertion FAILED: {n} duplicate {key_columns} key(s) in {table_id}"
    )

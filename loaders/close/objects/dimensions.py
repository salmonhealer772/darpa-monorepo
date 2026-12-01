"""Close.com reference dimensions -> BigQuery (B5).

Three small, cheap tables that turn ids into names without joining a changing
fact table — the shapes the fact tables already carry after B1:

    dim_close_user     user_id       GET /api/v1/user/      the rep/owner dimension
    dim_close_group    group_id      GET /api/v1/group/     sales pods (CTB vs schools)
    dim_close_outcome  outcome_id    GET /api/v1/outcome/   call/meeting result vocabulary

They are what let a won dollar be read per rep, per team, and per call result.

Contract (objects/table_spec.py): the module declares ``TABLES`` — one
``TableSpec(name, schema, keys, build, fetch, source)`` per BigQuery table — and
main.py pulls, dedupes on ``keys``, MERGEs into ``name`` and asserts uniqueness
without knowing which object it is.  ``build(payloads, ingested_at)`` is pure;
``fetch(get)`` uses the read-only client ``get(path, params) -> dict`` and never
sees the API key.

Read-only guarantee
-------------------
GET list endpoints only, all issued by close_client through ``get``.  Nothing
here creates, updates or deletes in Close.

Live-payload notes (clientco org, verified 2026-11-29)
---------------------------------------------------
* ``GET /user/`` -> 18 users, 11 fields, NO ``name`` and NO ``total_results``;
  ``organizations`` is a bare list of ``orga_…`` ids.  ``_fields`` is honoured
  (``{"email","first_name","id"}`` came back for a three-field projection).
* ``GET /group/`` -> ``{"data": [], "has_more": false}`` — no groups defined.
  Columns follow Close's OpenAPI ``Group`` schema (id, name, members,
  organization_id).
* ``GET /outcome/`` -> ``{"data": [], "has_more": false}`` — none defined.
  Columns follow the OpenAPI ``Outcome`` schema (id, name, description, type,
  applies_to, organization_id, created_by, dates).
Both empty tables still ship with a declared schema and a MERGE key, so the
first group/outcome defined in Close lands without a code change.

Offline proof CLI::

    python3 objects/dimensions.py --print-ddl
    python3 objects/dimensions.py --fixture users.json --table user --print-rows
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
from typing import Any, Callable, Iterable

try:  # imported as objects.dimensions (the loader's layout)
    from .table_spec import TableSpec
except ImportError:  # bare module next to table_spec.py, or fully standalone
    try:
        from table_spec import TableSpec  # type: ignore
    except ImportError:
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class TableSpec:  # type: ignore
            name: str
            schema: tuple[tuple[str, str], ...]
            keys: tuple[str, ...]
            build: Callable[[list[dict], str], list[dict]]
            fetch: Callable[..., list[dict]]
            source: str = ""
            page_size: int | None = None

log = logging.getLogger("darpa-close-loader.dimensions")

NAME = "dimensions"

# --------------------------------------------------------------------------- #
# dim_close_user — the rep dimension
# --------------------------------------------------------------------------- #
USER_TABLE = "dim_close_user"
USER_FIELDS: tuple[str, ...] = (
    "id", "first_name", "last_name", "email", "email_verified_at",
    "last_used_timezone", "organizations", "date_created", "date_updated",
)
USER_SCHEMA: tuple[tuple[str, str], ...] = (
    ("user_id", "STRING"),               # user `id` (user_...); the MERGE key
    ("first_name", "STRING"),
    ("last_name", "STRING"),
    ("full_name", "STRING"),             # derived "first last"; NULL if both empty
    ("email", "STRING"),                 # raw PII, exactly as Close returns it
    ("email_verified_at", "TIMESTAMP"),
    ("last_used_timezone", "STRING"),    # IANA tz the rep works in
    ("organizations_json", "STRING"),    # JSON array of orga_... ids (may be "[]")
    ("date_created", "TIMESTAMP"),
    ("date_updated", "TIMESTAMP"),
    ("ingested_at", "TIMESTAMP"),        # DARPA copy time (audit only)
)
USER_KEYS: tuple[str, ...] = ("user_id",)

# --------------------------------------------------------------------------- #
# dim_close_group — sales pods / teams
# --------------------------------------------------------------------------- #
GROUP_TABLE = "dim_close_group"
GROUP_FIELDS: tuple[str, ...] = (
    "id", "name", "members", "organization_id", "date_created", "date_updated",
)
GROUP_SCHEMA: tuple[tuple[str, str], ...] = (
    ("group_id", "STRING"),              # group `id`; the MERGE key
    ("group_name", "STRING"),            # "clientco", "Schools"
    ("member_count", "INT64"),
    ("members_json", "STRING"),          # JSON array of user ids
    ("organization_id", "STRING"),
    ("date_created", "TIMESTAMP"),
    ("date_updated", "TIMESTAMP"),
    ("ingested_at", "TIMESTAMP"),
)
GROUP_KEYS: tuple[str, ...] = ("group_id",)

# --------------------------------------------------------------------------- #
# dim_close_outcome — call/meeting result vocabulary
# --------------------------------------------------------------------------- #
OUTCOME_TABLE = "dim_close_outcome"
OUTCOME_FIELDS: tuple[str, ...] = (
    "id", "name", "description", "type", "applies_to", "organization_id",
    "created_by", "date_created", "date_updated",
)
OUTCOME_SCHEMA: tuple[tuple[str, str], ...] = (
    ("outcome_id", "STRING"),            # outcome `id`; the MERGE key
    ("outcome_name", "STRING"),          # "Qualified", "Left Voicemail", …
    ("description", "STRING"),
    ("outcome_type", "STRING"),          # Close's enum: answered / voicemail / …
    ("applies_to_json", "STRING"),       # JSON array: ["call","meeting"]
    ("organization_id", "STRING"),
    ("created_by_id", "STRING"),
    ("date_created", "TIMESTAMP"),
    ("date_updated", "TIMESTAMP"),
    ("ingested_at", "TIMESTAMP"),
)
OUTCOME_KEYS: tuple[str, ...] = ("outcome_id",)
# Close caps `_limit` at 100 on /outcome/ (verified live: _limit=200 -> HTTP 400
# "Input should be less than or equal to 100"), unlike the 200 the lead pull uses.
OUTCOME_PAGE_SIZE = 100

DEFAULT_PAGE_SIZE = 200
DEFAULT_MAX_PAGES = 500


class DimensionsPagingError(RuntimeError):
    """A dimensions endpoint paginated in a way we cannot trust."""


# --------------------------------------------------------------------------- #
# Coercion helpers
# --------------------------------------------------------------------------- #
def _text(value: Any) -> str | None:
    """Scalar -> trimmed string; dict/list -> None (never a stringified blob)."""
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text or None


def _timestamp(raw: Any) -> str | None:
    """Close ISO timestamp -> string BigQuery TIMESTAMP() accepts.

    Stamps arrive both zoned ("…+00:00") and naive ("2023-07-31T23:52:23.336023");
    Close writes naive stamps in UTC, which is how BigQuery reads them.  A bare
    date is NOT promoted to midnight.
    """
    text = _text(raw)
    if text is None or "T" not in text:
        return None
    try:
        datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return text


def _json_text(value: Any) -> str | None:
    """List/dict -> compact JSON string; None -> SQL NULL.

    An empty container Close actually sent becomes "[]"/"{}" — that is
    information (a group with no members), not absence.
    """
    if value is None:
        return None
    try:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Fetching (offset pagination; `get` is the shared read-only client)
# --------------------------------------------------------------------------- #
def list_objects(
    get: Callable[[str, dict], dict],
    path: str,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_pages: int = DEFAULT_MAX_PAGES,
    extra_params: dict | None = None,
    fields: Iterable[str] = (),
) -> list[dict]:
    """Walk ``GET /api/v1/<path>/`` with ``_skip``/``_limit`` until has_more=false.

    ``get(path, params)`` returns one decoded JSON page and owns auth + 429/5xx
    backoff.  A repeated id, an empty page that still claims ``has_more``, or
    hitting the page cap raises rather than truncating.
    """
    limit = max(1, min(200, int(page_size)))
    pages_cap = max(1, int(max_pages))
    projection = ",".join(name for name in fields if name) or None

    rows: list[dict] = []
    skip = 0
    seen: set[str] = set()
    page = 0
    for page in range(1, pages_cap + 1):
        params: dict[str, Any] = {"_limit": limit, "_skip": skip}
        if projection:
            params["_fields"] = projection
        if extra_params:
            params.update(extra_params)
        payload = get(path, params)
        if not isinstance(payload, dict):
            raise DimensionsPagingError(
                f"/{path}/ returned {type(payload).__name__}, not a JSON object")
        if payload.get("error"):
            raise DimensionsPagingError(f"Close error from /{path}/: {payload['error']}")
        data = payload.get("data") or []
        if not isinstance(data, list):
            raise DimensionsPagingError(
                f"/{path}/ data is {type(data).__name__}, not a list")
        for obj in data:
            if not isinstance(obj, dict):
                continue
            oid = _text(obj.get("id"))
            if oid and oid in seen:
                raise DimensionsPagingError(
                    f"/{path}/ returned {oid} twice at _skip={skip}; paging is unstable")
            if oid:
                seen.add(oid)
            rows.append(obj)
        log.info("/%s/ page %d: %d object(s) (_skip=%d, has_more=%s)",
                 path, page, len(data), skip, payload.get("has_more"))
        if not payload.get("has_more"):
            break
        if not data:
            raise DimensionsPagingError(
                f"/{path}/ said has_more=true with an empty page at _skip={skip}")
        skip += len(data)
    else:
        raise DimensionsPagingError(
            f"/{path}/ hit the page cap ({pages_cap}) with more rows available; "
            "raise CLOSE_MAX_PAGES rather than truncating the table")
    log.info("/%s/: %d object(s) fetched across %d page(s)", path, len(rows), page)
    return rows


def fetch_users(get: Callable[[str, dict], dict], **_: Any) -> list[dict]:
    """``GET /api/v1/user/`` — every Close user in the org."""
    return list_objects(get, "user", fields=USER_FIELDS)


def fetch_groups(get: Callable[[str, dict], dict], **_: Any) -> list[dict]:
    """``GET /api/v1/group/`` — every sales group/pod."""
    return list_objects(get, "group", fields=GROUP_FIELDS)


def fetch_outcomes(get: Callable[[str, dict], dict], **_: Any) -> list[dict]:
    """``GET /api/v1/outcome/`` — the call/meeting outcome vocabulary.

    ``_limit`` is capped at 100 here; asking for 200 is an HTTP 400.
    """
    return list_objects(get, "outcome", fields=OUTCOME_FIELDS,
                        page_size=OUTCOME_PAGE_SIZE)


# --------------------------------------------------------------------------- #
# Row building (pure: no network, no BigQuery, no clock)
# --------------------------------------------------------------------------- #
def build_user_rows(users: Iterable[dict], ingested_at: str) -> list[dict]:
    """One row per Close user; ``full_name`` derived, PII kept raw."""
    rows: list[dict] = []
    skipped = 0
    for user in users:
        if not isinstance(user, dict):
            skipped += 1
            continue
        user_id = _text(user.get("id"))
        if not user_id:
            skipped += 1
            continue
        first = _text(user.get("first_name"))
        last = _text(user.get("last_name"))
        full = " ".join(part for part in (first, last) if part) or _text(user.get("name"))
        rows.append({
            "user_id": user_id,
            "first_name": first,
            "last_name": last,
            "full_name": full or None,
            "email": _text(user.get("email")),
            "email_verified_at": _timestamp(user.get("email_verified_at")),
            "last_used_timezone": _text(user.get("last_used_timezone")),
            "organizations_json": _json_text(user.get("organizations")),
            "date_created": _timestamp(user.get("date_created")),
            "date_updated": _timestamp(user.get("date_updated")),
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d user(s) were not objects or had no id and were skipped", skipped)
    return rows


def build_group_rows(groups: Iterable[dict], ingested_at: str) -> list[dict]:
    """One row per group; ``members`` is a list of user ids."""
    rows: list[dict] = []
    skipped = 0
    for group in groups:
        if not isinstance(group, dict):
            skipped += 1
            continue
        group_id = _text(group.get("id"))
        if not group_id:
            skipped += 1
            continue
        members = group.get("members")
        members = members if isinstance(members, list) else None
        rows.append({
            "group_id": group_id,
            "group_name": _text(group.get("name")),
            "member_count": len(members) if members is not None else None,
            "members_json": _json_text(members),
            "organization_id": _text(group.get("organization_id")),
            "date_created": _timestamp(group.get("date_created")),
            "date_updated": _timestamp(group.get("date_updated")),
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d group(s) were not objects or had no id and were skipped", skipped)
    return rows


def build_outcome_rows(outcomes: Iterable[dict], ingested_at: str) -> list[dict]:
    """One row per outcome; ``type`` is Close's enum, kept verbatim."""
    rows: list[dict] = []
    skipped = 0
    for outcome in outcomes:
        if not isinstance(outcome, dict):
            skipped += 1
            continue
        outcome_id = _text(outcome.get("id"))
        if not outcome_id:
            skipped += 1
            continue
        rows.append({
            "outcome_id": outcome_id,
            "outcome_name": _text(outcome.get("name")),
            "description": _text(outcome.get("description")),
            "outcome_type": _text(outcome.get("type")),
            "applies_to_json": _json_text(outcome.get("applies_to")),
            "organization_id": _text(outcome.get("organization_id")),
            "created_by_id": _text(outcome.get("created_by")),
            "date_created": _timestamp(outcome.get("date_created")),
            "date_updated": _timestamp(outcome.get("date_updated")),
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d outcome(s) were not objects or had no id and were skipped", skipped)
    return rows


# --------------------------------------------------------------------------- #
# The tables this module lands
# --------------------------------------------------------------------------- #
TABLES: tuple[TableSpec, ...] = (
    TableSpec(USER_TABLE, USER_SCHEMA, USER_KEYS,
              build_user_rows, fetch_users, "GET /api/v1/user/"),
    TableSpec(GROUP_TABLE, GROUP_SCHEMA, GROUP_KEYS,
              build_group_rows, fetch_groups, "GET /api/v1/group/"),
    TableSpec(OUTCOME_TABLE, OUTCOME_SCHEMA, OUTCOME_KEYS,
              build_outcome_rows, fetch_outcomes, "GET /api/v1/outcome/",
              page_size=OUTCOME_PAGE_SIZE),
)


def summarise(rows: list[dict]) -> None:
    log.info("%s: %d row(s)", USER_TABLE, len(rows))


# --------------------------------------------------------------------------- #
# DDL / MERGE text (offline proof + reference; close_bq owns the real writer)
# --------------------------------------------------------------------------- #
def create_table_ddl(table_id: str, schema: tuple[tuple[str, str], ...]) -> str:
    """The CREATE TABLE for one of these objects, straight from its schema."""
    columns = ",\n  ".join(f"{name} {typ}" for name, typ in schema)
    return f"CREATE TABLE IF NOT EXISTS `{table_id}` (\n  {columns}\n)"


def _select_expression(name: str, typ: str) -> str:
    """JSON -> typed column.  Rows arrive as a STRING parameter (see upsert_bq)."""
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


def build_merge_sql(table_id: str, schema: tuple[tuple[str, str], ...],
                    key_columns: tuple[str, ...]) -> str:
    """The idempotent MERGE, same shape as close_bq.upsert_bq()."""
    columns = [name for name, _ in schema]
    select = ",\n    ".join(
        f"{_select_expression(name, typ)} AS {name}" for name, typ in schema
    )
    on = " AND ".join(f"T.{c} = S.{c}" for c in key_columns)
    updates = ", ".join(f"{c} = S.{c}" for c in columns if c not in key_columns)
    return f"""
MERGE `{table_id}` AS T
USING (
  SELECT
    {select}
  FROM UNNEST(JSON_QUERY_ARRAY(PARSE_JSON(@rows_json))) AS r
) AS S
ON {on}
WHEN MATCHED THEN
  UPDATE SET {updates}
WHEN NOT MATCHED THEN
  INSERT ({', '.join(columns)})
  VALUES ({', '.join('S.' + c for c in columns)})
"""


_DIMENSIONS = {
    "user": (USER_TABLE, USER_SCHEMA, build_user_rows),
    "group": (GROUP_TABLE, GROUP_SCHEMA, build_group_rows),
    "outcome": (OUTCOME_TABLE, OUTCOME_SCHEMA, build_outcome_rows),
}


# --------------------------------------------------------------------------- #
# Entry point (offline proof only — main.py does the live pull)
# --------------------------------------------------------------------------- #
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Close.com users/groups/outcomes -> BigQuery dimensions")
    parser.add_argument("--fixture", default=None,
                        help="JSON file holding objects (or {'data': [...]}); "
                             "builds rows offline, no network, no credentials")
    parser.add_argument("--table", default="user", choices=sorted(_DIMENSIONS),
                        help="which dimension the fixture holds (default: user)")
    parser.add_argument("--print-rows", action="store_true",
                        help="print the built rows as JSON (with --fixture)")
    parser.add_argument("--print-ddl", action="store_true",
                        help="print the CREATE TABLE for all three dimensions and exit")
    args = parser.parse_args()

    project = os.environ.get("BQ_PROJECT", "darpa-pipeline")
    dataset = os.environ.get("BQ_DATASET", "darpa")

    if args.print_ddl:
        for table, schema, _ in _DIMENSIONS.values():
            print(create_table_ddl(f"{project}.{dataset}.{table}", schema))
            print()
        return

    if not args.fixture:
        parser.error("nothing to do: pass --fixture FILE --table {user,group,outcome} "
                     "(offline) or --print-ddl; the live pull runs from main.py")

    with open(args.fixture, encoding="utf-8") as handle:
        payload = json.load(handle)
    objects = payload.get("data") if isinstance(payload, dict) else payload
    ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    _, _, builder = _DIMENSIONS[args.table]
    rows = builder(objects or [], ingested_at)
    log.info("fixture: %d %s object(s) -> %d row(s)", len(objects or []), args.table,
             len(rows))
    if args.print_rows:
        print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()

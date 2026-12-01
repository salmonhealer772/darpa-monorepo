"""Close.com event log (change feed) -> BigQuery ``daily_close_event``.

Owner: B4.  This module is intentionally self-contained: it declares the table
and turns ``GET /api/v1/event/`` payloads into rows, and takes the shared HTTP
client as an argument so B1's ``main.py``/client can wire it without an import
cycle.

Why this table exists
---------------------
The lead/opportunity loaders full-refresh with MERGE, so they only ever hold
*current* state.  They cannot see that a deal was deleted, that a won deal's
value was edited down after the fact, or that two leads were merged into one
person.  ``GET /api/v1/event/`` is Close's only cross-object change feed and
records exactly those mutations, including ``previous_data`` (the old values)
that we otherwise cannot reconstruct.  The ``action = 'deleted'`` and
``action = 'merged'`` rows are what let the warehouse detect revenue that was
removed or merged after the fact instead of counting it forever.

FORWARD-ONLY / NO BACKFILL
--------------------------
Close retains the event log for **30 days only**.  This table can therefore
never be backfilled before the first run.  It must be consumed continuously
(hourly, with the loader), and a gap longer than 30 days is permanently lost.
Because Close may *rewrite* an event (recent updates to the same object are
consolidated: ``date_created`` stays, ``date_updated``/``data``/``previous_data``
change), the loader re-scans a configurable lookback window (default: the full
30 days) on every run and MERGEs on ``event_id`` — re-reads are safe and catch
those late rewrites.  Cursors are not a stream; the docs explicitly recommend
re-scanning recent events.

Read-only guarantee
-------------------
Only ``GET /event/`` is issued.  Nothing in this module writes to Close.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
from typing import Any, Callable, Iterable, Sequence

log = logging.getLogger("darpa-close-loader.event")

# --------------------------------------------------------------------------- #
# Table contract.  The first column is the MERGE key; B1's shared upsert_bq()
# creates the table from this schema and MERGEs on EVENT_KEYS.
# --------------------------------------------------------------------------- #
TABLE = "daily_close_event"
EVENT_KEYS: tuple[str, ...] = ("event_id",)

# JSON payload columns are stored as raw JSON STRINGs, exactly as Close sent
# them (like daily_close_lead.contacts_json).  They are deliberately not
# columnised: `data`/`previous_data` shapes differ per object_type, and
# PARSE_JSON()/JSON_VALUE() at read time keeps every field without a schema
# migration per object type.
EVENT_SCHEMA: tuple[tuple[str, str], ...] = (
    ("event_id", "STRING"),                 # event `id` (ev_...); synthetic fallback
    ("object_type", "STRING"),              # lead, opportunity, activity.email, ...
    ("action", "STRING"),                   # created / updated / deleted / merged / ...
    ("object_id", "STRING"),                # id of the mutated object
    ("lead_id", "STRING"),                  # owning lead, when Close provides one
    ("user_id", "STRING"),                  # rep who caused it (NULL for system events)
    ("changed_fields", "STRING"),           # JSON array of field names (updates)
    ("data", "STRING"),                     # full object JSON (NULL on delete)
    ("previous_data", "STRING"),            # old values / deleted object snapshot (JSON)
    ("request_id", "STRING"),               # groups events from one API request
    ("api_key_id", "STRING"),               # key used, when API-driven
    ("meta", "STRING"),                     # full meta JSON (bulk/merge/request info)
    # Promoted from meta because these are how a merge/bulk action is traced.
    ("bulk_action_id", "STRING"),
    ("merge_source_lead_id", "STRING"),     # lead merged INTO merge_destination
    ("merge_destination_lead_id", "STRING"),
    ("date_updated", "TIMESTAMP"),          # event's own last-updated stamp
    ("ingested_at", "TIMESTAMP"),           # DARPA copy time (audit only)
)

EVENTS_PATH = "event"
DEFAULT_PAGE_LIMIT = 50                     # Close caps /event/ at 50
DEFAULT_LOOKBACK_DAYS = 30                  # the entire retention window
DEFAULT_MAX_PAGES = 2000                    # safety valve (100k events/run)


class EventFeedError(RuntimeError):
    """The event feed paginated in a way we cannot trust."""


# --------------------------------------------------------------------------- #
# Fetching (cursor pagination)
# --------------------------------------------------------------------------- #
def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        log.warning("ignoring non-integer %s=%r; using %d", name, raw, default)
        return default


def _event_time(event: dict) -> datetime.datetime | None:
    """Parse an event timestamp into an aware UTC datetime, or None."""
    raw = event.get("date_updated") or event.get("date_created")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(datetime.timezone.utc)


def fetch_events(
    fetch_page: Callable[[str, dict], dict],
    *,
    lookback_days: int | None = None,
    max_pages: int | None = None,
    page_limit: int | None = None,
    now: datetime.datetime | None = None,
) -> list[dict]:
    """Walk ``GET /event/`` newest-first via ``cursor_next``, returning events.

    ``fetch_page(path, params)`` is the shared client hook: it must return the
    parsed JSON dict for a read-only GET of ``/api/v1/<path>/`` and is
    responsible for auth and 429/5xx backoff.  Example wiring::

        rows = build_event_rows(fetch_events(close_get), ingested_at)

    Stops when the feed is exhausted or when the page crosses ``lookback_days``
    into events older than the cutoff (everything after is older still).  A
    cursor that repeats, or hitting ``max_pages`` while more events remain,
    raises rather than silently truncating the window.
    """
    days = _env_int("EVENT_LOOKBACK_DAYS", DEFAULT_LOOKBACK_DAYS) if lookback_days is None else max(1, lookback_days)
    pages_cap = _env_int("EVENT_MAX_PAGES", DEFAULT_MAX_PAGES) if max_pages is None else max(1, max_pages)
    limit = min(DEFAULT_PAGE_LIMIT, max(1, page_limit or _env_int("EVENT_PAGE_LIMIT", DEFAULT_PAGE_LIMIT)))
    reference = now or datetime.datetime.now(datetime.timezone.utc)
    cutoff = reference - datetime.timedelta(days=days)

    events: list[dict] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    page = 0
    for page in range(1, pages_cap + 1):
        params: dict[str, Any] = {"_limit": limit}
        if cursor is not None:
            params["_cursor"] = cursor
        payload = fetch_page(EVENTS_PATH, params)
        if not isinstance(payload, dict):
            raise EventFeedError(f"/{EVENTS_PATH}/ returned {type(payload).__name__}, not a JSON object")
        data = payload.get("data") or []
        if not isinstance(data, list):
            raise EventFeedError(f"/{EVENTS_PATH}/ data is {type(data).__name__}, not a list")
        if not data:
            break

        reached_cutoff = False
        for event in data:
            if not isinstance(event, dict):
                continue
            events.append(event)
            happened = _event_time(event)
            if happened is not None and happened < cutoff:
                reached_cutoff = True

        next_cursor = payload.get("cursor_next")
        next_cursor = str(next_cursor) if next_cursor else None
        log.info("/%s/ page %d: %d event(s) (cursor_next=%s)",
                 EVENTS_PATH, page, len(data), "yes" if next_cursor else "none")
        if reached_cutoff:
            log.info("/%s/: crossed the %d-day lookback cutoff — stopping", EVENTS_PATH, days)
            break
        if next_cursor is None:
            break
        if next_cursor == cursor or next_cursor in seen_cursors:
            raise EventFeedError(f"/{EVENTS_PATH}/ repeated cursor {next_cursor!r} at page {page}")
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    else:
        raise EventFeedError(
            f"/{EVENTS_PATH}/ hit EVENT_MAX_PAGES={pages_cap} with more events available; "
            "lower EVENT_LOOKBACK_DAYS or raise EVENT_MAX_PAGES — refusing to truncate the feed"
        )

    log.info("/%s/: %d event(s) fetched across %d page(s), lookback=%d day(s)",
             EVENTS_PATH, len(events), page, days)
    return events


# --------------------------------------------------------------------------- #
# Row building
# --------------------------------------------------------------------------- #
def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _json_text(value: Any) -> str | None:
    """Raw JSON payload -> compact JSON string; NULL stays NULL.

    ``None`` becomes SQL NULL.  Empty dict/list become '{}'/'[]' because Close
    genuinely sent an empty container (that is information, not absence).
    """
    if value is None:
        return None
    try:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None


def _synthetic_event_id(event: dict) -> str:
    """Deterministic fallback key if an event ever arrives without ``id``.

    Uses fields that do not change across re-reads (NOT date_updated, which
    Close rewrites on consolidation) so re-running can never duplicate a row.
    """
    parts = [
        _text(event.get("date_created")) or "",
        _text(event.get("object_type")) or "",
        _text(event.get("object_id")) or "",
        _text(event.get("action")) or "",
        _text(event.get("request_id")) or "",
        _text(event.get("organization_id")) or "",
    ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return f"synth_{digest[:40]}"


def _timestamp(raw: Any) -> str | None:
    """Close ISO timestamp -> string BigQuery TIMESTAMP() accepts.

    A bare date is rejected to NULL rather than promoted to midnight (same rule
    as the lead/opportunity loaders).
    """
    text = _text(raw)
    if text is None or "T" not in text:
        return None
    try:
        datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return text


def _meta_dict(event: dict) -> dict:
    meta = event.get("meta")
    return meta if isinstance(meta, dict) else {}


def build_event_rows(events: Iterable[dict], ingested_at: str) -> list[dict]:
    """Turn raw event objects into ``daily_close_event`` rows.

    Every event is one row, keyed on ``event_id``.  A ``created`` row carries
    the object in ``data``, a ``deleted`` row carries its last state in
    ``previous_data`` (``data`` NULL), and a ``merged`` row carries the merge
    source/destination ids promoted out of ``meta`` plus whichever payload
    Close supplies — three distinct, self-describing rows for the three
    actions that matter most.
    """
    rows_by_id: dict[str, dict] = {}
    skipped = 0
    synthesised = 0
    for event in events:
        if not isinstance(event, dict):
            skipped += 1
            continue

        event_id = _text(event.get("id"))
        if event_id is None:
            event_id = _synthetic_event_id(event)
            synthesised += 1

        meta = _meta_dict(event)
        row = {
            "event_id": event_id,
            "object_type": _text(event.get("object_type")),
            "action": _text(event.get("action")),
            "object_id": _text(event.get("object_id")),
            "lead_id": _text(event.get("lead_id")),
            "user_id": _text(event.get("user_id")),
            "changed_fields": _json_text(event.get("changed_fields")),
            "data": _json_text(event.get("data")),
            "previous_data": _json_text(event.get("previous_data")),
            "request_id": _text(event.get("request_id")),
            "api_key_id": _text(event.get("api_key_id")),
            "meta": _json_text(meta),
            "bulk_action_id": _text(meta.get("bulk_action_id") or meta.get("bulk_action")),
            "merge_source_lead_id": _text(meta.get("merge_source_lead_id")),
            "merge_destination_lead_id": _text(meta.get("merge_destination_lead_id")),
            "date_updated": _timestamp(event.get("date_updated") or event.get("date_created")),
            "ingested_at": ingested_at,
        }

        prior = rows_by_id.get(event_id)
        if prior is None:
            rows_by_id[event_id] = row
            continue
        # Close consolidates recent updates by rewriting — same id, newer
        # date_updated.  Keep the newest snapshot; identical re-reads collapse.
        if (row["date_updated"] or "") >= (prior["date_updated"] or ""):
            rows_by_id[event_id] = row

    if skipped:
        log.warning("%d non-object event(s) skipped", skipped)
    if synthesised:
        log.warning("%d event(s) had no id — used a deterministic synthetic event_id", synthesised)
    collapsed = len(rows_by_id)
    rows = sorted(rows_by_id.values(), key=lambda r: (r["date_updated"] or "", r["event_id"]))
    if collapsed:
        log.info("%s: %d row(s) built", TABLE, collapsed)
    return rows


def summarise_actions(rows: Sequence[dict]) -> dict[str, int]:
    """Counts by action — used for run logs (deleted/merged visible at a glance)."""
    counts: dict[str, int] = {}
    for row in rows:
        action = row.get("action") or "unknown"
        counts[action] = counts.get(action, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


# --------------------------------------------------------------------------- #
# Registry contract aliases
# --------------------------------------------------------------------------- #
# objects/__init__.py adapts two module shapes: a ``TABLES`` tuple of specs, or
# the module-level form (NAME/ENDPOINT/TABLE/SCHEMA/KEYS/build_rows + fetch).
# This module was written against named, object-specific identifiers
# (EVENT_SCHEMA/EVENT_KEYS/build_event_rows/fetch_events); these aliases expose
# the same objects under the registry names so B1's main.py loops over it
# without a special case.  Nothing is re-implemented: one table, one builder,
# one pager.
SCHEMA: tuple[tuple[str, str], ...] = EVENT_SCHEMA
KEYS: tuple[str, ...] = EVENT_KEYS
build_rows = build_event_rows
fetch = fetch_events


def log_summary(rows: Sequence[dict]) -> None:
    """Contract hook for main.py: one line, actions at a glance."""
    counts = summarise_actions(rows)
    log.info("%s: %d row(s) — %s", TABLE, len(rows),
             ", ".join(f"{a}={n}" for a, n in counts.items()) or "no rows")

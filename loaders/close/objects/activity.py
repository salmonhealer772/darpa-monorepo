"""Close.com activities -> `darpa.daily_close_activity` (B3).

Everything that happened between the click and the cash: calls, emails, SMS,
WhatsApp, meetings, notes, completed tasks, lead/opportunity stage transitions,
form fills, lead creation, lead merges and import updates. The two existing
tables hold *current state* only (no CDC); this one is the timeline, and it is
the only place response time, touch counts and **stage dwell time** — how long a
deal sat in each stage, i.e. true click->cash lag per channel — can come from.

Source of truth: `research/close-stream/api-capabilities.md` §5.

WHY ONE WIDE TABLE. The 15 documented types share a spine (`id`, `lead_id`,
`contact_id`, `user_id`, `activity_at`, `date_created/updated`). Type-specific
fields are columnised where they carry business meaning; the complete payload is
kept verbatim in `raw_json`, so a newly documented field needs no migration and
nothing is discarded. `activity_type` is the discriminator and is a clean
snake_case enum (`opportunity_status_change`), normalised from Close's CamelCase
`_type` (`OpportunityStatusChange`).

PAGING — the reason this module has a custom `fetch`. Close caps `_skip` at
35,000 on `/activity/` (verified against the live org), and the org's history is
deep, so an offset walk silently truncates. This module walks
`date_created__gte/__lte` windows in ascending creation order (creation is
immutable, so a record never migrates between windows and new records append at
the end instead of shifting rows under the cursor). Each window is paged with
`_skip`; if a window reaches the ceiling while `has_more` is still true it is
**bisected recursively** and both halves are walked, so no history is dropped.
An hourly run re-pulls the trailing `ACTIVITY_OVERLAP_DAYS` (14) so records that
are created or edited late are refreshed; `--full-backfill` / `--since` /
`--from`/`--to` drive a historical load.

Two live-verified API facts that shape the code:
  * `_limit` maxes at **100** on `/activity/` (200 is accepted on `/lead/`).
  * `_type` / `contact_id` / `user_id` filters are REFUSED unless a single
    `lead_id` is also supplied, so a tenant-wide sweep cannot be narrowed by
    type in the API — a `types` filter is applied client-side here.

READ-ONLY: GET only, on `/activity/`. No create/update/delete. The API key is
read from Secret Manager by `close_client` at run time and never logged.

MONEY: `change_opportunity_value` (CENTS) and `sms_cost_cents` are stored exactly
as Close returns them — never divided here.

CONTRACT: this module declares `TABLES` = one `objects.table_spec.TableSpec`
(name/schema/keys/build/fetch/source) plus `NAME`, `ENABLED` and `log_summary`.
`main.py` calls `spec.fetch(get)` where `get(path, params) -> dict` is the shared
read-only client, then `spec.build(payloads, ingested_at)`, dedupes, MERGEs and
asserts uniqueness — `close_bq` owns the SQL. Both call shapes seen during the
module split are tolerated here (`fetch` takes the client OR an api key; `build`
takes (payloads, ingested_at) or the older (payloads, context, ingested_at)), so
a half-migrated registry cannot break the hourly pull of the live tables.

NOTE for the integrator: B5's `objects/engagement.py` lands form submissions in
its own `daily_close_form_submission` table. They also appear here as timeline
rows (keyed on the activity id, not the submission id). To avoid the duplication
call `fetch(..., exclude_types=("form_submission",))`.

CLI (a dev/ops tool; the hourly run is main.py):
  --self-test                   parse the embedded synthetic payloads, print rows
  --parse-fixture PATH          parse a JSON file (list or {"data": [...]})
  --schema                      print the table schema + CREATE TABLE DDL
  --dry-run                     live GET, build rows, print a summary, no writes
  --full-backfill               walk ACTIVITY_HISTORY_DAYS (default 1095) back
  --since YYYY-MM-DD            window start (UTC midnight)
  --from / --to                 explicit ISO window
  --max-rows N                  stop after N objects (smoke testing)
  --types ...,--exclude-types   restrict / drop activity types (client-side)
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
import sys

log = logging.getLogger("darpa-close-loader.activity")

# --------------------------------------------------------------------------- #
# Contract with objects/__init__.py + main.py
# --------------------------------------------------------------------------- #

NAME = "activity"
ENDPOINT = "activity"
TABLE = "daily_close_activity"
WRITE_ORDER = 4          # after lead/opportunity/contact; before dimensions
ENABLED = True

# Close's documented `_skip` ceiling on /activity/ (varies per org).
SKIP_CEILING = 35_000
# /activity/ rejects `_limit` > 100 ("Input should be less than or equal to 100").
PAGE_MAX = 100
# Safety valve so a misbehaving `has_more` can never loop forever.
MAX_PAGES_PER_WINDOW = 1_000

# Every activity type Close documents (§5.1-§5.15 of the capability inventory).
ACTIVITY_TYPES: tuple[str, ...] = (
    "call",
    "email",
    "email_thread",
    "sms",
    "whatsapp_message",
    "meeting",
    "note",
    "form_submission",
    "lead_status_change",
    "opportunity_status_change",
    "task_completed",
    "created",
    "lead_merge",
    "import_update",
    "custom_activity",
)

# Close sends `_type` in CamelCase (verified live: Call, Email, SMS, Meeting,
# Note, TaskCompleted, LeadStatusChange, OpportunityStatusChange, LeadMerge,
# Created, ImportUpdate, CustomActivity). Endpoint-style spellings are accepted
# too, so a payload from either path normalises to one clean enum.
TYPE_ALIASES: dict[str, str] = {
    "Call": "call",
    "Email": "email",
    "EmailThread": "email_thread",
    "EmailReceived": "email",
    "email_received": "email",
    "SMS": "sms",
    "WhatsAppMessage": "whatsapp_message",
    "whatsapp": "whatsapp_message",
    "Meeting": "meeting",
    "Note": "note",
    "TaskCompleted": "task_completed",
    "task": "task_completed",
    "LeadStatusChange": "lead_status_change",
    "status_change/lead": "lead_status_change",
    "lead_status_change/lead": "lead_status_change",
    "OpportunityStatusChange": "opportunity_status_change",
    "status_change/opportunity": "opportunity_status_change",
    "opportunity_status_change/opportunity": "opportunity_status_change",
    "Created": "created",
    "LeadMerge": "lead_merge",
    "ImportUpdate": "import_update",
    "CustomActivity": "custom_activity",
    "FormSubmission": "form_submission",
}

# Per-type list endpoints. Verified live 2026-11-29: /activity/lead_status_change/
# and /activity/custom_activity/ do NOT exist (status changes live under
# /activity/status_change/{lead,opportunity}/, and root /custom_activity/ returns
# the *type definitions*, while instances only appear in the generic stream);
# email threads have no list endpoint at all. These are kept for targeted probes.
TYPE_ENDPOINTS: dict[str, str] = {
    "call": "activity/call",
    "email": "activity/email",
    "sms": "activity/sms",
    "whatsapp_message": "activity/whatsapp_message",
    "meeting": "activity/meeting",
    "note": "activity/note",
    "form_submission": "activity/form_submission",
    "lead_status_change": "activity/status_change/lead",
    "opportunity_status_change": "activity/status_change/opportunity",
    "task_completed": "activity/task_completed",
    "created": "activity/created",
    "lead_merge": "activity/lead_merge",
    "import_update": "activity/import_update",
}

# (column, BigQuery type) in write order. [0] is the MERGE key.
# Type-specific columns are NULL on the types that do not carry them.
SCHEMA: tuple[tuple[str, str], ...] = (
    # --- spine (every type) ---------------------------------------------- #
    ("activity_id", "STRING"),
    ("activity_type", "STRING"),
    ("lead_id", "STRING"),
    ("contact_id", "STRING"),
    ("opportunity_id", "STRING"),
    ("user_id", "STRING"),
    ("user_name", "STRING"),
    ("activity_at", "TIMESTAMP"),
    ("date_created", "TIMESTAMP"),
    ("date_updated", "TIMESTAMP"),
    ("source", "STRING"),
    ("organization_id", "STRING"),
    # --- calls ----------------------------------------------------------- #
    ("call_direction", "STRING"),          # inbound / outbound
    ("call_status", "STRING"),
    ("call_outcome_id", "STRING"),
    ("call_disposition", "STRING"),
    ("call_duration", "INT64"),            # seconds
    ("call_talk_time", "INT64"),           # seconds actually spoken
    ("call_is_missed", "BOOL"),
    ("call_has_voicemail", "BOOL"),
    ("call_recording_url", "STRING"),
    ("call_remote_phone", "STRING"),
    ("call_local_phone", "STRING"),        # the tracking line that rang
    ("call_note", "STRING"),
    # --- emails ---------------------------------------------------------- #
    ("email_direction", "STRING"),
    ("email_status", "STRING"),
    ("email_subject", "STRING"),
    ("email_body_preview", "STRING"),
    ("email_body_text", "STRING"),         # qualitative attribution lives here
    ("email_has_reply", "BOOL"),
    ("email_thread_id", "STRING"),
    ("email_date_sent", "TIMESTAMP"),
    # --- email threads --------------------------------------------------- #
    ("thread_n_emails", "INT64"),
    ("thread_summary", "STRING"),
    # --- sms ------------------------------------------------------------- #
    ("sms_direction", "STRING"),
    ("sms_status", "STRING"),
    ("sms_text", "STRING"),
    ("sms_remote_phone", "STRING"),
    ("sms_local_phone", "STRING"),
    ("sms_date_sent", "TIMESTAMP"),
    ("sms_cost_cents", "FLOAT64"),         # raw Close `cost`, never converted
    # --- whatsapp -------------------------------------------------------- #
    ("whatsapp_direction", "STRING"),
    ("whatsapp_text", "STRING"),
    ("whatsapp_remote_phone", "STRING"),
    # --- meetings -------------------------------------------------------- #
    ("meeting_status", "STRING"),
    ("meeting_starts_at", "TIMESTAMP"),
    ("meeting_ends_at", "TIMESTAMP"),
    ("meeting_duration", "INT64"),
    ("meeting_outcome_id", "STRING"),
    ("meeting_location", "STRING"),
    ("meeting_summary", "STRING"),
    ("meeting_note", "STRING"),
    # --- notes ----------------------------------------------------------- #
    ("note_title", "STRING"),
    ("note_text", "STRING"),
    ("note_pinned", "BOOL"),
    # --- completed tasks ------------------------------------------------- #
    ("task_id", "STRING"),
    ("task_text", "STRING"),
    ("task_assigned_to", "STRING"),
    ("task_assigned_to_name", "STRING"),
    # --- status changes (lead AND opportunity share these) --------------- #
    ("old_status_id", "STRING"),
    ("old_status_label", "STRING"),
    ("old_status_type", "STRING"),
    ("new_status_id", "STRING"),
    ("new_status_label", "STRING"),
    ("new_status_type", "STRING"),
    ("old_pipeline_id", "STRING"),
    ("old_pipeline_name", "STRING"),
    ("new_pipeline_id", "STRING"),
    ("new_pipeline_name", "STRING"),
    ("change_opportunity_value", "INT64"),          # CENTS at change time
    ("change_opportunity_confidence", "INT64"),
    ("change_opportunity_date_won", "DATE"),
    # --- form submissions (the only campaign-shaped signal in Close) ----- #
    ("form_id", "STRING"),
    ("form_name", "STRING"),
    ("form_source_url", "STRING"),
    # --- created (how the lead arrived) ---------------------------------- #
    ("created_import_id", "STRING"),
    # --- lead merges (double-count prevention) --------------------------- #
    ("merge_source_lead_id", "STRING"),
    ("merge_destination_lead_id", "STRING"),
    ("merge_source_display_name", "STRING"),
    ("merge_destination_display_name", "STRING"),
    ("merge_status", "STRING"),
    # --- import updates -------------------------------------------------- #
    ("import_id", "STRING"),
    ("import_reverted", "BOOL"),
    # --- custom activities (org-invented structured events) -------------- #
    ("custom_activity_type_id", "STRING"),
    ("custom_activity_status", "STRING"),
    # --- catch-all + audit ----------------------------------------------- #
    ("raw_json", "STRING"),                # full payload, verbatim
    ("ingested_at", "TIMESTAMP"),
)
KEYS: tuple[str, ...] = ("activity_id",)

try:  # imported as objects.activity (the loader's layout)
    from .table_spec import TableSpec
except ImportError:  # imported as a bare module next to table_spec.py
    try:
        from table_spec import TableSpec  # type: ignore
    except ImportError:  # standalone (CLI / self-test outside the package)

        from dataclasses import dataclass as _dataclass
        from typing import Callable as _Callable

        @_dataclass(frozen=True)
        class TableSpec:  # type: ignore[no-redef]
            name: str
            schema: tuple
            keys: tuple
            build: _Callable
            fetch: _Callable
            source: str = ""

# Raw Close fields this module reads. The custom `fetch` below pulls the full
# payload (a single `_fields` projection across 15 heterogeneous types is
# brittle, and email/note bodies are wanted verbatim), so FIELDS documents the
# consumed fields for the contract rather than driving a projection.
FIELDS: tuple[str, ...] = (
    "_type", "id", "lead_id", "contact_id", "opportunity_id", "user_id",
    "user_name", "activity_at", "date_created", "date_updated", "source",
    "organization_id",
    # calls
    "direction", "status", "outcome_id", "disposition", "duration", "talk_time",
    "is_missed", "has_voicemail", "recording_url", "remote_phone", "local_phone",
    "note",
    # emails
    "subject", "body_preview", "body_text", "has_reply", "thread_id", "date_sent",
    # sms / whatsapp
    "text", "cost", "message_markdown",
    # meetings
    "starts_at", "ends_at", "actual_duration", "location", "summary", "user_note",
    # notes
    "title", "pinned",
    # tasks
    "task_id", "task_text", "task_assigned_to", "task_assigned_to_name",
    # status changes
    "old_status_id", "old_status_label", "old_status_type",
    "new_status_id", "new_status_label", "new_status_type",
    "old_pipeline_id", "old_pipeline_name", "new_pipeline_id", "new_pipeline_name",
    "opportunity_value", "opportunity_confidence", "opportunity_date_won",
    # form submissions
    "form_id", "form_name", "source_url", "source_url_normalized",
    # created / merges / imports / custom activities
    "import_id", "source_lead_id", "destination_lead_id",
    "source_display_name", "destination_display_name", "merge_status", "reverted",
    "custom_activity_type_id",
    # email threads
    "n_emails",
)
# Columns built here rather than read verbatim (renamed, typed, normalised, raw).
DERIVED: tuple[str, ...] = tuple(
    column for column, _ in SCHEMA if column not in set(FIELDS))


# --------------------------------------------------------------------------- #
# Coercion helpers.
#
# Deliberately local rather than imported from close_fields: Close activity
# timestamps are UTC *event* times, and `opportunity_date_won` arrives as a
# date-only value at 00:00Z. close_fields.to_date() shifts into the business
# timezone first, which would move that date back a day. Event time stays UTC.
# --------------------------------------------------------------------------- #

def _text(value) -> str | None:
    """Any scalar -> stripped non-empty string; dict/list -> None."""
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text or None


def _first(obj: dict, *names):
    """First present, non-None value among candidate keys."""
    if not isinstance(obj, dict):
        return None
    for name in names:
        if name in obj and obj[name] is not None:
            return obj[name]
    return None


def to_timestamp(value) -> str | None:
    """Close ISO timestamp -> the string BigQuery's TIMESTAMP() accepts.

    A bare date is refused: promoting it to midnight would invent precision.
    """
    text = _text(value)
    if text is None or "T" not in text:
        return None
    try:
        datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return text


def to_date(value) -> str | None:
    """Close timestamp/date -> 'YYYY-MM-DD', in UTC (date-only values stay put)."""
    text = _text(value)
    if text is None:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            return datetime.date.fromisoformat(text[:10]).isoformat()
        except ValueError:
            return None
    return parsed.date().isoformat()


def to_int(value) -> int | None:
    text = _text(value)
    if text is None:
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def to_float(value) -> float | None:
    text = _text(value)
    if text is None:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def to_bool(value) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = _text(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in ("true", "1", "yes"):
        return True
    if lowered in ("false", "0", "no"):
        return False
    return None


def normalise_type(obj: dict) -> str:
    """`_type` -> one clean snake_case discriminator value."""
    raw = _text(_first(obj, "_type", "type", "activity_type"))
    if raw is None:
        return "unknown"
    return TYPE_ALIASES.get(raw, raw)


# --------------------------------------------------------------------------- #
# raw_json: keep the payload, but BOUND it.
#
# Measured on the live org: a single email activity's payload is 78 KB at the
# median and 470 KB at the top, almost all of it `body_html` /
# `body_html_quoted` / `body_text_quoted` — HTML renderings of the very text we
# already store verbatim in `email_body_text` / `note_text`. Keeping them made
# 746 rows weigh 74.6 MB, so a 1000-row MERGE chunk (close_bq's default) would
# build a request far past BigQuery's ~10 MB query-body cap.
#
# `raw_json` is therefore the *uncolumnised* residue: the text and its HTML are
# kept verbatim in their own columns (email_body_text, note_text, sms_text, …),
# so they are dropped from the blob rather than stored twice. Bulk-but-low-value
# keys are then dropped
# progressively only when a row is still too big, and as a last resort the row
# keeps a JSON envelope saying what happened and why. Every row stays valid
# JSON <= ACTIVITY_MAX_RAW_JSON_BYTES, which makes MERGE sizing predictable.
# --------------------------------------------------------------------------- #

RAW_ALWAYS_DROP: tuple[str, ...] = (
    # HTML renderings of text we keep verbatim in a column
    "body_html", "body_html_quoted", "body_text_quoted", "note_html", "user_note_html",
    # the text itself, also kept verbatim in its own column (see _TEXT_COLUMN):
    # dropping it from the blob is lossless and is what keeps rows small.
    "body_text", "body_preview", "text", "message_markdown", "note", "user_note",
)

# Which column carries each dropped text field (documentation + a test guarantee).
TEXT_COLUMN: dict[str, str] = {
    "body_text": "email_body_text",
    "body_preview": "email_body_preview",
    "text": "sms_text / whatsapp_text",
    "message_markdown": "whatsapp_text",
    "note": "note_text",
    "user_note": "meeting_note",
}

RAW_DROP_ORDER: tuple[str, ...] = (
    # only reached when a row is still too big: transport noise, then bulky
    # arrays, then the least load-bearing extras. Never the columnised text.
    "envelope", "message_ids", "references", "send_attempts", "conference_links",
    "integrations", "calendar_event_uids", "provider_calendar_ids",
    "attachments", "opens", "users", "mentions", "attendees",
)

MAX_RAW_JSON_BYTES = int(os.environ.get("ACTIVITY_MAX_RAW_JSON_BYTES", "8192"))


def _compact_raw(obj: dict, limit: int | None = None) -> tuple[str, bool]:
    """Serialise a payload to <= `limit` bytes, without losing columnised data.

    Returns (json_text, was_bounded).
    """
    limit = MAX_RAW_JSON_BYTES if limit is None else limit
    payload = dict(obj)
    for key in RAW_ALWAYS_DROP:
        payload.pop(key, None)
    text = json.dumps(payload, separators=(",", ":"), default=str)
    if len(text.encode("utf-8")) <= limit:
        return text, False
    dropped: list[str] = []
    for key in RAW_DROP_ORDER:
        if key in payload:
            payload.pop(key, None)
            dropped.append(key)
            text = json.dumps(payload, separators=(",", ":"), default=str)
            if len(text.encode("utf-8")) <= limit:
                return text, True
    envelope = {
        "id": obj.get("id"),
        "_type": obj.get("_type"),
        "_truncated": True,
        "_original_bytes": len(json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8")),
        "_dropped": dropped,
    }
    return json.dumps(envelope, separators=(",", ":")), True


# --------------------------------------------------------------------------- #
# Row building (pure: no I/O, no clock — `ingested_at` is passed in)
# --------------------------------------------------------------------------- #

def build_activity_row(obj: dict, ingested_at: str, raw_text: str | None = None) -> dict:
    """One Close activity payload -> one row with every column present."""
    activity_type = normalise_type(obj)
    row: dict = {column: None for column, _ in SCHEMA}

    # ---- spine ---------------------------------------------------------- #
    row["activity_id"] = _text(obj.get("id"))
    row["activity_type"] = activity_type
    row["lead_id"] = _text(obj.get("lead_id"))
    row["contact_id"] = _text(obj.get("contact_id"))
    row["opportunity_id"] = _text(obj.get("opportunity_id"))
    row["user_id"] = _text(obj.get("user_id"))
    row["user_name"] = _text(_first(obj, "user_name", "created_by_name"))
    row["activity_at"] = to_timestamp(obj.get("activity_at"))
    row["date_created"] = to_timestamp(obj.get("date_created"))
    row["date_updated"] = to_timestamp(obj.get("date_updated"))
    row["source"] = _text(obj.get("source"))
    row["organization_id"] = _text(obj.get("organization_id"))

    # ---- type-specific --------------------------------------------------- #
    if activity_type == "call":
        row["call_direction"] = _text(obj.get("direction"))
        row["call_status"] = _text(obj.get("status"))
        row["call_outcome_id"] = _text(obj.get("outcome_id"))
        row["call_disposition"] = _text(obj.get("disposition"))
        row["call_duration"] = to_int(obj.get("duration"))
        row["call_talk_time"] = to_int(obj.get("talk_time"))
        row["call_is_missed"] = to_bool(obj.get("is_missed"))
        row["call_has_voicemail"] = to_bool(obj.get("has_voicemail"))
        row["call_recording_url"] = _text(obj.get("recording_url"))
        row["call_remote_phone"] = _text(obj.get("remote_phone"))
        row["call_local_phone"] = _text(obj.get("local_phone"))
        row["call_note"] = _text(obj.get("note"))

    elif activity_type == "email":
        row["email_direction"] = _text(obj.get("direction"))
        row["email_status"] = _text(obj.get("status"))
        row["email_subject"] = _text(obj.get("subject"))
        row["email_body_preview"] = _text(obj.get("body_preview"))
        # Rich text kept verbatim — this is where "saw the IG reel" is written.
        row["email_body_text"] = _text(_first(obj, "body_text", "body_preview"))
        row["email_has_reply"] = to_bool(obj.get("has_reply"))
        row["email_thread_id"] = _text(obj.get("thread_id"))
        row["email_date_sent"] = to_timestamp(obj.get("date_sent"))

    elif activity_type == "email_thread":
        row["thread_n_emails"] = to_int(obj.get("n_emails"))
        row["thread_summary"] = _text(obj.get("summary"))
        row["email_thread_id"] = _text(obj.get("id"))

    elif activity_type == "sms":
        row["sms_direction"] = _text(obj.get("direction"))
        row["sms_status"] = _text(obj.get("status"))
        row["sms_text"] = _text(obj.get("text"))
        row["sms_remote_phone"] = _text(obj.get("remote_phone"))
        row["sms_local_phone"] = _text(obj.get("local_phone"))
        row["sms_date_sent"] = to_timestamp(obj.get("date_sent"))
        row["sms_cost_cents"] = to_float(obj.get("cost"))

    elif activity_type == "whatsapp_message":
        row["whatsapp_direction"] = _text(obj.get("direction"))
        row["whatsapp_text"] = _text(_first(obj, "text", "message_markdown"))
        row["whatsapp_remote_phone"] = _text(obj.get("remote_phone"))

    elif activity_type == "meeting":
        row["meeting_status"] = _text(obj.get("status"))
        row["meeting_starts_at"] = to_timestamp(obj.get("starts_at"))
        row["meeting_ends_at"] = to_timestamp(obj.get("ends_at"))
        row["meeting_duration"] = to_int(_first(obj, "actual_duration", "duration"))
        row["meeting_outcome_id"] = _text(obj.get("outcome_id"))
        row["meeting_location"] = _text(obj.get("location"))
        row["meeting_summary"] = _text(obj.get("summary"))
        row["meeting_note"] = _text(_first(obj, "note", "user_note"))

    elif activity_type == "note":
        row["note_title"] = _text(obj.get("title"))
        row["note_text"] = _text(_first(obj, "note", "note_html"))
        row["note_pinned"] = to_bool(obj.get("pinned"))

    elif activity_type == "task_completed":
        row["task_id"] = _text(obj.get("task_id"))
        row["task_text"] = _text(_first(obj, "task_text", "text"))
        row["task_assigned_to"] = _text(obj.get("task_assigned_to"))
        row["task_assigned_to_name"] = _text(obj.get("task_assigned_to_name"))

    elif activity_type in ("lead_status_change", "opportunity_status_change"):
        row["old_status_id"] = _text(obj.get("old_status_id"))
        row["old_status_label"] = _text(obj.get("old_status_label"))
        row["old_status_type"] = _text(obj.get("old_status_type"))
        row["new_status_id"] = _text(obj.get("new_status_id"))
        row["new_status_label"] = _text(obj.get("new_status_label"))
        row["new_status_type"] = _text(obj.get("new_status_type"))
        row["old_pipeline_id"] = _text(obj.get("old_pipeline_id"))
        row["old_pipeline_name"] = _text(obj.get("old_pipeline_name"))
        row["new_pipeline_id"] = _text(obj.get("new_pipeline_id"))
        row["new_pipeline_name"] = _text(obj.get("new_pipeline_name"))
        row["change_opportunity_value"] = to_int(obj.get("opportunity_value"))  # CENTS
        row["change_opportunity_confidence"] = to_int(obj.get("opportunity_confidence"))
        row["change_opportunity_date_won"] = to_date(obj.get("opportunity_date_won"))

    elif activity_type == "form_submission":
        row["form_id"] = _text(obj.get("form_id"))
        row["form_name"] = _text(obj.get("form_name"))
        row["form_source_url"] = _text(_first(obj, "source_url", "source_url_normalized"))

    elif activity_type == "created":
        row["created_import_id"] = _text(obj.get("import_id"))

    elif activity_type == "lead_merge":
        row["merge_source_lead_id"] = _text(obj.get("source_lead_id"))
        row["merge_destination_lead_id"] = _text(obj.get("destination_lead_id"))
        row["merge_source_display_name"] = _text(obj.get("source_display_name"))
        row["merge_destination_display_name"] = _text(obj.get("destination_display_name"))
        row["merge_status"] = _text(obj.get("merge_status"))

    elif activity_type == "import_update":
        row["import_id"] = _text(obj.get("import_id"))
        row["import_reverted"] = to_bool(obj.get("reverted"))

    elif activity_type == "custom_activity":
        row["custom_activity_type_id"] = _text(obj.get("custom_activity_type_id"))
        row["custom_activity_status"] = _text(obj.get("status"))

    # ---- catch-all (bounded — see _compact_raw) --------------------------- #
    row["raw_json"] = raw_text if raw_text is not None else _compact_raw(obj)[0]
    row["ingested_at"] = ingested_at
    return row


def build_rows(payloads: list[dict], second=None, third=None) -> list[dict]:
    """Contract entry point: payloads -> deduped rows keyed on `activity_id`.

    Called as `build(payloads, ingested_at)` by the current registry, and as
    `build_rows(payloads, context, ingested_at)` by the earlier one; both are
    accepted. `context` is ignored either way — every activity already carries
    its own lead_id/opportunity_id, so the lead map adds nothing here.

    Date windows deliberately overlap by a second, and a record edited during a
    long backfill can arrive twice. For a mutable object the later fetch is the
    truth, so the last occurrence wins — unlike lead/opportunity, where a
    conflicting duplicate is a hard error in close_bq.dedupe_rows.
    """
    if isinstance(third, str):
        ingested_at = third
    elif isinstance(second, str):
        ingested_at = second
    elif second is None and third is None:
        ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    else:
        ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    objects = payloads
    rows: dict[str, dict] = {}
    skipped = 0
    replaced = 0
    bounded = 0
    for obj in objects or []:
        if not isinstance(obj, dict):
            skipped += 1
            continue
        activity_id = _text(obj.get("id"))
        if not activity_id:
            skipped += 1
            continue
        if activity_id in rows:
            replaced += 1
        raw_text, was_bounded = _compact_raw(obj)
        if was_bounded:
            bounded += 1
        rows[activity_id] = build_activity_row(obj, ingested_at, raw_text)
    if skipped:
        log.warning("%d activity payload(s) had no id and were skipped", skipped)
    if replaced:
        log.info("activity dedupe: %d duplicate fetch(es) collapsed (last copy wins)",
                 replaced)
    if bounded:
        log.info("activity: %d payload(s) hit the %d-byte raw_json bound — their "
                 "columnised fields are complete; raw_json keeps the envelope",
                 bounded, MAX_RAW_JSON_BYTES)
    return [rows[key] for key in sorted(rows)]


# The registry calls `spec.build`; older code calls `build_rows`. One function.
build = build_rows


def log_summary(rows: list[dict]) -> None:
    """One log line: rows per activity type (contract hook used by main.py)."""
    if not rows:
        log.info("%s: no rows built", TABLE)
        return
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["activity_type"]] = counts.get(row["activity_type"], 0) + 1
    log.info("%s: %d row(s) across %d type(s) — %s", TABLE, len(rows), len(counts),
             ", ".join(f"{t}={n}" for t, n in sorted(counts.items(), key=lambda kv: -kv[1])))


# --------------------------------------------------------------------------- #
# Paging: date_created windows, with a recursive bisect at the _skip ceiling
# --------------------------------------------------------------------------- #

def _iso(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _parse_iso(text: str) -> datetime.datetime:
    parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(datetime.timezone.utc)


def iter_windows(start: str, end: str, window_days: int) -> list[tuple[str, str]]:
    """[start, end] -> consecutive date_created windows (no gaps, 1s overlap).

    The one-second overlap means a record created exactly on a boundary can never
    fall between two windows; the MERGE key makes the duplicate harmless.
    """
    begin, finish = _parse_iso(start), _parse_iso(end)
    if begin > finish:
        raise ValueError(f"activity window start {start} is after end {end}")
    windows: list[tuple[str, str]] = []
    cursor = begin
    step = datetime.timedelta(days=max(1, window_days))
    while cursor <= finish:
        boundary = min(cursor + step, finish)
        windows.append((_iso(cursor), _iso(boundary)))
        if boundary == finish:
            break
        cursor = boundary
    return windows


def _fetch_window(get, start: str, end: str, page_size: int,
                  types: set[str] | None, max_rows: int | None,
                  max_pages: int, depth: int = 0) -> list[dict]:
    """Page one date window with _skip; bisect the window at the skip ceiling."""
    records: dict[str, dict] = {}
    page_size = max(1, min(PAGE_MAX, int(page_size)))
    filtered = 0
    skip = 0
    for page in range(1, max(1, max_pages) + 1):
        params: dict = {
            "_limit": page_size,
            "_skip": skip,
            # Ascending creation order: records created while we page append at
            # the end instead of shifting rows under the cursor.
            "_order_by": "date_created",
            "date_created__gte": start,
            "date_created__lte": end,
        }
        try:
            payload = get(ENDPOINT, params)
        except Exception as exc:  # noqa: BLE001 — re-raised unless it is the order param
            # Some orgs reject `_order_by` on the generic endpoint; paging is
            # still bounded by the window, so retry once without it.
            if "_order_by" in params and page == 1 and skip == 0:
                log.warning("activity: %s — retrying without _order_by", exc)
                params.pop("_order_by")
                payload = get(ENDPOINT, params)
            else:
                raise
        data = payload.get("data") or []
        for obj in data:
            activity_id = _text((obj or {}).get("id"))
            if not activity_id:
                continue
            if types is not None and normalise_type(obj) not in types:
                filtered += 1
                continue
            records[activity_id] = obj
        log.info("activity [%s .. %s] page %d: %d object(s) (_skip=%d, has_more=%s)",
                 start, end, page, len(data), skip, payload.get("has_more"))
        if max_rows is not None and len(records) >= max_rows:
            log.info("activity: stopping at the row cap (%d)", max_rows)
            return list(records.values())[:max_rows]
        if not payload.get("has_more"):
            if filtered:
                log.info("activity [%s .. %s]: %d object(s) skipped by the type filter",
                         start, end, filtered)
            return list(records.values())
        if not data:
            raise RuntimeError(
                f"activity: /activity/ said has_more=true with an empty page at _skip={skip}")
        skip += len(data)
        if skip >= SKIP_CEILING:
            # Deep history: `_skip` is capped, so split the window and recurse —
            # never silently truncate.
            begin, finish = _parse_iso(start), _parse_iso(end)
            if finish - begin < datetime.timedelta(seconds=2):
                raise RuntimeError(
                    f"activity: exceeded the {SKIP_CEILING} _skip ceiling inside a "
                    f"1-second window ({start}); refusing to truncate history")
            mid = begin + (finish - begin) / 2
            log.info("activity [%s .. %s] hit the %d skip ceiling at %d rows — bisecting at %s",
                     start, end, SKIP_CEILING, skip, _iso(mid))
            left = _fetch_window(get, start, _iso(mid), page_size, types, None,
                                 max_pages, depth + 1)
            right = _fetch_window(get, _iso(mid), end, page_size, types, None,
                                  max_pages, depth + 1)
            merged = {_text(obj["id"]): obj for obj in left + right if _text(obj.get("id"))}
            return list(merged.values())
    raise RuntimeError(f"activity: exceeded {max_pages} pages in window [{start} .. {end}]")


def fetch_window_records(get, *, start: str, end: str, window_days: int = 30,
                         page_size: int = PAGE_MAX, types: list[str] | None = None,
                         exclude_types: tuple[str, ...] = (),
                         max_rows: int | None = None,
                         max_pages: int = MAX_PAGES_PER_WINDOW) -> list[dict]:
    """Every activity in [start, end], walking date_created windows.

    `get(path, params) -> dict` is the shared client. This does paging only; it
    never touches the network itself, so it is testable with a fake `get`.
    """
    wanted = set(types) if types else None
    if wanted and exclude_types:
        wanted -= set(exclude_types)
    windows = iter_windows(start, end, window_days)
    log.info("activity: %d date window(s) of %dd over [%s .. %s]%s",
             len(windows), max(1, window_days), start, end,
             f", types={sorted(wanted)}" if wanted else "")
    records: dict[str, dict] = {}
    for window_start, window_end in windows:
        for obj in _fetch_window(get, window_start, window_end, page_size, wanted,
                                 max_rows, max_pages):
            activity_id = _text(obj.get("id"))
            if activity_id:
                records[activity_id] = obj
        if max_rows is not None and len(records) >= max_rows:
            return list(records.values())[:max_rows]
    log.info("activity: %d object(s) fetched across %d window(s)",
             len(records), len(windows))
    return list(records.values())


def default_range(days_back: int | None = None) -> tuple[str, str]:
    """(start, end) for the hourly run or a backfill."""
    now = datetime.datetime.now(datetime.timezone.utc)
    if days_back is None:
        days_back = int(os.environ.get("ACTIVITY_OVERLAP_DAYS", "14"))
    return _iso(now - datetime.timedelta(days=days_back)), _iso(now)


def fetch(client, page_size: int = PAGE_MAX,
          max_pages: int = MAX_PAGES_PER_WINDOW, max_rows: int | None = None, *,
          start: str | None = None, end: str | None = None,
          types: list[str] | None = None,
          exclude_types: tuple[str, ...] = ()) -> list[dict]:
    """Contract `fetch` hook: main.py calls this instead of the offset pager.

    `client` is the shared read-only `get(path, params) -> dict` callable — the
    module never sees the API key. An api key string is also accepted so the
    standalone CLI (and the earlier registry revision) keeps working; the key is
    only ever handed to close_client and never logged.

    Windows, not offsets: /activity/ cannot be `_skip`-paged past 35,000.
    """
    if callable(client):
        get = client
    else:  # an api key: bind the shared client here
        from close_client import close_get  # lazy: keeps offline use possible

        api_key = client

        def get(path: str, params: dict | None = None) -> dict:
            return close_get(path, api_key, params)

    now = datetime.datetime.now(datetime.timezone.utc)
    end = end or _iso(now)
    if start is None:
        start = _iso(now - datetime.timedelta(
            days=int(os.environ.get("ACTIVITY_OVERLAP_DAYS", "14"))))
    return fetch_window_records(
        get, start=start, end=end,
        window_days=int(os.environ.get("ACTIVITY_WINDOW_DAYS", "30")),
        page_size=page_size, types=types, exclude_types=exclude_types,
        max_rows=max_rows, max_pages=max_pages)


# The one table this module lands. main.py loops over `TABLES` for every
# ENABLED module, so wiring this module is one import + one MODULES entry.
TABLES: tuple[TableSpec, ...] = (
    TableSpec(
        name=TABLE,
        schema=SCHEMA,
        keys=KEYS,
        build=build_rows,
        fetch=fetch,
        source="GET /api/v1/activity/ (all types, date_created windows)",
    ),
)


# --------------------------------------------------------------------------- #
# Self-test fixtures — one payload per activity type, shaped like Close's
# (CamelCase `_type` and field names exactly as the live API sends them).
# --------------------------------------------------------------------------- #

SELF_TEST_PAYLOADS: list[dict] = [
    {
        "_type": "Call", "id": "acti_call_1", "lead_id": "lead_school_1",
        "contact_id": "cont_activities_dir", "user_id": "user_rep_7",
        "user_name": "Dana Rep",
        "activity_at": "2026-09-14T17:02:11.000000+00:00",
        "date_created": "2026-09-14T17:02:11.000000+00:00",
        "date_updated": "2026-09-14T17:09:40.000000+00:00",
        "direction": "outbound", "status": "completed", "outcome_id": "outcome_qualified",
        "disposition": "qualified", "duration": 214, "talk_time": 168,
        "is_missed": False, "has_voicemail": False,
        "recording_url": "https://api.close.com/rec/acti_call_1.mp3",
        "remote_phone": "+18055551234", "local_phone": "+18059630000",
        "note": "Activities Director, wants a ropes course for 60 students.",
        "source": "close", "organization_id": "org_1",
    },
    {
        "_type": "Email", "id": "acti_email_1", "lead_id": "lead_school_1",
        "contact_id": "cont_activities_dir", "user_id": "user_rep_7",
        "activity_at": "2026-09-15T15:20:00.000000+00:00",
        "date_created": "2026-09-15T15:20:00.000000+00:00",
        "date_updated": "2026-09-15T18:44:02.000000+00:00",
        "direction": "incoming", "status": "inbox", "subject": "Re: Sept 24 team build",
        "body_preview": "Yes! We saw the IG reel and want the same kayak morning.",
        "body_text": "Yes! We saw the IG reel and want the same kayak morning for 40.",
        "has_reply": True, "thread_id": "acti_thread_1",
        "date_sent": "2026-09-15T18:44:02.000000+00:00",
        "source": "gmail", "organization_id": "org_1",
    },
    {
        "_type": "SMS", "id": "acti_sms_1", "lead_id": "lead_school_1",
        "contact_id": "cont_activities_dir", "user_id": "user_rep_7",
        "activity_at": "2026-09-16T19:01:00.000000+00:00",
        "date_created": "2026-09-16T19:01:00.000000+00:00",
        "direction": "outbound", "status": "sent",
        "text": "Deposit link sent — shout if it does not land.", "cost": 1.0,
        "remote_phone": "+18055551234", "local_phone": "+18059630000",
        "date_sent": "2026-09-16T19:01:00.000000+00:00",
    },
    {
        "_type": "Meeting", "id": "acti_meeting_1", "lead_id": "lead_school_1",
        "user_id": "user_rep_7",
        "activity_at": "2026-09-17T16:00:00.000000+00:00",
        "date_created": "2026-09-17T15:00:00.000000+00:00",
        "status": "completed", "starts_at": "2026-09-17T16:00:00.000000+00:00",
        "ends_at": "2026-09-17T16:35:00.000000+00:00", "duration": 35,
        "actual_duration": 32, "outcome_id": "outcome_demo_booked",
        "location": "Zoom", "summary": "Walked the itinerary; wants a 9am start.",
        "note": "Site visit booked for Oct 2.",
    },
    {
        "_type": "Note", "id": "acti_note_1", "lead_id": "lead_school_1",
        "user_id": "user_rep_7",
        "activity_at": "2026-09-18T21:12:00.000000+00:00",
        "date_created": "2026-09-18T21:12:00.000000+00:00",
        "title": "Referral source", "pinned": True,
        "note": "Referred by Hotel clientco front desk — not web.",
    },
    {
        "_type": "TaskCompleted", "id": "acti_task_1", "lead_id": "lead_school_1",
        "user_id": "user_rep_7",
        "activity_at": "2026-09-19T17:00:00.000000+00:00",
        "date_created": "2026-09-19T17:00:00.000000+00:00",
        "task_id": "task_1", "task_text": "Send the deposit invoice",
        "task_assigned_to": "user_rep_7", "task_assigned_to_name": "Dana Rep",
    },
    {
        "_type": "OpportunityStatusChange", "id": "acti_osc_1",
        "lead_id": "lead_school_1", "opportunity_id": "oppo_ctb_1",
        "user_id": "user_rep_7", "activity_at": "2026-09-20T18:30:00.000000+00:00",
        "date_created": "2026-09-20T18:30:00.000000+00:00",
        "old_status_id": "stat_quote_sent", "old_status_label": "Quote Sent",
        "old_status_type": "active", "old_pipeline_id": "pipe_ctb",
        "old_pipeline_name": "clientco",
        "new_status_id": "stat_confirmed", "new_status_label": "Confirmed",
        "new_status_type": "won", "new_pipeline_id": "pipe_ctb",
        "new_pipeline_name": "clientco",
        "opportunity_value": 129800, "opportunity_value_period": "one_time",
        "opportunity_confidence": 100, "opportunity_date_won": "2026-09-20T00:00:00+00:00",
    },
    {
        "_type": "LeadStatusChange", "id": "acti_lsc_1", "lead_id": "lead_school_1",
        "user_id": "user_rep_7", "activity_at": "2026-09-10T16:00:00.000000+00:00",
        "date_created": "2026-09-10T16:00:00.000000+00:00",
        "old_status_id": "stat_potential", "old_status_label": "Potential",
        "new_status_id": "stat_qualified", "new_status_label": "Qualified",
    },
    {
        "_type": "FormSubmission", "id": "acti_form_1", "lead_id": "lead_school_1",
        "activity_at": "2026-09-09T14:03:00.000000+00:00",
        "date_created": "2026-09-09T14:03:00.000000+00:00",
        "form_id": "form_ctb_rfp", "form_name": "CTB RFP",
        "source_url": "https://clientco.com/rfp?utm_source=google&gclid=abc123",
        "values": {"school": "Westmont College"},
    },
    {
        "_type": "LeadMerge", "id": "acti_merge_1", "lead_id": "lead_school_1",
        "activity_at": "2026-09-21T10:00:00.000000+00:00",
        "date_created": "2026-09-21T10:00:00.000000+00:00",
        "source_lead_id": "lead_dup_1", "destination_lead_id": "lead_school_1",
        "source_display_name": "Westmont (dup)",
        "destination_display_name": "Westmont College",
        "merge_status": "done",
    },
    {
        "_type": "Created", "id": "acti_created_1", "lead_id": "lead_school_1",
        "activity_at": "2026-09-09T14:03:00.000000+00:00",
        "date_created": "2026-09-09T14:03:00.000000+00:00",
        "source": "form", "import_id": "import_2026_schools",
    },
    {
        "_type": "ImportUpdate", "id": "acti_import_1", "lead_id": "lead_school_1",
        "activity_at": "2026-09-23T09:00:00.000000+00:00",
        "date_created": "2026-09-23T09:00:00.000000+00:00",
        "import_id": "import_2026_schools", "reverted": False,
    },
    {
        "_type": "CustomActivity", "id": "acti_custom_1", "lead_id": "lead_school_1",
        "activity_at": "2026-09-22T16:00:00.000000+00:00",
        "date_created": "2026-09-22T16:00:00.000000+00:00",
        "custom_activity_type_id": "actitype_site_visit", "status": "published",
        "pinned": False,
    },
    {
        "_type": "EmailThread", "id": "acti_thread_meta_1", "lead_id": "lead_school_1",
        "activity_at": "2026-09-15T18:44:02.000000+00:00",
        "date_created": "2026-09-15T15:20:00.000000+00:00",
        "n_emails": 4, "summary": "Deposit + start time agreed.",
    },
    {
        "_type": "EmailReceived", "id": "acti_email_alias_1", "lead_id": "lead_school_1",
        "activity_at": "2026-09-15T15:20:00.000000+00:00",
        "date_created": "2026-09-15T15:20:00.000000+00:00",
        "direction": "incoming", "subject": "Alias type", "has_reply": True,
    },
]


# --------------------------------------------------------------------------- #
# CLI — a dev/ops tool. The hourly run is main.py.
# --------------------------------------------------------------------------- #

def _print_schema() -> None:
    print(f"-- {TABLE}: {len(SCHEMA)} columns, MERGE key {KEYS}")
    for index, (name, column_type) in enumerate(SCHEMA, start=1):
        print(f"{index:>2}. {name:<30} {column_type}")
    ddl = ",\n".join(f"  {name} {column_type}" for name, column_type in SCHEMA)
    print(f"\nCREATE TABLE IF NOT EXISTS `{TABLE}` (\n{ddl}\n);")


def _print_rows(rows: list[dict]) -> None:
    covered = sorted({row["activity_type"] for row in rows})
    print(f"\npayloads -> {len(rows)} row(s) across {len(covered)} type(s); "
          f"{len(SCHEMA)} columns; key {KEYS}")
    spine = {"activity_id", "activity_type", "lead_id", "contact_id", "opportunity_id",
             "user_id", "user_name", "activity_at", "date_created", "date_updated",
             "source", "organization_id", "raw_json", "ingested_at"}
    for row in rows:
        specific = {key: value for key, value in row.items()
                    if value is not None and key not in spine}
        print(f"{row['activity_type']:<26} {row['activity_id']:<22} "
              + "  ".join(f"{key}={value!r}" for key, value in specific.items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Close.com activities -> BigQuery")
    parser.add_argument("--self-test", action="store_true",
                        help="parse the embedded synthetic payloads and print rows")
    parser.add_argument("--parse-fixture", metavar="PATH",
                        help="parse a JSON fixture (list or {data: [...]})")
    parser.add_argument("--schema", action="store_true", help="print schema + DDL")
    parser.add_argument("--dry-run", action="store_true",
                        help="live GET, build rows, print, write nothing")
    parser.add_argument("--full-backfill", action="store_true",
                        help="walk ACTIVITY_HISTORY_DAYS (default 1095) instead")
    parser.add_argument("--since", metavar="YYYY-MM-DD", help="window start (UTC midnight)")
    parser.add_argument("--from", dest="from_ts", metavar="ISO", help="explicit start")
    parser.add_argument("--to", dest="to_ts", metavar="ISO", help="explicit end")
    parser.add_argument("--types", help="comma-separated types to include")
    parser.add_argument("--exclude-types", help="comma-separated types to drop")
    parser.add_argument("--max-rows", type=int, default=None, help="stop after N objects")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

    if args.schema or args.self_test:
        _print_schema()
    if args.self_test:
        ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        _print_rows(build_rows(SELF_TEST_PAYLOADS, None, ingested_at))
        return 0
    if args.parse_fixture:
        with open(args.parse_fixture, encoding="utf-8") as handle:
            payload = json.load(handle)
        records = payload.get("data") if isinstance(payload, dict) else payload
        ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        _print_rows(build_rows(records or [], None, ingested_at))
        return 0

    # ---- live dry run ---------------------------------------------------- #
    from close_client import get_secret  # lazy: keeps offline use possible

    api_key = os.environ.get("CLOSE_API_KEY") or get_secret(
        os.environ.get("CLOSE_SECRET_PROJECT", "darpa-pipeline"),
        os.environ.get("CLOSE_SECRET_NAME", "darpa-close-key"))

    now = datetime.datetime.now(datetime.timezone.utc)
    end = args.to_ts or _iso(now)
    if args.from_ts:
        start = args.from_ts
    elif args.since:
        start = args.since.rstrip("Z") + "T00:00:00+00:00"
    elif args.full_backfill:
        start, end = default_range(int(os.environ.get("ACTIVITY_HISTORY_DAYS", "1095")))
    else:
        start = _iso(now - datetime.timedelta(
            days=int(os.environ.get("ACTIVITY_OVERLAP_DAYS", "14"))))

    records = fetch(api_key, start=start, end=end, max_rows=args.max_rows,
                    types=[t.strip() for t in args.types.split(",")] if args.types else None,
                    exclude_types=tuple(t.strip() for t in
                                        (args.exclude_types or "").split(",") if t.strip()))
    rows = build_rows(records, None,
                      datetime.datetime.now(datetime.timezone.utc).isoformat())
    log_summary(rows)
    if args.dry_run:
        log.info("dry run: %d row(s) built, nothing written", len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())

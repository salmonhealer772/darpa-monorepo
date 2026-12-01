"""Close.com nurture engagement -> BigQuery (B5).

Three tables that separate "the ad worked" from "the follow-up worked", and carry
the one plausible path to campaign-level attribution:

    daily_close_sequence               GET /api/v1/sequence/
        the nurture definition: steps, delays, send windows, status.
    daily_close_sequence_subscription  GET /api/v1/sequence_subscription/?sequence_id=…
        who is enrolled in which sequence, and how/why it ended.  Close REJECTS
        an unfiltered list, so the pull is one page-walk per sequence.
    daily_close_form_submission        GET /api/v1/activity/form_submission/
        form fills; `source_url` is the only Close field that can carry a
        UTM/click id out of a web form.

Contract (objects/table_spec.py): ``TABLES`` is a tuple of
``TableSpec(name, schema, keys, build, fetch, source)``; main.py pulls each with
the shared read-only client, dedupes on ``keys`` and MERGEs into ``name``.
``build(payloads, ingested_at)`` is pure; ``fetch(get)`` uses ``get(path,
params) -> dict`` and never sees the API key.

Read-only guarantee
-------------------
GET list endpoints only; nothing here writes to Close.

Live-payload notes (clientco org, verified 2026-11-29)
---------------------------------------------------
* ``/sequence/`` -> 33 sequences.  The public reference leaves the body
  undocumented, so the live payload is authoritative: id, name, status,
  owner_id, created_by_id, organization_id, allow_manual_enrollment, schedule,
  steps[], timezone, dates.  ``_fields`` is honoured.
* ``/sequence_subscription/?sequence_id=…`` -> 22 fields; it does NOT include the
  documented ``subscription_history`` / ``steps_completed`` / ``time_to_goal``.
  The step audit lives on the activity stream (B3), not here.  ~2.6k enrolments
  across all 33 sequences; ``start_date`` is NULL on every row today.
* ``/activity/form_submission/`` -> ``{"data": [], "has_more": false}`` (zero
  submissions in this org).  Column names come from Close's own OpenAPI schema
  ``FormSubmissionActivity``, which explicitly defines ``source_url`` and
  ``source_url_normalized`` alongside ``values``, ``values_by_name``, ``form_id``,
  ``form_configuration_id``, ``form_name``, ``origin``, ``ip_address``.

Offline proof CLI::

    python3 objects/engagement.py --print-ddl
    python3 objects/engagement.py --fixture seqs.json --table sequence --print-rows
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
from typing import Any, Callable, Iterable

try:  # imported as objects.engagement (the loader's layout)
    from .dimensions import (DimensionsPagingError, _json_text, _text, _timestamp,
                             create_table_ddl, list_objects)
    from .table_spec import TableSpec
except ImportError:  # bare modules next to dimensions.py / table_spec.py
    from dimensions import (  # type: ignore
        DimensionsPagingError, _json_text, _text, _timestamp, create_table_ddl,
        list_objects)
    from table_spec import TableSpec  # type: ignore

log = logging.getLogger("darpa-close-loader.engagement")

NAME = "engagement"

# --------------------------------------------------------------------------- #
# daily_close_sequence — nurture definitions
# --------------------------------------------------------------------------- #
SEQUENCE_TABLE = "daily_close_sequence"
SEQUENCE_FIELDS: tuple[str, ...] = (
    "id", "name", "status", "owner_id", "created_by_id", "organization_id",
    "allow_manual_enrollment", "steps", "schedule", "timezone",
    "date_created", "date_updated",
)
SEQUENCE_SCHEMA: tuple[tuple[str, str], ...] = (
    ("sequence_id", "STRING"),           # sequence `id` (seq_...); the MERGE key
    ("sequence_name", "STRING"),         # "2023 SBCC Sports Teams"
    ("status", "STRING"),                # active / paused / …
    ("owner_id", "STRING"),              # -> dim_close_user.user_id
    ("created_by_id", "STRING"),         # -> dim_close_user.user_id
    ("organization_id", "STRING"),
    ("allow_manual_enrollment", "BOOL"),
    ("step_count", "INT64"),
    ("steps_json", "STRING"),            # ordered steps: type, delay, template ids
    ("schedule_json", "STRING"),         # send windows (weekday + start/end)
    ("timezone", "STRING"),
    ("date_created", "TIMESTAMP"),
    ("date_updated", "TIMESTAMP"),
    ("ingested_at", "TIMESTAMP"),
)
SEQUENCE_KEYS: tuple[str, ...] = ("sequence_id",)

# --------------------------------------------------------------------------- #
# daily_close_sequence_subscription — one contact's enrolment
# --------------------------------------------------------------------------- #
SUBSCRIPTION_TABLE = "daily_close_sequence_subscription"
SUBSCRIPTION_FIELDS: tuple[str, ...] = (
    "id", "sequence_id", "lead_id", "contact_id", "status", "status_reason",
    "pause_reason", "start_date", "contact_email", "contact_phone",
    "calls_assigned_to", "sender_email", "sender_name", "sender_account_id",
    "from_phone_number_id", "initial_email_id", "created_by_id", "updated_by_id",
    "date_created", "date_updated",
)
SUBSCRIPTION_SCHEMA: tuple[tuple[str, str], ...] = (
    ("subscription_id", "STRING"),       # subscription `id` (sub_...); MERGE key
    ("sequence_id", "STRING"),           # -> daily_close_sequence
    ("lead_id", "STRING"),               # -> daily_close_lead
    ("contact_id", "STRING"),            # -> daily_close_contact
    ("status", "STRING"),                # active / paused / finished / goal / error
    ("status_reason", "STRING"),         # reply-received / email-bounced / …
    ("pause_reason", "STRING"),
    ("start_date", "DATE"),              # NULL across the current org
    ("contact_email", "STRING"),         # raw PII, exactly as Close returns it
    ("contact_phone", "STRING"),
    ("calls_assigned_to_json", "STRING"),
    ("sender_email", "STRING"),
    ("sender_name", "STRING"),
    ("sender_account_id", "STRING"),
    ("from_phone_number_id", "STRING"),
    ("initial_email_id", "STRING"),
    ("created_by_id", "STRING"),
    ("updated_by_id", "STRING"),
    ("date_created", "TIMESTAMP"),
    ("date_updated", "TIMESTAMP"),
    ("ingested_at", "TIMESTAMP"),
)
SUBSCRIPTION_KEYS: tuple[str, ...] = ("subscription_id",)

# --------------------------------------------------------------------------- #
# daily_close_form_submission — the attribution long shot
# --------------------------------------------------------------------------- #
FORM_SUBMISSION_TABLE = "daily_close_form_submission"
FORM_SUBMISSION_FIELDS: tuple[str, ...] = (
    "id", "lead_id", "contact_id", "user_id", "user_name", "form_id",
    "form_configuration_id", "form_name", "source_url", "source_url_normalized",
    "origin", "ip_address", "activity_at", "values", "values_by_name",
    "date_created", "date_updated",
)
FORM_SUBMISSION_SCHEMA: tuple[tuple[str, str], ...] = (
    ("submission_id", "STRING"),         # activity `id` (acti_...); the MERGE key
    ("lead_id", "STRING"),
    ("contact_id", "STRING"),
    ("user_id", "STRING"),
    ("user_name", "STRING"),
    ("form_id", "STRING"),
    ("form_configuration_id", "STRING"),
    ("form_name", "STRING"),             # CTB RFP / school enquiry / …
    ("source_url", "STRING"),            # may carry utm_*/gclid — the whole point
    ("source_url_normalized", "STRING"),
    ("origin", "STRING"),
    ("ip_address", "STRING"),
    ("activity_at", "TIMESTAMP"),
    ("values_json", "STRING"),           # {"formfld_…": value}
    ("values_by_name_json", "STRING"),   # {"Group size": "22"} when Close sends it
    ("date_created", "TIMESTAMP"),
    ("date_updated", "TIMESTAMP"),
    ("ingested_at", "TIMESTAMP"),
)
FORM_SUBMISSION_KEYS: tuple[str, ...] = ("submission_id",)
# Close caps `_limit` at 100 on /activity/form_submission/ (verified live:
# _limit=200 -> HTTP 400 "Input should be less than or equal to 100").
FORM_SUBMISSION_PAGE_SIZE = 100


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #
def fetch_sequences(get: Callable[[str, dict], dict], **_: Any) -> list[dict]:
    """``GET /api/v1/sequence/`` — every nurture sequence."""
    return list_objects(get, "sequence", fields=SEQUENCE_FIELDS)


def fetch_subscriptions(get: Callable[[str, dict], dict], **_: Any) -> list[dict]:
    """Every enrolment, one sequence at a time.

    ``GET /sequence_subscription/`` answers ``{"error": "One of sequence_id,
    contact_id, or lead_id is required."}`` without a filter, so per-sequence is
    the only full enumeration.  Sequences themselves are a single page here.
    """
    sequences = list_objects(get, "sequence", fields=("id",))
    subscriptions: list[dict] = []
    seen: set[str] = set()
    for sequence in sequences:
        sequence_id = _text(sequence.get("id"))
        if not sequence_id:
            continue
        batch = list_objects(get, "sequence_subscription",
                             fields=SUBSCRIPTION_FIELDS,
                             extra_params={"sequence_id": sequence_id})
        for sub in batch:
            sub_id = _text(sub.get("id"))
            if sub_id and sub_id in seen:
                # One enrolment belongs to exactly one sequence; the same id
                # under two means the per-sequence read is not disjoint.
                raise DimensionsPagingError(
                    f"subscription {sub_id} appeared under more than one sequence")
            if sub_id:
                seen.add(sub_id)
        log.info("sequence %s: %d subscription(s)", sequence_id, len(batch))
        subscriptions.extend(batch)
    log.info("/%s/: %d object(s) across %d sequence(s)", SUBSCRIPTION_TABLE,
             len(subscriptions), len(sequences))
    return subscriptions


def fetch_form_submissions(get: Callable[[str, dict], dict], **_: Any) -> list[dict]:
    """``GET /api/v1/activity/form_submission/`` — every form fill.

    ``_limit`` is capped at 100 here; asking for 200 is an HTTP 400.
    """
    return list_objects(get, "activity/form_submission",
                        fields=FORM_SUBMISSION_FIELDS,
                        page_size=FORM_SUBMISSION_PAGE_SIZE)


# --------------------------------------------------------------------------- #
# Row building (pure: no network, no BigQuery, no clock)
# --------------------------------------------------------------------------- #
def _date(raw: Any) -> str | None:
    """Close date -> ISO date (the subscription's start_date is DATE, not TIMESTAMP)."""
    text = _text(raw)
    if text is None:
        return None
    try:
        return datetime.date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def build_sequence_rows(sequences: Iterable[dict], ingested_at: str) -> list[dict]:
    """One row per sequence; ``steps`` kept whole as JSON (order and delays matter)."""
    rows: list[dict] = []
    skipped = 0
    for sequence in sequences:
        if not isinstance(sequence, dict):
            skipped += 1
            continue
        sequence_id = _text(sequence.get("id"))
        if not sequence_id:
            skipped += 1
            continue
        steps = sequence.get("steps")
        steps = steps if isinstance(steps, list) else None
        enrollment = sequence.get("allow_manual_enrollment")
        rows.append({
            "sequence_id": sequence_id,
            "sequence_name": _text(sequence.get("name")),
            "status": _text(sequence.get("status")),
            "owner_id": _text(sequence.get("owner_id")),
            "created_by_id": _text(sequence.get("created_by_id")),
            "organization_id": _text(sequence.get("organization_id")),
            "allow_manual_enrollment": enrollment if isinstance(enrollment, bool) else None,
            "step_count": len(steps) if steps is not None else None,
            "steps_json": _json_text(steps),
            "schedule_json": _json_text(sequence.get("schedule")),
            "timezone": _text(sequence.get("timezone")),
            "date_created": _timestamp(sequence.get("date_created")),
            "date_updated": _timestamp(sequence.get("date_updated")),
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d sequence(s) were not objects or had no id and were skipped",
                    skipped)
    return rows


def build_subscription_rows(subscriptions: Iterable[dict], ingested_at: str) -> list[dict]:
    """One row per enrolment — exactly the 22 fields the live endpoint returns."""
    rows: list[dict] = []
    skipped = 0
    for sub in subscriptions:
        if not isinstance(sub, dict):
            skipped += 1
            continue
        subscription_id = _text(sub.get("id"))
        if not subscription_id:
            skipped += 1
            continue
        rows.append({
            "subscription_id": subscription_id,
            "sequence_id": _text(sub.get("sequence_id")),
            "lead_id": _text(sub.get("lead_id")),
            "contact_id": _text(sub.get("contact_id")),
            "status": _text(sub.get("status")),
            "status_reason": _text(sub.get("status_reason")),
            "pause_reason": _text(sub.get("pause_reason")),
            "start_date": _date(sub.get("start_date")),
            "contact_email": _text(sub.get("contact_email")),
            "contact_phone": _text(sub.get("contact_phone")),
            "calls_assigned_to_json": _json_text(sub.get("calls_assigned_to")),
            "sender_email": _text(sub.get("sender_email")),
            "sender_name": _text(sub.get("sender_name")),
            "sender_account_id": _text(sub.get("sender_account_id")),
            "from_phone_number_id": _text(sub.get("from_phone_number_id")),
            "initial_email_id": _text(sub.get("initial_email_id")),
            "created_by_id": _text(sub.get("created_by_id")),
            "updated_by_id": _text(sub.get("updated_by_id")),
            "date_created": _timestamp(sub.get("date_created")),
            "date_updated": _timestamp(sub.get("date_updated")),
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d subscription(s) were not objects or had no id and were skipped",
                    skipped)
    return rows


def build_form_submission_rows(submissions: Iterable[dict],
                               ingested_at: str) -> list[dict]:
    """One row per form fill; both source_url spellings kept, values kept as JSON.

    Translating the ``formfld_…`` keys to human names needs the `form/`
    field_definitions endpoint, which is outside this slice; `values_by_name`
    already carries the human map when Close sends it.
    """
    rows: list[dict] = []
    skipped = 0
    for submission in submissions:
        if not isinstance(submission, dict):
            skipped += 1
            continue
        submission_id = _text(submission.get("id"))
        if not submission_id:
            skipped += 1
            continue
        rows.append({
            "submission_id": submission_id,
            "lead_id": _text(submission.get("lead_id")),
            "contact_id": _text(submission.get("contact_id")),
            "user_id": _text(submission.get("user_id")),
            "user_name": _text(submission.get("user_name")),
            "form_id": _text(submission.get("form_id")),
            "form_configuration_id": _text(submission.get("form_configuration_id")),
            "form_name": _text(submission.get("form_name")),
            "source_url": _text(submission.get("source_url")),
            "source_url_normalized": _text(submission.get("source_url_normalized")),
            "origin": _text(submission.get("origin")),
            "ip_address": _text(submission.get("ip_address")),
            "activity_at": _timestamp(submission.get("activity_at")),
            "values_json": _json_text(submission.get("values")),
            "values_by_name_json": _json_text(submission.get("values_by_name")),
            "date_created": _timestamp(submission.get("date_created")),
            "date_updated": _timestamp(submission.get("date_updated")),
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d form submission(s) were not objects or had no id and were skipped",
                    skipped)
    return rows


# --------------------------------------------------------------------------- #
# The tables this module lands
# --------------------------------------------------------------------------- #
TABLES: tuple[TableSpec, ...] = (
    TableSpec(SEQUENCE_TABLE, SEQUENCE_SCHEMA, SEQUENCE_KEYS,
              build_sequence_rows, fetch_sequences, "GET /api/v1/sequence/"),
    TableSpec(SUBSCRIPTION_TABLE, SUBSCRIPTION_SCHEMA, SUBSCRIPTION_KEYS,
              build_subscription_rows, fetch_subscriptions,
              "GET /api/v1/sequence_subscription/?sequence_id=… (one walk per sequence)"),
    TableSpec(FORM_SUBMISSION_TABLE, FORM_SUBMISSION_SCHEMA, FORM_SUBMISSION_KEYS,
              build_form_submission_rows, fetch_form_submissions,
              "GET /api/v1/activity/form_submission/",
              page_size=FORM_SUBMISSION_PAGE_SIZE),
)


def summarise(rows: list[dict]) -> None:
    log.info("%s: %d row(s), statuses=%s", SEQUENCE_TABLE, len(rows),
             sorted({r["status"] for r in rows if r["status"]}))


_ENGAGEMENT = {
    "sequence": (SEQUENCE_TABLE, SEQUENCE_SCHEMA, build_sequence_rows),
    "subscription": (SUBSCRIPTION_TABLE, SUBSCRIPTION_SCHEMA, build_subscription_rows),
    "form_submission": (FORM_SUBMISSION_TABLE, FORM_SUBMISSION_SCHEMA,
                        build_form_submission_rows),
}


# --------------------------------------------------------------------------- #
# Entry point (offline proof only — main.py does the live pull)
# --------------------------------------------------------------------------- #
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Close.com sequences/subscriptions/form submissions -> BigQuery")
    parser.add_argument("--fixture", default=None,
                        help="JSON file holding objects (or {'data': [...]}); "
                             "builds rows offline, no network, no credentials")
    parser.add_argument("--table", default="sequence", choices=sorted(_ENGAGEMENT),
                        help="which object the fixture holds (default: sequence)")
    parser.add_argument("--print-rows", action="store_true",
                        help="print the built rows as JSON (with --fixture)")
    parser.add_argument("--print-ddl", action="store_true",
                        help="print the CREATE TABLE for all three tables and exit")
    args = parser.parse_args()

    project = os.environ.get("BQ_PROJECT", "darpa-pipeline")
    dataset = os.environ.get("BQ_DATASET", "darpa")

    if args.print_ddl:
        for table, schema, _ in _ENGAGEMENT.values():
            print(create_table_ddl(f"{project}.{dataset}.{table}", schema))
            print()
        return

    if not args.fixture:
        parser.error("nothing to do: pass --fixture FILE --table "
                     "{sequence,subscription,form_submission} (offline) or --print-ddl; "
                     "the live pull runs from main.py")

    with open(args.fixture, encoding="utf-8") as handle:
        payload = json.load(handle)
    objects = payload.get("data") if isinstance(payload, dict) else payload
    ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    _, _, builder = _ENGAGEMENT[args.table]
    rows = builder(objects or [], ingested_at)
    log.info("fixture: %d %s object(s) -> %d row(s)", len(objects or []), args.table,
             len(rows))
    if args.print_rows:
        print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()

"""`GET /api/v1/lead/` -> `darpa.daily_close_lead` — one row per account.

The lead is the organisation behind the money: the group, company, school or
event ("Boy Scout Troop 319", "2022 Santa Monica PD - TB - 14 Jun"), the reps
who created and last touched it, where it came from, and the trip it is for.

Columns are declared in ``SCHEMA``; ``FIELDS`` is the ``_fields`` projection sent
to Close (it must cover every non-``DERIVED`` column — a test enforces that).
``date_created`` is the record's own timestamp (kept as a TIMESTAMP so the
instant survives; ``DATE(date_created)`` in the business timezone is the day the
ad spend that bought this lead was running).

Exposes ``TABLES`` (one spec) per the table contract in ``objects/__init__.py``.
"""
from __future__ import annotations

import json
import logging
import os

import close_client
import close_fields as fields
from objects.table_spec import TableSpec

log = logging.getLogger("darpa-close-loader")

NAME = "lead"
ENDPOINT = "lead"
TABLE = "daily_close_lead"
ENABLED = True

# The `_fields` projection: only what the table stores. Trims the payload ~4x on
# /lead/ without losing anything the columns need (Close echoes `custom.<id>`
# keys for a requested `custom`).
FIELDS: tuple[str, ...] = (
    "id", "name", "display_name", "status_label", "address", "addresses",
    "contacts", "custom", "date_updated",
    # B1: the fields the audit found missing (current-stream.md §2).
    "date_created", "status_id", "created_by", "created_by_name",
    "updated_by", "updated_by_name", "description", "url", "html_url",
    "organization_id", "contact_ids", "contacts_summary",
    "primary_address_full", "primary_address_summary",
)

# (name, type) in write order. First column is the MERGE key.
SCHEMA: tuple[tuple[str, str], ...] = (
    ("lead_id", "STRING"),
    ("lead_name", "STRING"),
    ("status_label", "STRING"),
    ("address", "STRING"),
    ("lead_source", "STRING"),
    ("lead_source_channel", "STRING"),
    ("contacts_json", "STRING"),
    ("primary_email", "STRING"),
    ("primary_phone", "STRING"),
    ("trip_start_date", "DATE"),
    ("trip_end_date", "DATE"),
    ("budget", "STRING"),
    ("group_size", "STRING"),      # free text in Close ("50 students + 6 chaperones")
    ("county", "STRING"),
    ("activity_category", "STRING"),
    ("date_updated", "TIMESTAMP"),  # Close's own last-modified stamp (freshness)
    # --- B1 additions: fields the loader used to drop entirely ------------- #
    ("date_created", "TIMESTAMP"),      # when the account entered Close
    ("status_id", "STRING"),            # stage id — joins status dimensions
    ("created_by", "STRING"),
    ("created_by_name", "STRING"),
    ("updated_by", "STRING"),
    ("updated_by_name", "STRING"),
    ("description", "STRING"),          # free-text account notes
    ("url", "STRING"),                  # the company's own website
    ("html_url", "STRING"),             # deep link into Close
    ("organization_id", "STRING"),      # owning Close org
    ("contact_ids", "STRING"),          # JSON array of contact ids, in order
    ("contacts_summary", "STRING"),     # "Eric Washington +10"
    ("primary_address_full", "STRING"),     # Close's one-line render
    ("primary_address_summary", "STRING"),  # Close's short render
    # ---------------------------------------------------------------------- #
    ("ingested_at", "TIMESTAMP"),
)

KEYS: tuple[str, ...] = ("lead_id",)

# Columns built by this module rather than read straight off the payload.
DERIVED: tuple[str, ...] = (
    "lead_id", "lead_name", "address", "lead_source", "lead_source_channel",
    "contacts_json", "primary_email", "primary_phone", "trip_start_date",
    "trip_end_date", "budget", "group_size", "county", "activity_category",
    "ingested_at",
)


def build_rows(leads: list[dict], ingested_at: str) -> list[dict]:
    """One row per lead, with attribution + primary identity denormalized.

    Pure: no I/O and no clock — ``ingested_at`` is passed in, and a lead needs
    nothing fetched before it (so it ignores the run context).
    """
    rows: list[dict] = []
    skipped = 0
    for lead in leads:
        lead_id = fields.scalar(lead.get("id"))
        if not lead_id:
            skipped += 1
            continue
        source = fields.lead_source_of(lead)
        contact = fields.primary_contact_of(lead)
        contacts = lead.get("contacts") or []
        rows.append({
            "lead_id": lead_id,
            "lead_name": fields.scalar(lead.get("display_name")) or fields.scalar(lead.get("name")),
            "status_label": fields.scalar(lead.get("status_label")),
            "address": fields.format_address(lead),
            "lead_source": source,
            "lead_source_channel": fields.normalize_channel(source),
            "contacts_json": (json.dumps(contacts, separators=(",", ":"))
                              if contacts else None),
            "primary_email": fields.contact_email(contact),
            "primary_phone": fields.contact_phone(contact),
            "trip_start_date": fields.to_date(fields.custom_value(
                lead, fields.CF_TRIP_START, fields.CF_TRIP_START_NAME)),
            "trip_end_date": fields.to_date(fields.custom_value(
                lead, fields.CF_TRIP_END, fields.CF_TRIP_END_NAME)),
            "budget": fields.custom_value(lead, fields.CF_BUDGET, fields.CF_BUDGET_NAME),
            "group_size": fields.custom_value(
                lead, fields.CF_GROUP_SIZE, fields.CF_GROUP_SIZE_NAME),
            "county": fields.custom_value(lead, fields.CF_COUNTY, fields.CF_COUNTY_NAME),
            "activity_category": fields.custom_value(
                lead, fields.CF_ACTIVITY_CATEGORY, fields.CF_ACTIVITY_CATEGORY_NAME),
            "date_updated": fields.to_timestamp(lead.get("date_updated")),
            # --- B1 additions --------------------------------------------- #
            "date_created": fields.to_timestamp(lead.get("date_created")),
            "status_id": fields.scalar(lead.get("status_id")),
            "created_by": fields.scalar(lead.get("created_by")),
            "created_by_name": fields.scalar(lead.get("created_by_name")),
            "updated_by": fields.scalar(lead.get("updated_by")),
            "updated_by_name": fields.scalar(lead.get("updated_by_name")),
            "description": fields.scalar(lead.get("description")),
            "url": fields.scalar(lead.get("url")),
            "html_url": fields.scalar(lead.get("html_url")),
            "organization_id": fields.scalar(lead.get("organization_id")),
            "contact_ids": fields.json_text(lead.get("contact_ids")),
            "contacts_summary": fields.scalar(lead.get("contacts_summary")),
            "primary_address_full": fields.scalar(lead.get("primary_address_full")),
            "primary_address_summary": fields.scalar(lead.get("primary_address_summary")),
            # -------------------------------------------------------------- #
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d lead(s) had no id and were skipped", skipped)
    return rows


def log_summary(rows: list[dict]) -> None:
    """The per-run source-channel distribution (unchanged wording)."""
    counts: dict[str, int] = {}
    for row in rows:
        channel = row.get("lead_source_channel")
        if channel:
            counts[channel] = counts.get(channel, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    log.info("%s: %d row(s), %d with a source channel (%s)",
             TABLE, len(rows), sum(counts.values()),
             ", ".join(f"{c}={n}" for c, n in ordered) or "none")


def fetch_rows(get, *, max_rows: int | None = None) -> list[dict]:
    """Pull every lead through the shared read-only client."""
    page_size = max(1, min(200, int(os.environ.get("CLOSE_PAGE_SIZE", "200"))))
    max_pages = max(1, int(os.environ.get("CLOSE_MAX_PAGES", "500")))
    return close_client.fetch_all(ENDPOINT, get, close_client.projection(FIELDS),
                                  page_size, max_pages, max_rows=max_rows)


TABLES: tuple = (
    TableSpec(TABLE, SCHEMA, KEYS, build_rows, fetch_rows, "GET /api/v1/lead/"),
)


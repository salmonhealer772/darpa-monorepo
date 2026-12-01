"""`GET /api/v1/opportunity/` -> `darpa.daily_close_opportunity` — one row per deal.

The money table. ``value`` is stored raw in CENTS (636260 = $6,362.60) and is
never converted or summed across ``value_period``; ``annualized_value`` and
``annualized_expected_value`` are the same money in the same units, normalised
to a year by Close.

This is also where the audit's two biggest gaps are closed
(current-stream.md §3): ``pipeline_id``/``pipeline_name`` say which pipeline the
deal sits in, and ``user_id``/``user_name`` say which rep owns the dollar.

Anything the lead knows (attribution source, trip dates, contact identity) is
joined in from the lead by ``lead_id`` — Close stores no source on the deal. The
lead index comes from the run context (``objects.run_context``), which ``main.py``
binds after the lead pull; ``build_opportunity_rows`` also takes it explicitly so
it stays a pure, directly testable function.

Exposes ``TABLES`` (one spec) per the table contract in ``objects/__init__.py``.
"""
from __future__ import annotations

import logging
import os

import close_client
import close_fields as fields
from objects.run_context import current as current_context
from objects.table_spec import TableSpec

log = logging.getLogger("darpa-close-loader")

NAME = "opportunity"
ENDPOINT = "opportunity"
TABLE = "daily_close_opportunity"
ENABLED = True

FIELDS: tuple[str, ...] = (
    "id", "lead_id", "lead_name", "contact_id", "contact_name",
    "value", "value_currency", "value_period",
    "status_type", "status_label", "date_won", "date_lost",
    "confidence", "expected_value", "custom", "date_updated",
    # B1: the fields the audit found missing (current-stream.md §3).
    "pipeline_id", "pipeline_name", "user_id", "user_name", "date_created",
    "status_id", "status_display_name", "value_formatted", "annualized_value",
    "annualized_expected_value", "created_by", "created_by_name", "updated_by",
    "updated_by_name", "note", "note_html", "is_stalled", "suggested_action",
    "stall_status", "attachments", "organization_id",
)

# (name, type) in write order. First column is the MERGE key.
SCHEMA: tuple[tuple[str, str], ...] = (
    ("opportunity_id", "STRING"),
    ("lead_id", "STRING"),
    ("lead_name", "STRING"),
    ("contact_id", "STRING"),
    ("contact_name", "STRING"),
    ("contact_email", "STRING"),
    ("contact_phone", "STRING"),
    ("value", "INT64"),            # raw CENTS — never converted
    ("value_currency", "STRING"),
    ("value_period", "STRING"),    # one_time / monthly / annual
    ("status_type", "STRING"),     # active / won / lost
    ("status_label", "STRING"),
    ("date_won", "DATE"),
    ("date_lost", "DATE"),
    ("confidence", "INT64"),
    ("expected_value", "FLOAT64"),
    ("lead_source", "STRING"),
    ("lead_source_channel", "STRING"),
    ("trip_start_date", "DATE"),
    ("trip_end_date", "DATE"),
    ("date_updated", "TIMESTAMP"),  # Close's own last-modified stamp (freshness)
    # --- B1 additions: fields the loader used to drop entirely ------------- #
    ("pipeline_id", "STRING"),          # which pipeline the deal sits in
    ("pipeline_name", "STRING"),
    ("user_id", "STRING"),              # the rep who owns the deal
    ("user_name", "STRING"),
    ("date_created", "TIMESTAMP"),      # when the deal was opened
    ("status_id", "STRING"),            # stable stage id
    ("status_display_name", "STRING"),  # "Repeat Client: Not rebooking"
    ("value_formatted", "STRING"),      # "$6,362.60" — display only
    ("annualized_value", "INT64"),             # CENTS, normalised to a year
    ("annualized_expected_value", "FLOAT64"),  # CENTS, probability-weighted
    ("created_by", "STRING"),
    ("created_by_name", "STRING"),
    ("updated_by", "STRING"),
    ("updated_by_name", "STRING"),
    ("note", "STRING"),                 # free-text deal note, raw
    ("note_html", "STRING"),            # same note as Close HTML, raw
    ("is_stalled", "BOOL"),
    ("suggested_action", "STRING"),     # JSON object (Close's AI next step)
    ("stall_status", "STRING"),         # JSON object (Close's stall diagnosis)
    ("attachments", "STRING"),          # JSON array of file descriptors
    ("organization_id", "STRING"),
    # ---------------------------------------------------------------------- #
    ("ingested_at", "TIMESTAMP"),
)

KEYS: tuple[str, ...] = ("opportunity_id",)

# Columns built by this module rather than read straight off the payload.
DERIVED: tuple[str, ...] = (
    "opportunity_id", "contact_email", "contact_phone", "lead_source",
    "lead_source_channel", "trip_start_date", "trip_end_date", "ingested_at",
)


def build_opportunity_rows(opportunities: list[dict], leads_by_id: dict,
                           ingested_at: str) -> list[dict]:
    """One row per opportunity, joined to its lead for source + contact identity.

    Pure: the lead index and the clock are arguments, so this is directly
    testable and reproducible.
    """
    leads_by_id = leads_by_id or {}
    rows: list[dict] = []
    skipped = 0
    orphaned = 0
    for opp in opportunities:
        opportunity_id = fields.scalar(opp.get("id"))
        if not opportunity_id:
            skipped += 1
            continue
        lead_id = fields.scalar(opp.get("lead_id"))
        lead = leads_by_id.get(lead_id or "")
        if lead is None:
            orphaned += 1
        contact = fields.resolve_contact(lead, fields.scalar(opp.get("contact_id")))
        # Trip dates live on the opportunity when the rep filled them there;
        # fall back to the lead's copy.
        trip_start = (fields.custom_value(opp, fields.CF_TRIP_START, fields.CF_TRIP_START_NAME)
                      or (fields.custom_value(lead, fields.CF_TRIP_START,
                                              fields.CF_TRIP_START_NAME) if lead else None))
        trip_end = (fields.custom_value(opp, fields.CF_TRIP_END, fields.CF_TRIP_END_NAME)
                    or (fields.custom_value(lead, fields.CF_TRIP_END,
                                            fields.CF_TRIP_END_NAME) if lead else None))
        source = fields.lead_source_of(lead) if lead else None
        rows.append({
            "opportunity_id": opportunity_id,
            "lead_id": lead_id,
            "lead_name": fields.scalar(opp.get("lead_name")) or (
                fields.scalar(lead.get("display_name")) if lead else None),
            "contact_id": fields.scalar(opp.get("contact_id")),
            "contact_name": fields.scalar(opp.get("contact_name")),
            "contact_email": fields.contact_email(contact),
            "contact_phone": fields.contact_phone(contact),
            "value": fields.to_int(opp.get("value")),          # raw cents
            "value_currency": fields.scalar(opp.get("value_currency")),
            "value_period": fields.scalar(opp.get("value_period")),
            "status_type": fields.scalar(opp.get("status_type")),
            "status_label": fields.scalar(opp.get("status_label")),
            "date_won": fields.to_date(opp.get("date_won")),
            "date_lost": fields.to_date(opp.get("date_lost")),
            "confidence": fields.to_int(opp.get("confidence")),
            "expected_value": fields.to_float(opp.get("expected_value")),
            "lead_source": source,
            "lead_source_channel": fields.normalize_channel(source),
            "trip_start_date": fields.to_date(trip_start),
            "trip_end_date": fields.to_date(trip_end),
            "date_updated": fields.to_timestamp(opp.get("date_updated")),
            # --- B1 additions --------------------------------------------- #
            "pipeline_id": fields.scalar(opp.get("pipeline_id")),
            "pipeline_name": fields.scalar(opp.get("pipeline_name")),
            "user_id": fields.scalar(opp.get("user_id")),
            "user_name": fields.scalar(opp.get("user_name")),
            "date_created": fields.to_timestamp(opp.get("date_created")),
            "status_id": fields.scalar(opp.get("status_id")),
            "status_display_name": fields.scalar(opp.get("status_display_name")),
            "value_formatted": fields.scalar(opp.get("value_formatted")),
            "annualized_value": fields.to_int(opp.get("annualized_value")),
            "annualized_expected_value": fields.to_float(
                opp.get("annualized_expected_value")),
            "created_by": fields.scalar(opp.get("created_by")),
            "created_by_name": fields.scalar(opp.get("created_by_name")),
            "updated_by": fields.scalar(opp.get("updated_by")),
            "updated_by_name": fields.scalar(opp.get("updated_by_name")),
            "note": fields.scalar(opp.get("note")),
            "note_html": fields.scalar(opp.get("note_html")),
            "is_stalled": fields.to_bool(opp.get("is_stalled")),
            "suggested_action": fields.json_text(opp.get("suggested_action")),
            "stall_status": fields.json_text(opp.get("stall_status")),
            "attachments": fields.json_text(opp.get("attachments")),
            "organization_id": fields.scalar(opp.get("organization_id")),
            # -------------------------------------------------------------- #
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d opportunity(ies) had no id and were skipped", skipped)
    if orphaned:
        log.warning("%d opportunity(ies) point at a lead that was not returned — "
                    "source/contact left NULL for them", orphaned)
    return rows


def log_summary(rows: list[dict]) -> None:
    """The per-run won/lost/active split (unchanged wording)."""
    log.info("%s: %d row(s), %d won, %d lost, %d active",
             TABLE, len(rows),
             sum(1 for r in rows if r["status_type"] == "won"),
             sum(1 for r in rows if r["status_type"] == "lost"),
             sum(1 for r in rows if r["status_type"] == "active"))


def build_rows(opportunities: list[dict], ingested_at: str) -> list[dict]:
    """Table-contract builder: joins against the lead index bound for this run."""
    return build_opportunity_rows(opportunities, current_context().leads_by_id,
                                  ingested_at)


def fetch_rows(get, *, max_rows: int | None = None) -> list[dict]:
    """Pull every opportunity through the shared read-only client."""
    page_size = max(1, min(200, int(os.environ.get("CLOSE_PAGE_SIZE", "200"))))
    max_pages = max(1, int(os.environ.get("CLOSE_MAX_PAGES", "500")))
    return close_client.fetch_all(ENDPOINT, get, close_client.projection(FIELDS),
                                  page_size, max_pages, max_rows=max_rows)


TABLES: tuple = (
    TableSpec(TABLE, SCHEMA, KEYS, build_rows, fetch_rows,
              "GET /api/v1/opportunity/"),
)


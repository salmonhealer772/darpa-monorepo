"""Close.com contacts -> BigQuery ``daily_close_contact``.

Owner: B2.  Declares one table in the registry contract
(``objects/__init__.py``): ``TABLE``, ``ENDPOINT``, ``FIELDS``, ``SCHEMA``,
``KEYS``, ``build_rows`` and a ``fetch`` that takes the shared read-only client
``get(path, params) -> dict``.  ``main.py`` pulls it, dedupes on ``KEYS``,
MERGEs into ``TABLE`` and asserts the key is unique — the same path the lead and
opportunity tables take.  Nothing here imports the client, the loader or the
GCP SDKs, so it loads cleanly inside ``objects/__init__.py``.

Why this table exists
---------------------
Before this table a person existed in the warehouse only as an opaque
``contacts_json`` blob on the lead, with just the FIRST email and phone lifted
into ``primary_email``/``primary_phone``.  This table is one row per person with
**every** email and phone they have, so a person's second and third address are
queryable instead of buried in JSON.  That is what raises the match rate from
Close contacts to clientco bookings (and to GA4 users), which is the binding
constraint on cross-channel attribution.

Read-only guarantee
-------------------
Only ``GET /api/v1/contact/`` and ``GET /api/v1/lead/`` are issued, through the
injected ``get`` callable.  Nothing here writes to Close, and the module never
sees the API key.

The 15,000-row ceiling (measured, not assumed)
----------------------------------------------
``GET /contact/`` is offset-paginated, and Close rejects ``_skip`` > 15,000 with
``400 {"field": ["_skip"], "msg": "Input should be less than or equal to
15000"}``.  On the live tenant that reaches **15,200 of 21,838 contacts** — 30%
of people would be silently missing if the offset walk were trusted alone
(``date_created__gte`` filters are accepted but silently ignored by this
endpoint, so date windowing does not help: every window returns the same rows).

Every contact carries a ``lead_id``, and ``GET /lead/`` returns each lead's full
``contacts[]`` array inline (same fields: emails, phones, title, urls, timezone,
custom, created/updated).  The lead list is ~12k rows and paginates well under
the ceiling, so *walking leads* is the complete, still GET-only path.

``fetch()`` therefore unions both sources — the canonical ``/contact/`` objects
plus the lead-inline ones — and dedupes on ``contact_id``.  It never silently
truncates: hitting the ceiling is logged, the rows already read are kept, and
the lead walk supplies everyone the ceiling hides (measured: 15,200 + 6,638 =
21,838 distinct people).

Conventions inherited from the loader, deliberately:

* MERGE on a stable id (``contact_id``) -> idempotent; a re-run can never
  duplicate a row.
* PII (email / phone) is stored raw exactly as Close returns it — hashing is
  the threading layer's job, not this loader's.
* Arrays (``emails``, ``phones``, ``urls``, contact custom fields) are stored as
  JSON **text** in STRING columns, the same convention as
  ``daily_close_lead.contacts_json``.
* Timestamps are stored only when Close actually sent a time; a bare date is
  NULL, never promoted to midnight. Absent stays NULL, never ``0``/``""``.

CLI (offline proof, no credentials needed)::

    python3 objects/contact.py --fixture payloads.json --print-rows
    python3 objects/contact.py --print-ddl
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
from typing import Any, Callable, Iterable, Sequence

log = logging.getLogger("darpa-close-loader.contact")

# --------------------------------------------------------------------------- #
# Table contract read by objects/__init__.py and main.py
# --------------------------------------------------------------------------- #
NAME = "contact"
ENDPOINT = "contact"
TABLE = "daily_close_contact"
KEYS: tuple[str, ...] = ("contact_id",)

# Only what this table stores.  `custom` is requested so contact-level custom
# fields ride along.  Anything not listed here lands as NULL rather than
# widening the payload.
FIELDS: tuple[str, ...] = (
    "id", "lead_id", "name", "display_name", "title",
    "emails", "phones", "urls",
    "date_created", "date_updated",
    "created_by", "updated_by",
    "timezone", "timezone_source",
    "custom",
)

SCHEMA: tuple[tuple[str, str], ...] = (
    ("contact_id", "STRING"),           # contact `id` (cont_...); the MERGE key
    ("lead_id", "STRING"),              # owning lead -> daily_close_lead.lead_id
    ("name", "STRING"),
    ("display_name", "STRING"),         # name, else email/phone/"Unnamed"
    ("title", "STRING"),                # "Activities Director", "Head of Year 9"
    # Full arrays as JSON text: every address / number the person has, not just
    # the first.  emails[] = {email, type, is_unsubscribed};
    # phones[]  = {phone (E.164), type, phone_formatted, country}.
    ("emails", "STRING"),
    ("phones", "STRING"),
    # Convenience mirrors of emails[0] / phones[0] so the common join needs no
    # JSON unpacking.  Same semantics as the lead table's primary_email/_phone.
    ("primary_email", "STRING"),
    ("primary_phone", "STRING"),
    ("timezone", "STRING"),             # IANA tz at the person's address
    ("timezone_source", "STRING"),      # manual / inferred_from_phone_number / ...
    ("urls", "STRING"),                 # JSON: [{url, type}] (LinkedIn, school site)
    ("custom_json", "STRING"),          # JSON: contact custom field values
    ("created_by", "STRING"),           # rep who added the person (user id)
    ("updated_by", "STRING"),           # rep who last touched the person
    ("date_created", "TIMESTAMP"),      # when the person entered Close
    ("date_updated", "TIMESTAMP"),
    ("ingested_at", "TIMESTAMP"),       # when DARPA copied the row (audit only)
)

LEADS_PATH = "lead"
LEAD_CONTACT_FIELDS = "id,contacts"          # the lead walk needs nothing else
DEFAULT_PAGE_SIZE = 200                      # same page size the lead pull uses
DEFAULT_MAX_PAGES = 500                      # safety valve (100k rows/run)
# Measured: GET /contact/ rejects _skip > 15000.  Overridable so the value can
# be raised if Close moves the ceiling, and lowered in tests.
DEFAULT_CONTACT_SKIP_CEILING = 15000

# Keys kept from each nested object.  Anything else Close might add later is
# dropped rather than dragged into a column nobody queries; the raw payload is
# still reachable with --print-rows or a live GET.
EMAIL_KEYS = ("email", "type", "is_unsubscribed")
PHONE_KEYS = ("phone", "type", "phone_formatted", "country")
URL_KEYS = ("url", "type")


class ContactPagingError(RuntimeError):
    """The contact list paginated in a way we cannot trust (or cannot finish).

    ``partial`` carries the rows successfully read before the failure, so a
    caller that can complete the data another way (``fetch`` uses the lead walk)
    does not have to throw away 15,000 perfectly good, canonical contact objects
    just because the offset ceiling cut the tail off.
    """

    def __init__(self, message: str, partial: list[dict] | None = None) -> None:
        super().__init__(message)
        self.partial = list(partial or [])


# --------------------------------------------------------------------------- #
# Small typed conversions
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


def _text(value: Any) -> str | None:
    """Any Close value -> a stripped non-empty string (lists joined by '; ')."""
    if value is None:
        return None
    if isinstance(value, list):
        parts = [str(v).strip() for v in value if v is not None and str(v).strip()]
        return "; ".join(parts) or None
    if isinstance(value, dict):
        return None
    text = str(value).strip()
    return text or None


def _json_text(value: Any) -> str | None:
    """Compact JSON text for a STRING column, or None when there is nothing."""
    if value is None:
        return None
    if isinstance(value, (list, dict)) and not value:
        return None
    return json.dumps(value, separators=(",", ":"), default=str)


def _timestamp(raw: Any) -> str | None:
    """Close ISO timestamp -> the string BigQuery's TIMESTAMP() accepts.

    A bare date is NOT promoted to midnight — that would invent a time Close
    never recorded — so it lands as NULL, exactly like the existing loader.
    """
    text = _text(raw)
    if text is None or "T" not in text:
        return None
    try:
        datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return text


def _trimmed_array(value: Any, keys: tuple[str, ...]) -> list[dict]:
    """Nested objects -> list of dicts holding only `keys` (everything else out)."""
    items: list[dict] = []
    if not isinstance(value, list):
        return items
    for entry in value:
        if isinstance(entry, dict):
            kept = {k: entry.get(k) for k in keys if k in entry}
            if kept:
                items.append(kept)
        elif entry is not None:
            # Defensive: a bare string where an object was documented.
            items.append({keys[0]: entry})
    return items


def contact_emails(contact: dict) -> list[dict]:
    return _trimmed_array(contact.get("emails"), EMAIL_KEYS)


def contact_phones(contact: dict) -> list[dict]:
    return _trimmed_array(contact.get("phones"), PHONE_KEYS)


def primary_email_of(emails: Sequence[dict]) -> str | None:
    for entry in emails:
        email = _text(entry.get("email"))
        if email:
            return email
    return None


def primary_phone_of(phones: Sequence[dict]) -> str | None:
    for entry in phones:
        phone = _text(entry.get("phone_formatted")) or _text(entry.get("phone"))
        if phone:
            return phone
    return None


def custom_values(contact: dict) -> dict:
    """Contact custom field values, however Close exposes them.

    Two documented shapes, both live: the value map under ``custom`` (keyed by
    field display name, what ``/contact/`` returns) and flattened top-level
    ``custom.<field_id>`` keys (what the lead-inline contacts carry, e.g.
    ``custom.ccf_...``).  Both are merged so a field is never lost because we
    looked in only one place.
    """
    merged: dict = {}
    custom = contact.get("custom")
    if isinstance(custom, dict):
        for key, value in custom.items():
            if value is not None:
                merged[key] = value
    for key, value in contact.items():
        if key.startswith("custom.") and value is not None:
            merged.setdefault(key[len("custom."):], value)
    return merged


# --------------------------------------------------------------------------- #
# Fetching (offset pagination over the shared client)
# --------------------------------------------------------------------------- #
def fetch_contacts(
    get: Callable[[str, dict], dict],
    *,
    page_size: int | None = None,
    max_pages: int | None = None,
    max_contacts: int | None = None,
    skip_ceiling: int | None = None,
) -> list[dict]:
    """Walk ``GET /contact/`` with ``_skip``/``_limit`` until ``has_more`` is false.

    Raises ``ContactPagingError`` — never truncates silently — when Close's
    ``_skip`` ceiling is reached with rows still pending, or when a page repeats
    an id or claims ``has_more`` while empty.  ``fetch()`` is the complete pull.
    """
    limit = min(DEFAULT_PAGE_SIZE, max(1, page_size or _env_int(
        "CLOSE_PAGE_SIZE", DEFAULT_PAGE_SIZE)))
    pages_cap = max(1, max_pages if max_pages is not None else _env_int(
        "CLOSE_MAX_PAGES", DEFAULT_MAX_PAGES))
    ceiling = (DEFAULT_CONTACT_SKIP_CEILING if skip_ceiling is None
               else skip_ceiling)
    projection = ",".join(FIELDS)

    contacts: list[dict] = []
    skip = 0
    seen: set[str] = set()
    total: Any = None
    page = 0
    for page in range(1, pages_cap + 1):
        payload = get(ENDPOINT, {
            "_limit": limit,
            "_skip": skip,
            "_fields": projection,
        })
        if not isinstance(payload, dict):
            raise ContactPagingError(
                f"/{ENDPOINT}/ returned {type(payload).__name__}, not a JSON object")
        data = payload.get("data") or []
        if not isinstance(data, list):
            raise ContactPagingError(
                f"/{ENDPOINT}/ data is {type(data).__name__}, not a list")
        total = payload.get("total_results")

        for obj in data:
            if not isinstance(obj, dict):
                continue
            oid = _text(obj.get("id"))
            if oid and oid in seen:
                # A paging defect that repeats an object would inflate the
                # table silently — treat it as a hard error.
                raise ContactPagingError(
                    f"/{ENDPOINT}/ returned {oid} twice at _skip={skip}; "
                    "paging is unstable")
            if oid:
                seen.add(oid)
            contacts.append(obj)

        log.info("/%s/ page %d: %d contact(s) (_skip=%d, has_more=%s)",
                 ENDPOINT, page, len(data), skip, payload.get("has_more"))
        if not payload.get("has_more"):
            break
        if not data:
            raise ContactPagingError(
                f"/{ENDPOINT}/ said has_more=true with an empty page at _skip={skip}")
        if max_contacts is not None and len(contacts) >= max_contacts:
            log.info("/%s/: stopping at the max-contacts cap (%d)",
                     ENDPOINT, max_contacts)
            return contacts[:max_contacts]
        skip += len(data)
        if skip > ceiling:
            # Refuse to ask for an offset Close will 400 on, and refuse to
            # present a partial list as if it were the whole table.
            raise ContactPagingError(
                f"/{ENDPOINT}/ hit Close's _skip ceiling ({ceiling}) after "
                f"{len(contacts)} contact(s) with more rows pending — the lead "
                "walk supplies the rest", partial=contacts)
    else:
        raise ContactPagingError(
            f"/{ENDPOINT}/ hit the page cap ({pages_cap}) with more rows "
            "available; raise CLOSE_MAX_PAGES rather than truncating the table",
            partial=contacts)

    log.info("/%s/: %d contact(s) fetched across %d page(s) (total_results=%s)",
             ENDPOINT, len(contacts), page, total)
    return contacts


def fetch_contacts_via_leads(
    get: Callable[[str, dict], dict],
    *,
    page_size: int | None = None,
    max_pages: int | None = None,
    max_contacts: int | None = None,
) -> list[dict]:
    """Collect every contact by walking ``GET /lead/`` and its inline ``contacts[]``.

    The complete, GET-only path around Close's ``_skip`` ceiling on ``/contact/``:
    a contact belongs to exactly one lead, and the lead list is small enough to
    paginate end to end.  The inline objects carry the same fields the contact
    resource does, so nothing is degraded — and ``lead_id`` is guaranteed on
    every object even if a payload omits it.
    """
    limit = min(DEFAULT_PAGE_SIZE, max(1, page_size or _env_int(
        "CLOSE_PAGE_SIZE", DEFAULT_PAGE_SIZE)))
    pages_cap = max(1, max_pages if max_pages is not None else _env_int(
        "CLOSE_MAX_PAGES", DEFAULT_MAX_PAGES))

    contacts: dict[str, dict] = {}
    skip = 0
    page = 0
    for page in range(1, pages_cap + 1):
        payload = get(LEADS_PATH, {
            "_limit": limit,
            "_skip": skip,
            "_fields": LEAD_CONTACT_FIELDS,
        })
        if not isinstance(payload, dict):
            raise ContactPagingError(
                f"/{LEADS_PATH}/ returned {type(payload).__name__}, not a JSON object")
        data = payload.get("data") or []
        if not isinstance(data, list):
            raise ContactPagingError(
                f"/{LEADS_PATH}/ data is {type(data).__name__}, not a list")

        for lead in data:
            if not isinstance(lead, dict):
                continue
            lead_id = _text(lead.get("id"))
            for contact in lead.get("contacts") or []:
                if not isinstance(contact, dict):
                    continue
                contact_id = _text(contact.get("id"))
                if not contact_id or contact_id in contacts:
                    continue
                if lead_id and not contact.get("lead_id"):
                    contact = dict(contact, lead_id=lead_id)
                contacts[contact_id] = contact

        log.info("/%s/ page %d: %d lead(s), %d contact(s) so far (_skip=%d, has_more=%s)",
                 LEADS_PATH, page, len(data), len(contacts), skip,
                 payload.get("has_more"))
        if not payload.get("has_more"):
            break
        if not data:
            raise ContactPagingError(
                f"/{LEADS_PATH}/ said has_more=true with an empty page at _skip={skip}")
        if max_contacts is not None and len(contacts) >= max_contacts:
            log.info("/%s/: stopping at the max-contacts cap (%d)",
                     LEADS_PATH, max_contacts)
            return list(contacts.values())[:max_contacts]
        skip += len(data)
    else:
        raise ContactPagingError(
            f"/{LEADS_PATH}/ hit the page cap ({pages_cap}) with more leads available; "
            "raise CLOSE_MAX_PAGES rather than missing people")

    log.info("/%s/: %d contact(s) collected from %d lead page(s)",
             LEADS_PATH, len(contacts), page)
    return list(contacts.values())


def fetch_all_contacts(
    get: Callable[[str, dict], dict],
    *,
    page_size: int | None = None,
    max_pages: int | None = None,
    max_contacts: int | None = None,
) -> list[dict]:
    """Complete contact set: ``/contact/`` objects unioned with lead-inline ones.

    The canonical contact resource wins when a person appears in both (it is the
    object the rest of the API points at); the lead walk supplies everyone the
    offset ceiling hides.  A failure of either source is logged and the union
    still returns what it has — but if *both* fail, the error propagates rather
    than producing an empty success.
    """
    by_id: dict[str, dict] = {}
    errors: list[str] = []

    try:
        direct = fetch_contacts(get, page_size=page_size, max_pages=max_pages,
                                max_contacts=max_contacts)
        for contact in direct:
            contact_id = _text(contact.get("id"))
            if contact_id:
                by_id[contact_id] = contact
        log.info("/%s/: contributed %d contact(s)", ENDPOINT, len(by_id))
    except ContactPagingError as exc:
        errors.append(f"{ENDPOINT}: {exc}")
        for contact in exc.partial:
            contact_id = _text(contact.get("id"))
            if contact_id:
                by_id.setdefault(contact_id, contact)
        log.warning("contact list incomplete (%s) — kept %d row(s) from it and "
                    "relying on the lead walk for the rest", exc, len(exc.partial))

    try:
        from_leads = fetch_contacts_via_leads(get, page_size=page_size,
                                              max_pages=max_pages,
                                              max_contacts=max_contacts)
        added = 0
        for contact in from_leads:
            contact_id = _text(contact.get("id"))
            if contact_id and contact_id not in by_id:
                by_id[contact_id] = contact
                added += 1
        log.info("/%s/: contributed %d more contact(s) the offset walk could not reach",
                 LEADS_PATH, added)
    except ContactPagingError as exc:
        errors.append(f"{LEADS_PATH}: {exc}")
        log.warning("lead walk failed (%s)", exc)

    if not by_id and errors:
        raise ContactPagingError("no contacts could be read: " + "; ".join(errors))

    merged = list(by_id.values())
    if max_contacts is not None:
        merged = merged[:max_contacts]
    log.info("contact union: %d distinct contact(s)%s", len(merged),
             "" if not errors else f" (partial: {'; '.join(errors)})")
    return merged


def fetch(get: Callable[[str, dict], dict], *, max_rows: int | None = None) -> list[dict]:
    """Registry entry point: the shared client in, contact payloads out.

    ``max_rows`` is the loader's smoke-test cap (``--max-leads`` style); it is
    applied to both sources so a smoke run stays small.
    """
    return fetch_all_contacts(get, max_contacts=max_rows)


# --------------------------------------------------------------------------- #
# Row building
# --------------------------------------------------------------------------- #
def build_contact_rows(contacts: Iterable[dict], ingested_at: str) -> list[dict]:
    """One row per contact.  Pure: no network, no BigQuery, no clock."""
    rows: list[dict] = []
    skipped = 0
    for contact in contacts:
        if not isinstance(contact, dict):
            skipped += 1
            continue
        contact_id = _text(contact.get("id"))
        if not contact_id:
            skipped += 1
            continue
        emails = contact_emails(contact)
        phones = contact_phones(contact)
        rows.append({
            "contact_id": contact_id,
            "lead_id": _text(contact.get("lead_id")),
            "name": _text(contact.get("name")),
            "display_name": _text(contact.get("display_name")),
            "title": _text(contact.get("title")),
            "emails": _json_text(emails),
            "phones": _json_text(phones),
            "primary_email": primary_email_of(emails),
            "primary_phone": primary_phone_of(phones),
            "timezone": _text(contact.get("timezone")),
            "timezone_source": _text(contact.get("timezone_source")),
            "urls": _json_text(_trimmed_array(contact.get("urls"), URL_KEYS)),
            "custom_json": _json_text(custom_values(contact)),
            "created_by": _text(contact.get("created_by")),
            "updated_by": _text(contact.get("updated_by")),
            "date_created": _timestamp(contact.get("date_created")),
            "date_updated": _timestamp(contact.get("date_updated")),
            "ingested_at": ingested_at,
        })
    if skipped:
        log.warning("%d contact(s) had no id and were skipped", skipped)
    return rows


#: The registry name for :func:`build_contact_rows`.
build_rows = build_contact_rows


def summarise_contacts(rows: Sequence[dict]) -> dict[str, int]:
    """Coverage counts — this is what the table exists to lift."""
    return {
        "rows": len(rows),
        "with_email": sum(1 for r in rows if r["primary_email"]),
        "with_phone": sum(1 for r in rows if r["primary_phone"]),
        "with_multiple_emails": sum(
            1 for r in rows if r["emails"] and r["emails"].count('"email"') > 1),
        "with_multiple_phones": sum(
            1 for r in rows if r["phones"] and r["phones"].count('"phone"') > 1),
        "with_title": sum(1 for r in rows if r["title"]),
        "with_custom": sum(1 for r in rows if r["custom_json"]),
        "distinct_leads": len({r["lead_id"] for r in rows if r["lead_id"]}),
    }


def log_summary(rows: Sequence[dict]) -> None:
    """The run-log line main.py emits for this table (same hook other modules use)."""
    log.info("%s: %s", TABLE, summarise_contacts(rows))


# --------------------------------------------------------------------------- #
# DDL / MERGE text (documentation + the proof; close_bq owns the live MERGE)
# --------------------------------------------------------------------------- #
def create_table_ddl(table_id: str,
                     schema: tuple[tuple[str, str], ...] = SCHEMA) -> str:
    """The CREATE TABLE this object owns, straight from SCHEMA."""
    columns = ",\n  ".join(f"{name} {typ}" for name, typ in schema)
    return f"CREATE TABLE IF NOT EXISTS `{table_id}` (\n  {columns}\n)"


def _select_expression(name: str, typ: str) -> str:
    """JSON -> typed column. Rows arrive as a STRING parameter in close_bq."""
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


def build_merge_sql(table_id: str, schema: tuple[tuple[str, str], ...] = SCHEMA,
                    key_columns: tuple[str, ...] = KEYS) -> str:
    """The idempotent MERGE, same shape as the loader's close_bq.upsert_bq()."""
    columns = [name for name, _ in schema]
    select = ",\n    ".join(
        f"{_select_expression(name, typ)} AS {name}" for name, typ in schema
    )
    on = " AND ".join(f"T.{c} = S.{c}" for c in key_columns)
    updates = ", ".join(f"{c} = S.{c}" for c in columns if c not in key_columns)
    insert_columns = ", ".join(columns)
    insert_values = ", ".join(f"S.{c}" for c in columns)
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
  INSERT ({insert_columns})
  VALUES ({insert_values})
"""


# --------------------------------------------------------------------------- #
# Entry point (offline proof only — main.py does the live pull)
# --------------------------------------------------------------------------- #
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Close.com contacts -> BigQuery (daily_close_contact)")
    parser.add_argument("--fixture", default=None,
                        help="JSON file holding contact objects (or {'data': [...]}): "
                             "builds rows offline, no network, no credentials")
    parser.add_argument("--print-rows", action="store_true",
                        help="print the built rows as JSON (with --fixture)")
    parser.add_argument("--print-ddl", action="store_true",
                        help="print the CREATE TABLE for daily_close_contact and exit")
    args = parser.parse_args()

    if args.print_ddl:
        project = os.environ.get("BQ_PROJECT", "darpa-pipeline")
        dataset = os.environ.get("BQ_DATASET", "darpa")
        print(create_table_ddl(f"{project}.{dataset}.{TABLE}"))
        return

    if not args.fixture:
        parser.error("nothing to do: pass --fixture FILE (offline) or --print-ddl; "
                     "the live pull runs from main.py through the shared client")

    with open(args.fixture, encoding="utf-8") as handle:
        payload = json.load(handle)
    contacts = payload.get("data") if isinstance(payload, dict) else payload
    ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    rows = build_rows(contacts or [], ingested_at)
    ids = [row["contact_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate contact_id in the fixture — a MERGE would fail")
    log.info("fixture: %d contact(s) -> %d row(s) %s",
             len(contacts or []), len(rows), summarise_contacts(rows))
    if args.print_rows:
        print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()

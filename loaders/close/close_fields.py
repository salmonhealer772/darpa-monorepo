"""Field helpers for the Close.com loader — pure functions, no I/O.

Everything that turns a raw Close JSON object into a column value lives here so
the per-object modules (``objects/lead.py``, ``objects/opportunity.py``, …) stay
declarative and every one of them coerces values the same way:

  * ``scalar`` / ``custom_value``     — one non-empty string out of Close's
    two-key custom-field form (``custom.<field_id>`` and ``custom["<name>"]``).
  * ``to_date`` / ``to_timestamp``    — Close's date and timestamp forms into
    values BigQuery's ``DATE()`` / ``TIMESTAMP()`` accept. Timestamps are shifted
    into the business timezone before a date is taken, so a deal lost at 18:00
    Pacific (01:00 UTC next day) keeps its local day.
  * ``to_int`` / ``to_float`` / ``to_json_text`` — numeric and nested values.
    Money is NEVER divided here: cents stay cents.
  * ``normalize_channel``             — the "how did they hear" dropdown into the
    nine channel buckets the attribution join uses.
  * contact/address derivation        — the identity bridge to clientco.

Convention shared by every object module: a field Close did not send is NULL.
Nothing here fabricates a value (no ``0`` for a missing number, no ``"other"``
for an unanswered dropdown, no midnight for a bare date).
"""
from __future__ import annotations

import datetime
import json
import os
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo(os.environ.get("REPORT_TIMEZONE", "America/Los_Angeles"))

# --------------------------------------------------------------------------- #
# Close.com custom fields used here. IDs are stable; names carry Close's own
# trailing "*" on the required ones, and the API exposes a value under BOTH
# `custom.<field_id>` (flattened, top-level) and `custom["<name>"]. We read
# either form — see custom_value().
# --------------------------------------------------------------------------- #
CF_LEAD_SOURCE = "lcf_A91Dx7I1c6xlvBXnBiwVmgeTidAUWeC6Dx2d94Fjjnr"
CF_LEAD_SOURCE_NAME = "How did they hear about us/contact us?*"
CF_TRIP_START = "lcf_gwsOiDBFLTGiYgKgrxov1gwKmaHPsjxnIvOIENt4XwK"
CF_TRIP_START_NAME = "Trip Start Date"
CF_TRIP_END = "lcf_b1DmrICXrnJnC8JLZ9ipp6pSSKqM6ej4NNIBuaE2EZt"
CF_TRIP_END_NAME = "Trip End Date"
CF_BUDGET = "lcf_H8848HOPgETw4xtkd3OjT0B8VyqMCw4R3e6rZkhxWog"
CF_BUDGET_NAME = "Budget"
CF_GROUP_SIZE = "lcf_shHgejpzRRoRoD5ZlN2dldFi604oZPVz9Eu561g0WRG"
CF_GROUP_SIZE_NAME = "Final Guest Count Given Prior to Trip"
CF_COUNTY = "cf_ed7XKypG7TFegNmsw75JKSWyObfcSZCYamIs4j81cz0"
CF_COUNTY_NAME = "County*"
CF_ACTIVITY_CATEGORY = "lcf_plV37dFO290A8rdniNmiMn9qHOnRw1xVKai32SGkxNW"
CF_ACTIVITY_CATEGORY_NAME = "Activity Category"

# "How did they hear about us/contact us?" choice -> normalized channel.
# Left side of the mapping is the dropdown choice, the right side the channel
# bucket the attribution join uses.
CHANNEL_BY_CHOICE: dict[str, str] = {
    "Google": "google",
    "Search Engine": "search",
    "Facebook, Insta, Twitter, other Social Media": "facebook-social",
    "Called clientco directly (phone)": "direct",
    "Emailed us directly": "direct",
    "Online Chat": "direct",
    "Friend": "referral",
    "Hotel Referral": "referral",
    "DMC Referral": "referral",
    "School/fellow teacher Referral": "referral",
    "Visit clientco Referral": "referral",
    "Outbound": "outbound",
    "Request for Proposal form - CTB website": "web-form",
    "Request for Proposal form - clientco website": "web-form",
}
# Prefix rules for choices whose exact wording drifts ("Repeat from inbound").
CHANNEL_BY_PREFIX: tuple[tuple[str, str], ...] = (
    ("Repeat", "repeat"),
    ('Previous "Did Not Book" lead', "repeat"),
    ("Request for Proposal form", "web-form"),
)
CHANNEL_OTHER = "other"


# --------------------------------------------------------------------------- #
# Scalars and custom fields
# --------------------------------------------------------------------------- #

def scalar(value) -> str | None:
    """Any Close value -> a single non-empty string (lists joined by '; ').

    Dicts (Close's richer custom-field and AI-annotation shapes) are NOT
    flattened into a string here — use ``json_text`` so nothing is lost.
    """
    if value is None:
        return None
    if isinstance(value, list):
        parts = [str(v).strip() for v in value if v is not None and str(v).strip()]
        return "; ".join(parts) or None
    if isinstance(value, dict):
        return None
    text = str(value).strip()
    return text or None


def custom_value(obj: dict, field_id: str, field_name: str | None = None) -> str | None:
    """Read a custom field off a lead/opportunity, whichever way Close exposes it.

    Close returns the value under the flattened top-level key `custom.<id>` AND
    inside `custom` keyed by the field's display name (which carries a trailing
    "*" on required fields). Both are checked, plus a bare-id and a
    star-stripped-name variant, so a rename or a shape change cannot silently
    produce NULLs.
    """
    value = scalar(obj.get(f"custom.{field_id}"))
    if value is not None:
        return value
    custom = obj.get("custom")
    if isinstance(custom, dict):
        candidates = [field_name, field_id]
        if field_name:
            candidates.append(field_name.rstrip("*"))
            candidates.append(field_name.rstrip("* ").strip())
        for key in candidates:
            if key and key in custom:
                value = scalar(custom[key])
                if value is not None:
                    return value
    return None


# --------------------------------------------------------------------------- #
# Dates, numbers, nested values
# --------------------------------------------------------------------------- #

def to_date(value, tz: ZoneInfo = BUSINESS_TZ) -> str | None:
    """Normalise Close's date ('2027-09-20') / timestamp ('…T19:25:13+00:00').

    Timestamps are shifted into the business timezone before the date is taken,
    so a deal lost at 18:00 Pacific (01:00 UTC next day) keeps its local day.
    """
    text = scalar(value)
    if text is None:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            return datetime.date.fromisoformat(text[:10]).isoformat()
        except ValueError:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(tz)
    return parsed.date().isoformat()


def to_timestamp(value) -> str | None:
    """Close ISO timestamp -> ISO string BigQuery's TIMESTAMP() accepts."""
    text = scalar(value)
    if text is None or "T" not in text:
        # Close always sends a full ISO timestamp for date_created/date_updated;
        # a bare date is not one, and silently promoting it to midnight would be
        # a lie.
        return None
    try:
        datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return text


def to_int(value) -> int | None:
    text = scalar(value)
    if text is None:
        return None
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return None


def to_float(value) -> float | None:
    text = scalar(value)
    if text is None:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def to_bool(value) -> bool | None:
    """Close booleans -> True/False; anything unrecognisable stays NULL."""
    if isinstance(value, bool):
        return value
    text = scalar(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in ("true", "t", "yes", "y", "1"):
        return True
    if lowered in ("false", "f", "no", "n", "0"):
        return False
    return None


def json_text(value) -> str | None:
    """A nested Close value (list/dict) -> a compact JSON string.

    Used for columns that must stay faithful but have no flat shape of their
    own: ``contact_ids``, ``attachments``, ``stall_status``, ``suggested_action``.
    Empty or missing -> NULL, matching the loader's "absent is NULL" rule.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return scalar(value)
    if isinstance(value, (list, tuple, dict)):
        if not value:
            return None
        try:
            return json.dumps(list(value) if isinstance(value, tuple) else value,
                              separators=(",", ":"), sort_keys=False)
        except (TypeError, ValueError):
            return None
    return scalar(value)


# --------------------------------------------------------------------------- #
# Channel normalisation
# --------------------------------------------------------------------------- #

def normalize_channel(lead_source: str | None) -> str | None:
    """Map the raw "how did they hear" choice to a channel bucket.

    An empty field is NULL — an unknown source must never be counted as
    'other' if we simply never asked.
    """
    if not lead_source:
        return None
    # Multi-select values arrive joined by "; " — the first choice decides.
    choice = lead_source.split(";")[0].strip()
    if not choice:
        return None
    if choice in CHANNEL_BY_CHOICE:
        return CHANNEL_BY_CHOICE[choice]
    for prefix, channel in CHANNEL_BY_PREFIX:
        if choice.startswith(prefix):
            return channel
    return CHANNEL_OTHER


def lead_source_of(obj: dict | None) -> str | None:
    """The lead's "how did they hear" answer, verbatim (never bucketed)."""
    if not obj:
        return None
    return custom_value(obj, CF_LEAD_SOURCE, CF_LEAD_SOURCE_NAME)


# --------------------------------------------------------------------------- #
# Address + contact derivation
# --------------------------------------------------------------------------- #

def format_address(lead: dict) -> str | None:
    """Lead address -> one readable line. Prefers addresses[0], falls back to
    the legacy `address` object."""
    addresses = lead.get("addresses") or []
    for candidate in list(addresses) + ([lead["address"]] if isinstance(lead.get("address"), dict) else []):
        if not isinstance(candidate, dict):
            continue
        parts = [candidate.get("address_1"), candidate.get("address_2"),
                 candidate.get("city"), candidate.get("state"), candidate.get("zipcode")]
        line = ", ".join(str(p).strip() for p in parts if p and str(p).strip())
        if line:
            return line
    return None


def contact_email(contact: dict | None) -> str | None:
    if not contact:
        return None
    for entry in contact.get("emails") or []:
        email = scalar((entry or {}).get("email"))
        if email:
            return email
    return None


def contact_phone(contact: dict | None) -> str | None:
    if not contact:
        return None
    for entry in contact.get("phones") or []:
        entry = entry or {}
        phone = scalar(entry.get("phone_formatted")) or scalar(entry.get("phone"))
        if phone:
            return phone
    return None


def resolve_contact(lead: dict | None, contact_id: str | None) -> dict | None:
    """The opportunity's contact when it is on the lead, else the lead's best one.

    Fallback order: the contact Close names on the deal (if it is one of the
    lead's contacts), then the first contact with an email, then the first with
    a phone, else None (email/phone land as NULL).
    """
    contacts = [c for c in ((lead or {}).get("contacts") or []) if isinstance(c, dict)]
    if contact_id:
        for contact in contacts:
            if contact.get("id") == contact_id:
                return contact
    for contact in contacts:
        if contact_email(contact):
            return contact
    for contact in contacts:
        if contact_phone(contact):
            return contact
    return contacts[0] if contacts else None


def primary_contact_of(lead: dict) -> dict | None:
    return resolve_contact(lead, None)

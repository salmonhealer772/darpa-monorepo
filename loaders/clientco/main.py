"""
darpa-clientco-loader — hourly clientco booking manifest -> BigQuery.

Flow:
  1. Read the clientco token from Secret Manager (cross-project: the token lives in
     `REDACTED`, this pipeline lives in `darpa-pipeline`).
     The value is never logged.
  2. For each day in the refresh window (default: today - 7 .. today in
     America/Los_Angeles), POST `clientcoGetManifestEntireDayByDate` (clientco v2.1,
     READ-ONLY) and parse the XML manifest into one row per booking.
  3. Resolve the REAL booking-creation timestamp for every distinct booking in
     the window via `clientcoSearchBookings` (searchType 103 = by booking ID) and
     carry it as `booking_created_at` with an explicit
     `booking_created_at_source` (`clientcoSearchBookings`). The manifest itself
     carries no creation date, and `ingested_at` is when *we* first saw the
     row — using it as the booking time silently breaks offline attribution
     because a booking made months before its trip date would only enter the
     warehouse on the trip date.
  4. Collapse rows in-process on the MERGE key (date, activity_id,
     booking_attribute_id); identical duplicates collapse, conflicting ones abort.
  5. MERGE into BigQuery `darpa.daily_clientco` keyed on
     (date, activity_id, booking_attribute_id) — idempotent, refreshes mutable
     booking state (balance, check-in, notes) in place. The booking timestamp is
     a column value, never part of the grain.
  6. Assert the merged window holds no duplicate key.

  `--backfill-timestamps` sweeps history instead of the manifest: it selects
  every booking_number that is not yet labelled `clientcoSearchBookings`, searches
  each one, and updates `booking_created_at` / `booking_created_at_source` in
  place (keyed on booking_number, so every passenger row of that booking is
  covered). It is resumable — re-running it only touches unresolved bookings.

What this loader deliberately does NOT do:
  The manifest carries passenger headcounts and balances only. It has **no
  price / revenue / margin** field. Revenue needs a different clientco method
  (Booking Details, Voucher/Invoice Transaction, or Price Code) and is a later
  phase — see README.md. Nothing here invents a revenue number.

Env:
  BQ_PROJECT            (required) e.g. darpa-pipeline
  BQ_DATASET            (required) e.g. darpa
  clientco_SECRET_PROJECT   (optional, default REDACTED)
  clientco_SECRET_NAME      (optional, default clientco-token)
  clientco_ACCOUNT_ID       (optional, default 1)
  clientco_USER_ID          (optional, default REDACTED)
  LOOKBACK_DAYS         (optional, default 7) days back from today
  FORWARD_DAYS          (optional, default 0) days ahead of today
  REPORT_TIMEZONE       (optional, default America/Los_Angeles) business day tz
  clientco_URL              (optional, default https://clientco.clientco.net/clientco/)
  clientco_RETRIES          (optional, default 4) attempts per manifest day
  clientco_RETRY_DELAY_SECONDS (optional, default 30) first backoff, doubles
  BOOKING_TIME_WORKERS  (optional, default 4) parallel booking-search calls
  BOOKING_TIME_MIN_INTERVAL_SECONDS (optional, default 0) client-side spacing
                        between booking-search calls; set ~1.0-2.5 for a
                        history sweep so clientco's throttle is never tripped
  BOOKING_TIME_RETRIES  (optional, default 3) attempts per booking search
  BOOKING_TIME_RETRY_DELAY_SECONDS (optional, default 5) first backoff, doubles
  MERGE_RETRIES         (optional, default 4) attempts when the streaming buffer blocks us
  MERGE_RETRY_DELAY_SECONDS (optional, default 60) first backoff, doubles

CLI:
  --lookback-days N     overrides LOOKBACK_DAYS
  --forward-days N      overrides FORWARD_DAYS
  --date YYYY-MM-DD     pull exactly one day (ignores the window)
  --dry-run             fetch + parse + log, write nothing to BigQuery
  --assert-only         skip the pull and only run the uniqueness assertion
  --no-booking-times    do not call clientcoSearchBookings (leaves the timestamp untouched)
  --backfill-timestamps sweep history for real booking times instead of the manifest
  --since / --until     (backfill only) bound the sweep by trip date
  --limit N             (backfill only) stop after N bookings, for a small trial
"""
import argparse
import concurrent.futures
import datetime
import json
import logging
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from google.api_core.exceptions import BadRequest, NotFound
from google.cloud import bigquery, secretmanager

TABLE = "daily_clientco"
METHOD = "clientcoGetManifestEntireDayByDate"
SEARCH_METHOD = "clientcoSearchBookings"
# searchType 103 = "Booking ID". Verified against the live API 2026-11-28: the
# numeric <bookingNumber> (e.g. 120695) is what clientco accepts as searchText.
# The clientco docs say "confirmation number" — that wording is wrong; the alnum
# <bookingReference> (e.g. 2AFB9PR) returns zero results. See DECISIONS.md.
BOOKING_SEARCH_TYPE = "103"
DEFAULT_URL = "https://clientco.clientco.net/clientco/"
DEFAULT_TZ = "America/Los_Angeles"
STREAMING_BUFFER_MSG = "streaming buffer"

# Provenance labels for `booking_created_at`. Never mix them in one time series.
SOURCE_clientco = "clientcoSearchBookings"
SOURCE_DERIVED = "derived_min_ingested_at"

# clientco reports rate limiting as a normal 200 with <error>2</error> and this
# message, so the status code alone cannot detect it.
THROTTLE_MARKERS = ("throttle", "rate limit", "too many requests")

# Columns whose existing value must survive a refresh that could not resolve
# them (a lookup failure must never blank a timestamp we already have).
PRESERVE_IF_NULL = ("booking_created_at", "booking_created_at_source")

# (name, type) in the order they are written. The first three are the MERGE key
# and must stay first; everything else is booking/activity context.
SCHEMA: tuple[tuple[str, str], ...] = (
    ("date", "DATE"),
    ("activity_id", "STRING"),
    ("booking_number", "STRING"),
    ("activity_name", "STRING"),
    ("availability", "INT64"),
    ("capacity", "INT64"),
    ("guide_count", "INT64"),
    ("guides_json", "STRING"),
    ("booking_attribute_id", "STRING"),
    ("group_name", "STRING"),
    ("supplier_confirmation_number", "STRING"),
    ("voucher_id", "STRING"),
    ("has_signed_waiver", "BOOL"),
    ("activity_time", "STRING"),
    ("activity_type_id", "STRING"),
    ("notes", "STRING"),
    ("client_id", "STRING"),
    ("guest_first_name", "STRING"),
    ("guest_last_name", "STRING"),
    ("mobile", "STRING"),
    ("email", "STRING"),
    ("outstanding_balance", "FLOAT64"),
    ("has_outstanding_balance", "BOOL"),
    ("balance", "FLOAT64"),
    ("balance_formatted", "STRING"),
    ("seniors", "INT64"),
    ("adults", "INT64"),
    ("students", "INT64"),
    ("children", "INT64"),
    ("infants", "INT64"),
    ("passenger_count", "INT64"),
    ("passengers_as_string", "STRING"),
    ("checked_in_status", "STRING"),
    ("pickup_location", "STRING"),
    ("pickup_time", "STRING"),
    ("pickup_location_time", "STRING"),
    ("dropoff_location", "STRING"),
    ("dropoff_time", "STRING"),
    ("dropoff_location_time", "STRING"),
    ("airlines", "STRING"),
    ("booking_created_at", "TIMESTAMP"),
    ("booking_created_at_source", "STRING"),
    ("ingested_at", "TIMESTAMP"),
)
COLUMNS = tuple(name for name, _ in SCHEMA)
# A clientco "booking" (bookingNumber) is a GROUP reservation; the manifest emits one
# <booking> element per passenger, each with its own bookingAttributeId. The unique
# row identity is therefore (date, activity_id, booking_attribute_id) — NOT
# booking_number, which repeats once per passenger and caused ConflictingDuplicateError
# on any multi-passenger group booking (e.g. the W239188 ferry-ticket group).
KEY_COLUMNS = ("date", "activity_id", "booking_attribute_id")
# Columns that make up "the booking's state" for duplicate-conflict detection.
# ingested_at is per-run noise; the booking timestamp is not, so it is included.
PAYLOAD_COLUMNS = tuple(c for c in COLUMNS if c not in ("ingested_at",))

# Passenger buckets as clientco reports them, plus the derived total.
PASSENGER_FIELDS = ("seniors", "adults", "students", "children", "infants")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)

# --------------------------------------------------------------------------- #
# PII redaction for every log line this process emits
# --------------------------------------------------------------------------- #
# The booking-search response carries guest email + mobile (it is the same guest
# record the manifest exposes), so any exception text or diagnostic that echoes
# it would put PII in Cloud Logging. Every handler therefore formats through
# `_redact`.
PII_PATTERNS = (
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]{2,}"), "<email>"),
    (re.compile(r"(?<!\d)(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]?\d{3}[-. ]?\d{4}(?!\d)"), "<phone>"),
)


def redact(text: str) -> str:
    """Mask email addresses and phone numbers in anything we log."""
    for pattern, replacement in PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class _RedactFilter(logging.Filter):
    """Scrub PII out of the LogRecord itself, before any handler formats it.

    A formatter-only scrub would leak through any handler that does not use our
    formatter (pytest's caplog, a future JSON handler, ...), so the record is
    rewritten at the source and every handler inherits the clean text.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = redact(record.msg)
            if record.args:
                if isinstance(record.args, tuple):
                    record.args = tuple(
                        redact(a) if isinstance(a, str) else a for a in record.args)
                elif isinstance(record.args, dict):
                    record.args = {
                        key: (redact(value) if isinstance(value, str) else value)
                        for key, value in record.args.items()}
        except Exception as exc:  # noqa: BLE001 — logging must never raise
            record.msg = f"<log redaction failed: {type(exc).__name__}>"
            record.args = ()
        return True


class _RedactingFormatter(logging.Formatter):
    """Second line of defence for anything that bypasses the record filter."""

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003 — stdlib name
        return redact(super().format(record))


_root = logging.getLogger()
for _handler in _root.handlers:
    _handler.setFormatter(_RedactingFormatter("%(asctime)s %(levelname)s %(message)s"))
    _handler.addFilter(_RedactFilter())

log = logging.getLogger("darpa-clientco-loader")
log.addFilter(_RedactFilter())


class ManifestError(RuntimeError):
    """clientco answered, but not with a usable manifest."""


class BookingSearchError(RuntimeError):
    """clientco answered, but not with a usable booking-search result."""


class BookingThrottledError(BookingSearchError):
    """clientco answered with its request-throttle error (HTTP 200, error 2).

    Transient: the caller backs off and retries. Verified live 2026-11-28 —
    sustained ~19 searches/s trips it; ~6/s does not.
    """


class ConflictingDuplicateError(RuntimeError):
    """Same MERGE key twice with different values — never auto-collapse."""


class DuplicateKeyError(RuntimeError):
    """Post-merge uniqueness assertion failed."""


class CallPacer:
    """Space clientco calls at least `interval` seconds apart, across threads.

    clientco answers a burst with HTTP 200 and `<error>2</error>` ("request throttle
    limit reached"), so a sweep that fires as fast as the network allows spends
    most of its wall clock in exponential backoff — and keeps hammering a vendor
    API we do not own. Measured live 2026-11-28: unpaced concurrency trips the
    limit within seconds of a sustained run. A tiny client-side spacer keeps the
    sweep under the limit instead of re-discovering it with retries. interval<=0
    disables pacing (the hourly refresh only looks up a handful of new bookings).
    """

    def __init__(self, interval: float):
        self.interval = max(0.0, float(interval))
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        if self.interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            delay = max(0.0, self._next - now)
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            time.sleep(delay)


# --------------------------------------------------------------------------- #
# Credentials
# --------------------------------------------------------------------------- #

def get_secret(project_id: str, name: str, version: str = "latest") -> str:
    """Fetch a secret value from Secret Manager. The value is never logged."""
    client = secretmanager.SecretManagerServiceClient()
    resource = f"projects/{project_id}/secrets/{name}/versions/{version}"
    response = client.access_secret_version(request={"name": resource})
    value = response.payload.data.decode("utf-8").strip()
    if not value:
        raise RuntimeError(f"secret {resource} is empty")
    log.info("read secret %s/%s (version %s, %d chars)", project_id, name, version, len(value))
    return value


# --------------------------------------------------------------------------- #
# clientco request + XML parsing
# --------------------------------------------------------------------------- #

def build_request_body(token: str, account_id: str, user_id: str, day: str) -> bytes:
    """Verbatim clientco v2.1 envelope for clientcoGetManifestEntireDayByDate."""
    return (
        "<request>"
        f"<clientcoToken>{token}</clientcoToken>"
        f"<clientcoAccountId>{account_id}</clientcoAccountId>"
        f"<clientcoUserId>{user_id}</clientcoUserId>"
        "<clientcoMethod>"
        f"<methodName>{METHOD}</methodName>"
        f"<date>{day}</date>"
        "</clientcoMethod>"
        "</request>"
    ).encode("utf-8")


def build_booking_search_body(token: str, account_id: str, user_id: str,
                              booking_number: str) -> bytes:
    """Verbatim clientco v2.1 envelope for clientcoSearchBookings (searchType 103).

    verboseMode=True is what makes clientco include the <transactions> block — the
    only place a booking's creation time is exposed.
    """
    return (
        "<request>"
        f"<clientcoToken>{token}</clientcoToken>"
        f"<clientcoAccountId>{account_id}</clientcoAccountId>"
        f"<clientcoUserId>{user_id}</clientcoUserId>"
        "<clientcoMethod>"
        f"<methodName>{SEARCH_METHOD}</methodName>"
        "<bookedByUserId></bookedByUserId>"
        "<verboseMode>True</verboseMode>"
        "<includeCancelled>True</includeCancelled>"
        f"<searchType>{BOOKING_SEARCH_TYPE}</searchType>"
        f"<searchText>{booking_number}</searchText>"
        "</clientcoMethod>"
        "</request>"
    ).encode("utf-8")


def _post_clientco(body: bytes, label: str, url: str | None = None, timeout: int = 90,
               retries: int = 4, delay: int = 30) -> bytes:
    """POST a clientco envelope and return the raw XML bytes.

    Retries transport errors and 5xx/429 responses. A clientco-level error is not
    retried — it is a credential/request defect, and the parser raises on it.
    The request body (which holds the token) is never logged.
    """
    endpoint = url or os.environ.get("clientco_URL", DEFAULT_URL)

    last: Exception | None = None
    for attempt in range(1, max(1, retries) + 1):
        request = urllib.request.Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/xml", "Accept": "application/xml"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = response.read()
                status = getattr(response, "status", "?")
            log.info("clientco for %s: HTTP %s, %d bytes", label, status, len(payload))
            return payload
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            last = RuntimeError(f"clientco HTTP {exc.code} for {label}: {detail}")
            if exc.code < 500 and exc.code != 429:
                raise last from exc
        except urllib.error.URLError as exc:
            last = RuntimeError(f"clientco unreachable for {label}: {exc.reason}")
        except Exception as exc:  # noqa: BLE001 — never let a transport quirk vanish
            last = RuntimeError(f"clientco call failed for {label}: {type(exc).__name__}: {exc}")
            log.error("clientco %s for %s raised %s: %s",
                      SEARCH_METHOD, label, type(exc).__name__, exc)
        if attempt < retries:
            log.warning("%s (attempt %d/%d) — retrying in %ds", last, attempt, retries, delay)
            time.sleep(delay)
            delay = min(delay * 2, 300)

    raise RuntimeError(f"clientco failed for {label} after {retries} attempt(s): {last}")


def fetch_manifest(token: str, account_id: str, user_id: str, day: str,
                   url: str | None = None, timeout: int = 90,
                   retries: int = 4, delay: int = 30) -> bytes:
    """POST one manifest day and return the raw XML bytes."""
    return _post_clientco(build_request_body(token, account_id, user_id, day),
                      label=day, url=url, timeout=timeout,
                      retries=retries, delay=delay)


def fetch_booking_search(token: str, account_id: str, user_id: str,
                         booking_number: str, url: str | None = None,
                         timeout: int = 90, retries: int = 3,
                         delay: int = 5) -> bytes:
    """POST one clientcoSearchBookings lookup and return the raw XML bytes."""
    return _post_clientco(build_booking_search_body(token, account_id, user_id, booking_number),
                      label=f"booking {booking_number}", url=url, timeout=timeout,
                      retries=retries, delay=delay)


def _text(node, tag: str) -> str | None:
    """Child element text, stripped; empty / whitespace-only -> None."""
    if node is None:
        return None
    value = node.findtext(tag)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _as_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_bool(value: str | None) -> bool | None:
    """clientco sends booleans as 0/1 or true/false depending on the field."""
    if value is None or value == "":
        return None
    return value.strip().lower() in ("1", "true", "yes", "y")


def parse_manifest(payload: bytes, day: str) -> tuple[list[dict], dict]:
    """Parse one day of the clientco manifest into booking rows + header totals.

    Returns (rows, header). Every row carries `date` = the requested manifest
    day. Raises ManifestError when clientco reports an error or the manifest date
    does not match the requested day (a silent date shift would corrupt keys).
    """
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise ManifestError(f"unparseable XML for {day}: {exc}") from exc

    error = (root.findtext("error") or "").strip()
    message = (root.findtext("message") or "").strip()
    if error != "0":
        raise ManifestError(
            f"clientco error {error or '<missing>'} for {day}: {message or 'no message'}"
        )

    method_response = root.find("methodResponse")
    if method_response is None:
        raise ManifestError(f"clientco response for {day} has no <methodResponse>")

    header = {
        "date": day,
        "method": (method_response.findtext("methodName") or "").strip() or None,
        "manifest_date": (method_response.findtext("manifestDate") or "").strip() or None,
        "total_guests": _as_int(_text(method_response, "totalGuests")),
        "total_guests_checked_in": _as_int(_text(method_response, "totalGuestsCheckedIn")),
        "method_error_code": (method_response.findtext("methodErrorCode") or "").strip() or None,
        "method_error_message": (method_response.findtext("methodErrorMessage") or "").strip() or None,
    }
    if header["manifest_date"] and header["manifest_date"] != day:
        raise ManifestError(
            f"manifest date mismatch: asked for {day}, clientco returned "
            f"{header['manifest_date']}"
        )
    if header["method"] and header["method"] != METHOD:
        raise ManifestError(
            f"unexpected methodName in response: {header['method']!r} != {METHOD!r}"
        )

    activities = method_response.findall("activities/activity")
    rows: list[dict] = []
    for activity in activities:
        activity_id = _text(activity, "activityId")
        activity_name = _text(activity, "activityName")
        availability = _as_int(_text(activity, "availability"))
        capacity = _as_int(_text(activity, "capacity"))

        guides = [
            {
                "user_id": _text(guide, "userId"),
                "first_name": _text(guide, "firstName"),
                "last_name": _text(guide, "lastName"),
            }
            for guide in activity.findall("guides/guide")
        ]
        guides_json = json.dumps(guides, separators=(",", ":")) if guides else None

        bookings = activity.findall("allBookings/booking")
        if not bookings:
            log.info("activity %s (%s): no bookings for %s", activity_id, activity_name, day)
            continue

        for booking in bookings:
            booking_number = _text(booking, "bookingNumber")
            if booking_number is None:
                # A row we cannot key is unusable; never write a NULL key.
                log.warning("activity %s on %s: booking with no bookingNumber — skipped",
                            activity_id, day)
                continue

            booking_attribute_id = _text(booking, "bookingAttributeId")
            if booking_attribute_id is None:
                # Same reason: a row we cannot key is unusable; never write a NULL key.
                log.warning(
                    "activity %s on %s: booking %s has no bookingAttributeId — skipped",
                    activity_id, day, booking_number)
                continue

            passengers = booking.find("passengers")
            counts = {field: _as_int(_text(passengers, field)) for field in PASSENGER_FIELDS}
            passenger_count = sum(v or 0 for v in counts.values())

            balance_node = booking.find("bookingBalance")
            rows.append({
                "date": day,
                "activity_id": activity_id,
                "booking_number": booking_number,
                "activity_name": activity_name,
                "availability": availability,
                "capacity": capacity,
                "guide_count": len(guides),
                "guides_json": guides_json,
                "booking_attribute_id": booking_attribute_id,
                "group_name": _text(booking, "groupName"),
                "supplier_confirmation_number": _text(booking, "supplierConfirmationNumber"),
                "voucher_id": _text(booking, "voucherId"),
                "has_signed_waiver": _as_bool(_text(booking, "hasSignedWaiver")),
                "activity_time": _text(booking, "activityTime"),
                "activity_type_id": _text(booking, "activityTypeId"),
                "notes": _text(booking, "notes"),
                "client_id": _text(booking, "clientId"),
                "guest_first_name": _text(booking, "guestFirstName"),
                "guest_last_name": _text(booking, "guestLastName"),
                "mobile": _text(booking, "mobile"),
                "email": _text(booking, "email"),
                "outstanding_balance": _as_float(_text(booking, "outstandingBalance")),
                "has_outstanding_balance": _as_bool(_text(balance_node, "hasOutstandingBalance")),
                "balance": _as_float(_text(balance_node, "balance")),
                "balance_formatted": _text(balance_node, "balanceFormated"),
                "seniors": counts["seniors"],
                "adults": counts["adults"],
                "students": counts["students"],
                "children": counts["children"],
                "infants": counts["infants"],
                "passenger_count": passenger_count,
                "passengers_as_string": _text(passengers, "passengersAsString"),
                "checked_in_status": _text(booking, "checkedInStatus"),
                "pickup_location": _text(booking, "pickupLocation"),
                "pickup_time": _text(booking, "pickupTime"),
                "pickup_location_time": _text(booking, "pickupLocationTime"),
                "dropoff_location": _text(booking, "dropoffLocation"),
                "dropoff_time": _text(booking, "dropoffTime"),
                "dropoff_location_time": _text(booking, "dropoffLocationTime"),
                "airlines": _text(booking, "Airlines"),
                # Filled in by the clientcoSearchBookings pass (see resolve_booking_times);
                # the manifest itself carries no creation date. Declared here so the
                # row shape always matches SCHEMA.
                "booking_created_at": None,
                "booking_created_at_source": None,
            })

    guests_parsed = sum(r["passenger_count"] or 0 for r in rows)
    expected_guests = header["total_guests"]
    if expected_guests is not None and expected_guests != guests_parsed:
        # A booking that spans two activities is counted once per activity here,
        # so a mismatch is informative, not fatal.
        log.warning(
            "%s: passenger_count sum %d != clientco totalGuests %d (booking counted "
            "per activity; investigate if the spread is large)",
            day, guests_parsed, expected_guests,
        )

    log.info("%s: %d activity(ies), %d booking row(s), %d passenger(s) (clientco totalGuests=%s)",
             day, len(activities), len(rows), guests_parsed, expected_guests)
    return rows, header


# --------------------------------------------------------------------------- #
# Booking creation timestamp (clientcoSearchBookings)
# --------------------------------------------------------------------------- #

def _parse_clientco_local(value: str, tz_name: str) -> str | None:
    """clientco local wall-clock ('2026-11-03 10:04:18', in the booking's <timeZone>)
    -> UTC ISO-8601 timestamp string. Returns None if unparseable."""
    cleaned = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            naive = datetime.datetime.strptime(cleaned, fmt)
            break
        except ValueError:
            continue
    else:
        log.warning("unparseable clientco timestamp %r (tz %s) — ignored", cleaned, tz_name)
        return None
    try:
        tzinfo = ZoneInfo(tz_name)
    except Exception as exc:  # noqa: BLE001 — unknown tz must not kill the run
        log.warning("unknown timezone %r (%s) — falling back to %s",
                    tz_name, exc, DEFAULT_TZ)
        tzinfo = ZoneInfo(DEFAULT_TZ)
    # fold=0: the earlier of the two instants at a DST fall-back edge. Bookings
    # created in that one ambiguous hour can be off by an hour, never by a day.
    localised = naive.replace(tzinfo=tzinfo, fold=0)
    return localised.astimezone(datetime.timezone.utc).isoformat()


def parse_booking_created_at(payload: bytes, booking_number: str,
                             fallback_tz: str = DEFAULT_TZ) -> tuple[str | None, str]:
    """Extract a booking's creation timestamp from a clientcoSearchBookings response.

    clientco exposes no dedicated created-date field on any documented booking call
    (verified against docs.clientco.com/clientco and the live API on 2026-11-28). The
    only creation signal it returns is the transaction ledger: clientco confirms a
    booking by writing its first payment/voucher transaction, so the EARLIEST
    <transactionDate> is when the customer booked. Refunds and later payments
    carry later dates and are ignored by the MIN.

    Returns (utc_iso_or_None, reason). `reason` is a short diagnostic and is
    never PII. A booking with no transactions at all (a fully comped booking, or
    one voided before payment) returns (None, 'no transactions') — we do NOT
    invent a timestamp for it.
    """
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise BookingSearchError(
            f"unparseable XML for booking {booking_number}: {exc}") from exc

    error = (root.findtext("error") or "").strip()
    message = (root.findtext("message") or "").strip()
    if error != "0":
        lowered = message.lower()
        if any(marker in lowered for marker in THROTTLE_MARKERS):
            raise BookingThrottledError(
                f"clientco throttled the search for booking {booking_number}: "
                f"{message or 'no message'}")
        raise BookingSearchError(
            f"clientco error {error or '<missing>'} searching booking {booking_number}: "
            f"{message or 'no message'}")

    method_response = root.find("methodResponse")
    if method_response is None:
        raise BookingSearchError(
            f"booking search response for {booking_number} has no <methodResponse>")

    method_name = (method_response.findtext("methodName") or "").strip()
    if method_name and method_name != SEARCH_METHOD:
        raise BookingSearchError(
            f"unexpected methodName {method_name!r} != {SEARCH_METHOD!r} "
            f"(booking {booking_number})")

    bookings = method_response.findall("allBookings/booking")
    match = None
    for booking in bookings:
        if (_text(booking, "bookingNumber") or "") == str(booking_number):
            match = booking
            break
    if match is None:
        if bookings:
            raise BookingSearchError(
                f"search for {booking_number} returned {len(bookings)} unrelated "
                f"booking(s) and none matched")
        return None, "no search result"

    tz_name = _text(match, "timeZone") or fallback_tz or DEFAULT_TZ
    dates: list[datetime.datetime] = []
    for transaction in match.findall("transactions/transaction"):
        raw = _text(transaction, "transactionDate")
        if not raw:
            continue
        iso = _parse_clientco_local(raw, tz_name)
        if iso is not None:
            dates.append(datetime.datetime.fromisoformat(iso))
    if not dates:
        return None, "no transactions"

    earliest = min(dates)
    return earliest.isoformat(), f"earliest transactionDate ({tz_name})"


def resolve_booking_times(booking_numbers, token: str, account_id: str, user_id: str,
                          workers: int = 4, retries: int = 3, delay: int = 5,
                          fetcher=None, min_interval: float | None = None,
                          ) -> tuple[dict[str, str], dict[str, str]]:
    """Search every distinct booking number for its creation timestamp.

    Returns (resolved, unresolved): resolved maps booking_number -> UTC ISO
    timestamp (provenance is always SOURCE_clientco); unresolved maps
    booking_number -> reason it could not be resolved. Every failure is logged
    — nothing is swallowed, and a failed lookup never aborts the run.
    """
    numbers = sorted({str(b) for b in booking_numbers if b not in (None, "")})
    resolved: dict[str, str] = {}
    unresolved: dict[str, str] = {}
    if not numbers:
        log.info("booking times: no bookings in this window")
        return resolved, unresolved

    call = fetcher or fetch_booking_search
    if min_interval is None:
        min_interval = float(os.environ.get("BOOKING_TIME_MIN_INTERVAL_SECONDS", "0"))
    pacer = CallPacer(min_interval)
    log.info("booking times: resolving %d booking(s) via %s (searchType %s, %d worker(s), "
             "min interval %.2fs)", len(numbers), SEARCH_METHOD, BOOKING_SEARCH_TYPE,
             max(1, workers), pacer.interval)
    done = 0
    started = time.time()

    def one(number: str):
        """One booking, retrying clientco's transient throttle with jittered backoff."""
        attempt = 0
        while True:
            attempt += 1
            pacer.wait()
            try:
                payload = call(token, account_id, user_id, number,
                               retries=retries, delay=delay)
                return number, parse_booking_created_at(payload, number)
            except BookingThrottledError as exc:
                if attempt >= max(1, retries):
                    raise
                backoff = delay * (2 ** (attempt - 1)) * (1.0 + random.random() * 0.5)
                log.warning("booking %s: %s — retrying in %.1fs (attempt %d/%d)",
                            number, exc, backoff, attempt, retries)
                time.sleep(backoff)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(one, number): number for number in numbers}
        for future in concurrent.futures.as_completed(futures):
            number = futures[future]
            done += 1
            try:
                _, (timestamp, reason) = future.result()
            except Exception as exc:  # noqa: BLE001 — one booking must not kill the run
                unresolved[number] = f"{type(exc).__name__}: {exc}"
                log.error("booking %s: timestamp lookup FAILED: %s: %s",
                          number, type(exc).__name__, exc)
            else:
                if timestamp:
                    resolved[number] = timestamp
                else:
                    unresolved[number] = reason
                    log.warning("booking %s: no real creation time (%s) — left unset",
                                number, reason)
            if done % 250 == 0 or done == len(numbers):
                elapsed = time.time() - started
                rate = done / elapsed if elapsed else 0.0
                log.info("booking times: %d/%d looked up (%d resolved, %d unresolved, "
                         "%.1f/s)", done, len(numbers), len(resolved), len(unresolved), rate)

    log.info("booking times: %d resolved, %d unresolved of %d booking(s) in %.1fs",
             len(resolved), len(unresolved), len(numbers), time.time() - started)
    return resolved, unresolved


def apply_booking_times(rows: list[dict], resolved: dict[str, str]) -> int:
    """Stamp booking_created_at / source onto rows in place. Returns rows stamped."""
    stamped = 0
    for row in rows:
        timestamp = resolved.get(str(row["booking_number"]))
        if timestamp:
            row["booking_created_at"] = timestamp
            row["booking_created_at_source"] = SOURCE_clientco
            stamped += 1
        else:
            # Unknown: leave NULL so the MERGE keeps whatever history already holds.
            row["booking_created_at"] = None
            row["booking_created_at_source"] = None
    return stamped


def fetch_known_booking_times(client: bigquery.Client, table_id: str,
                              booking_numbers, chunk_size: int = 500) -> dict[str, str]:
    """Booking numbers already carrying a real clientco timestamp.

    A booking's creation time is immutable once written (transactions are only
    ever appended later), so re-asking clientco every hour for bookings we already
    resolved is pure load. Returns {} on any failure — failing open means we do
    the lookups, never that we skip them.
    """
    numbers = sorted({str(b) for b in booking_numbers if b not in (None, "")})
    known: dict[str, str] = {}
    if not numbers:
        return known
    try:
        for start in range(0, len(numbers), chunk_size):
            chunk = numbers[start:start + chunk_size]
            sql = f"""
            SELECT booking_number, MAX(booking_created_at) AS booking_created_at
            FROM `{table_id}`
            WHERE booking_created_at_source = @source
              AND booking_number IN UNNEST(@numbers)
            GROUP BY booking_number
            """
            config = bigquery.QueryJobConfig(query_parameters=[
                bigquery.ScalarQueryParameter("source", "STRING", SOURCE_clientco),
                bigquery.ArrayQueryParameter("numbers", "STRING", chunk),
            ])
            for row in client.query(sql, job_config=config).result():
                known[str(row["booking_number"])] = (
                    row["booking_created_at"].isoformat()
                    if row["booking_created_at"] is not None else None)
        log.info("booking times: %d/%d booking(s) already carry a %s timestamp",
                 sum(1 for v in known.values() if v), len(numbers), SOURCE_clientco)
        return {k: v for k, v in known.items() if v}
    except Exception as exc:  # noqa: BLE001 — an optimisation must never break a run
        log.warning("booking times: could not read already-resolved bookings (%s: %s) — "
                    "re-resolving all of them", type(exc).__name__, exc)
        return {}


# --------------------------------------------------------------------------- #
# Dedupe + BigQuery
# --------------------------------------------------------------------------- #

def dedupe_rows(rows: list[dict]) -> list[dict]:
    """Collapse rows on the MERGE key.

    Identical duplicates (same key, same payload) collapse silently. A key that
    appears twice with DIFFERENT numbers means the manifest contradicts itself —
    raise rather than pick one.
    """
    keyed: dict[tuple, dict] = {}
    conflicts: list[str] = []
    for row in rows:
        key = tuple(row[c] for c in KEY_COLUMNS)
        payload = tuple(row[c] for c in PAYLOAD_COLUMNS)
        prior = keyed.get(key)
        if prior is None:
            keyed[key] = row
            continue
        if tuple(prior[c] for c in PAYLOAD_COLUMNS) != payload:
            conflicts.append(f"{key}: differs from an earlier occurrence")
    if conflicts:
        raise ConflictingDuplicateError(
            f"{len(conflicts)} conflicting duplicate {KEY_COLUMNS} key(s): "
            + "; ".join(conflicts[:5])
        )
    deduped = [keyed[k] for k in sorted(keyed, key=lambda k: tuple(str(p) for p in k))]
    if len(deduped) != len(rows):
        log.info("dedupe: collapsed %d identical duplicate row(s) (%d -> %d)",
                 len(rows) - len(deduped), len(rows), len(deduped))
    else:
        log.info("dedupe: %d row(s), no duplicate keys in the fetched window", len(deduped))
    return deduped


def _schema_fields() -> list[bigquery.SchemaField]:
    return [bigquery.SchemaField(name, typ) for name, typ in SCHEMA]


def _select_expression(name: str, typ: str) -> str:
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


def build_merge_sql(table: str) -> str:
    select = ",\n    ".join(
        f"{_select_expression(name, typ)} AS {name}" for name, typ in SCHEMA
    )
    on = " AND ".join(f"T.{c} = S.{c}" for c in KEY_COLUMNS)
    updates = ", ".join(
        # A lookup that failed this hour must not erase a timestamp we already
        # have: COALESCE keeps the target value whenever the source is NULL.
        (f"{c} = COALESCE(S.{c}, T.{c})" if c in PRESERVE_IF_NULL else f"{c} = S.{c}")
        for c in COLUMNS if c not in KEY_COLUMNS
    )
    insert_columns = ", ".join(COLUMNS)
    insert_values = ", ".join(f"S.{c}" for c in COLUMNS)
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


def ensure_table(client: bigquery.Client, table_id: str) -> None:
    """Create `daily_clientco` with the declared schema if it is not there yet."""
    try:
        client.get_table(table_id)
        return
    except NotFound:
        table = bigquery.Table(table_id, schema=_schema_fields())
        client.create_table(table)
        log.info("created table %s (%d columns)", table_id, len(SCHEMA))


def upsert_bq(rows: list[dict], project: str, dataset: str) -> int:
    """MERGE rows into `<project>.<dataset>.daily_clientco`. Idempotent.

    Chunked: the BigQuery jobs.insert request body is capped (~10 MB), so a
    3-year backfill's worth of rows packed into a single @rows_json STRING
    parameter returns HTTP 413 "Request Entity Too Large". We MERGE in bounded
    chunks instead of one giant query.
    """
    if not rows:
        log.info("no rows to upsert — nothing to do")
        return 0

    client = bigquery.Client(project=project)
    table_id = f"{project}.{dataset}.{TABLE}"
    ensure_table(client, table_id)
    sql = build_merge_sql(table_id)

    # ~4000 rows/JSON-string keeps each request comfortably under the limit
    # (~1 KB/row worst case). Overridable for tuning.
    chunk_size = int(os.environ.get("MERGE_CHUNK_SIZE", "4000"))
    chunks = [rows[i:i + chunk_size] for i in range(0, len(rows), chunk_size)]
    log.info("MERGE %d row(s) into %s keyed on %s in %d chunk(s) of ~%d",
             len(rows), table_id, KEY_COLUMNS, len(chunks), chunk_size)

    attempts = max(1, int(os.environ.get("MERGE_RETRIES", "4")))
    delay = max(1, int(os.environ.get("MERGE_RETRY_DELAY_SECONDS", "60")))
    total_affected = 0
    for ci, chunk in enumerate(chunks, start=1):
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                # STRING + PARSE_JSON: a JSON-typed parameter is not reliably parsed
                # into an array by UNNEST(JSON_QUERY_ARRAY(...)) — it yields 0 rows.
                bigquery.ScalarQueryParameter("rows_json", "STRING", json.dumps(chunk)),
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
                    log.warning("MERGE chunk %d/%d blocked by the BigQuery streaming "
                                "buffer (attempt %d/%d) — retrying in %ds",
                                ci, len(chunks), attempt, attempts, delay)
                    time.sleep(delay)
                    continue
                raise
        if job is None:
            raise RuntimeError(f"MERGE chunk {ci}/{len(chunks)} was never submitted")
        affected = int(getattr(job, "num_dml_affected_rows", 0) or 0)
        total_affected += affected
        log.info("MERGE chunk %d/%d complete: %d row(s) affected (job %s)",
                 ci, len(chunks), affected, job.job_id)

    log.info("MERGE complete: %d total row(s) affected across %d chunk(s)",
             total_affected, len(chunks))
    return total_affected


# --------------------------------------------------------------------------- #
# Booking-timestamp backfill
# --------------------------------------------------------------------------- #

def select_unresolved_bookings(client: bigquery.Client, table_id: str,
                               since: str | None = None,
                               until: str | None = None,
                               limit: int | None = None,
                               chunk_size: int = 20000) -> list[str]:
    """Booking numbers whose timestamp is not yet labelled SOURCE_clientco.

    Newest trips first: the rows the send jobs actually use are the recent ones,
    so a partial sweep still fixes what matters.
    """
    conditions = ["(booking_created_at_source IS NULL OR booking_created_at_source != @source)"]
    parameters = [bigquery.ScalarQueryParameter("source", "STRING", SOURCE_clientco)]
    if since:
        conditions.append("date >= DATE(@since)")
        parameters.append(bigquery.ScalarQueryParameter("since", "STRING", since))
    if until:
        conditions.append("date <= DATE(@until)")
        parameters.append(bigquery.ScalarQueryParameter("until", "STRING", until))
    limit_sql = f"LIMIT {int(limit)}" if limit else ""
    sql = f"""
    SELECT booking_number, MAX(date) AS last_trip
    FROM `{table_id}`
    WHERE {' AND '.join(conditions)}
    GROUP BY booking_number
    ORDER BY last_trip DESC
    {limit_sql}
    """
    rows = list(client.query(sql, job_config=bigquery.QueryJobConfig(
        query_parameters=parameters)).result())
    numbers = [str(row["booking_number"]) for row in rows]
    log.info("backfill: %d unresolved booking(s)%s%s",
             len(numbers),
             f" since {since}" if since else "",
             f" until {until}" if until else "")
    return numbers


def build_timestamp_merge_sql(table: str) -> str:
    """MERGE that touches ONLY the two timestamp columns, keyed on booking_number.

    booking_created_at is a property of the booking, not of the passenger row, so
    the key here is booking_number (every attribute row of that booking gets the
    same value). The grain of the table itself is untouched.
    """
    return f"""
MERGE `{table}` AS T
USING (
  SELECT
    JSON_VALUE(r, '$.booking_number') AS booking_number,
    TIMESTAMP(JSON_VALUE(r, '$.booking_created_at')) AS booking_created_at,
    JSON_VALUE(r, '$.booking_created_at_source') AS booking_created_at_source
  FROM UNNEST(JSON_QUERY_ARRAY(PARSE_JSON(@rows_json))) AS r
) AS S
ON T.booking_number = S.booking_number
WHEN MATCHED THEN
  UPDATE SET
    booking_created_at = S.booking_created_at,
    booking_created_at_source = S.booking_created_at_source
"""


def upsert_booking_times(resolved: dict[str, str], project: str, dataset: str,
                         chunk_size: int = 2000) -> int:
    """Write resolved booking timestamps in place. Idempotent."""
    if not resolved:
        log.info("backfill: nothing resolved to write")
        return 0
    client = bigquery.Client(project=project)
    table_id = f"{project}.{dataset}.{TABLE}"
    sql = build_timestamp_merge_sql(table_id)
    rows = [
        {"booking_number": number,
         "booking_created_at": timestamp,
         "booking_created_at_source": SOURCE_clientco}
        for number, timestamp in sorted(resolved.items())
    ]
    total = 0
    for start in range(0, len(rows), chunk_size):
        chunk = rows[start:start + chunk_size]
        config = bigquery.QueryJobConfig(query_parameters=[
            bigquery.ScalarQueryParameter("rows_json", "STRING", json.dumps(chunk)),
        ])
        job = client.query(sql, job_config=config)
        job.result()
        affected = int(getattr(job, "num_dml_affected_rows", 0) or 0)
        total += affected
        log.info("backfill: timestamp MERGE %d-%d/%d -> %d row(s) updated (job %s)",
                 start + 1, start + len(chunk), len(rows), affected, job.job_id)
    log.info("backfill: %d row(s) updated across %d booking(s)", total, len(rows))
    return total


def backfill_timestamps(project: str, dataset: str, token: str, account_id: str,
                        user_id: str, since: str | None, until: str | None,
                        limit: int | None, workers: int, retries: int,
                        delay: int) -> int:
    """Sweep history: give every known booking its real creation timestamp."""
    client = bigquery.Client(project=project)
    table_id = f"{project}.{dataset}.{TABLE}"
    numbers = select_unresolved_bookings(client, table_id, since, until, limit)
    if not numbers:
        log.info("backfill: nothing to do — every booking already carries a real "
                 "timestamp")
        return 0

    batch_size = max(1, int(os.environ.get("BACKFILL_BATCH_SIZE", "1000")))
    written = 0
    for start in range(0, len(numbers), batch_size):
        batch = numbers[start:start + batch_size]
        log.info("backfill: batch %d-%d of %d", start + 1, start + len(batch), len(numbers))
        resolved, unresolved = resolve_booking_times(
            batch, token, account_id, user_id,
            workers=workers, retries=retries, delay=delay)
        written += upsert_booking_times(resolved, project, dataset)
        if unresolved:
            log.warning("backfill: %d booking(s) in this batch could not be resolved "
                        "(they keep their existing value): %s",
                        len(unresolved), ", ".join(sorted(unresolved)[:10]))
    log.info("backfill: done — %d row(s) updated, %d booking(s) swept",
             written, len(numbers))
    return written


def assert_unique(client: bigquery.Client, table_id: str, since: str, until: str,
                  max_attempts: int = 6, delay_seconds: int = 15) -> int:
    """Fail loudly if the MERGE key is duplicated in the merged window."""
    key_cols = ", ".join(KEY_COLUMNS)
    sql = f"""
    SELECT COUNT(*) AS n FROM (
      SELECT {key_cols}
      FROM `{table_id}`
      WHERE date BETWEEN DATE('{since}') AND DATE('{until}')
      GROUP BY {key_cols}
      HAVING COUNT(*) > 1
    )
    """
    n = 0
    for attempt in range(1, max_attempts + 1):
        rows = list(client.query(sql).result())
        n = int(rows[0][0]) if rows else 0
        if n == 0:
            log.info("uniqueness assertion PASSED: 0 duplicate (date, activity_id, "
                     "booking_attribute_id) key(s) in %s..%s (attempt %d/%d)",
                     since, until, attempt, max_attempts)
            return 0
        if attempt < max_attempts:
            log.warning("uniqueness assertion found %d duplicate key(s) on attempt "
                        "%d/%d — rechecking in %ds", n, attempt, max_attempts, delay_seconds)
            time.sleep(delay_seconds)
    raise DuplicateKeyError(
        f"uniqueness assertion FAILED: {n} duplicate (date, activity_id, "
        f"booking_attribute_id) key(s) in {table_id} between {since} and {until}"
    )


# --------------------------------------------------------------------------- #
# Window
# --------------------------------------------------------------------------- #

def _today(tz_name: str) -> datetime.date:
    return datetime.datetime.now(ZoneInfo(tz_name)).date()


def resolve_dates(lookback_days: int, forward_days: int, tz_name: str,
                  single_date: str | None = None) -> list[str]:
    """Days to pull, oldest first: [today - lookback .. today + forward]."""
    if single_date:
        return [datetime.date.fromisoformat(single_date).isoformat()]
    today = _today(tz_name)
    start = today - datetime.timedelta(days=max(0, lookback_days))
    end = today + datetime.timedelta(days=max(0, forward_days))
    return [
        (start + datetime.timedelta(days=offset)).isoformat()
        for offset in range((end - start).days + 1)
    ]


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def main() -> None:
    parser = argparse.ArgumentParser(
        description="clientco booking manifest (clientco) -> BigQuery")
    parser.add_argument("--lookback-days", type=int,
                        default=int(os.environ.get("LOOKBACK_DAYS", "7")),
                        help="days back from today (default 7)")
    parser.add_argument("--forward-days", type=int,
                        default=int(os.environ.get("FORWARD_DAYS", "0")),
                        help="days ahead of today (default 0)")
    parser.add_argument("--date", default=None,
                        help="pull exactly one day (YYYY-MM-DD)")
    parser.add_argument("--dry-run", action="store_true",
                        help="fetch and parse, write nothing to BigQuery")
    parser.add_argument("--assert-only", action="store_true",
                        help="skip the pull and only run the uniqueness assertion")
    parser.add_argument("--no-booking-times", action="store_true",
                        help="do not call clientcoSearchBookings; leave the timestamp untouched")
    parser.add_argument("--backfill-timestamps", action="store_true",
                        help="sweep history for real booking creation times")
    parser.add_argument("--since", default=None,
                        help="(backfill) only bookings on/after this trip date")
    parser.add_argument("--until", default=None,
                        help="(backfill) only bookings on/before this trip date")
    parser.add_argument("--limit", type=int, default=None,
                        help="(backfill) stop after N bookings")
    args = parser.parse_args()

    project = os.environ["BQ_PROJECT"]
    dataset = os.environ["BQ_DATASET"]
    secret_project = os.environ.get("clientco_SECRET_PROJECT", "REDACTED")
    secret_name = os.environ.get("clientco_SECRET_NAME", "clientco-token")
    account_id = os.environ.get("clientco_ACCOUNT_ID", "1")
    user_id = os.environ.get("clientco_USER_ID", "REDACTED")
    tz_name = os.environ.get("REPORT_TIMEZONE", DEFAULT_TZ)
    workers = int(os.environ.get("BOOKING_TIME_WORKERS", "4"))
    booking_retries = int(os.environ.get("BOOKING_TIME_RETRIES", "3"))
    booking_delay = int(os.environ.get("BOOKING_TIME_RETRY_DELAY_SECONDS", "5"))

    table_id = f"{project}.{dataset}.{TABLE}"

    if args.backfill_timestamps:
        token = get_secret(secret_project, secret_name)
        backfill_timestamps(project, dataset, token, account_id, user_id,
                            args.since, args.until, args.limit, workers,
                            booking_retries, booking_delay)
        log.info("done (backfill-timestamps)")
        return

    days = resolve_dates(args.lookback_days, args.forward_days, tz_name, args.date)
    log.info("window %s → %s (%d day(s), tz %s)", days[0], days[-1], len(days), tz_name)

    if args.assert_only:
        client = bigquery.Client(project=project)
        assert_unique(client, table_id, days[0], days[-1])
        log.info("done (assert-only)")
        return

    token = get_secret(secret_project, secret_name)

    rows: list[dict] = []
    headers: list[dict] = []
    failed_days: list[tuple[str, str]] = []
    total_days = len(days)
    for idx, day in enumerate(days, start=1):
        try:
            payload = fetch_manifest(
                token, account_id, user_id, day,
                retries=int(os.environ.get("clientco_RETRIES", "4")),
                delay=int(os.environ.get("clientco_RETRY_DELAY_SECONDS", "30")),
            )
            day_rows, header = parse_manifest(payload, day)
            rows.extend(day_rows)
            headers.append(header)
            log.info("day %d/%d %s: %d booking row(s), %d passenger(s)",
                     idx, total_days, day, len(day_rows),
                     sum(r["passenger_count"] or 0 for r in day_rows))
        except Exception as exc:  # noqa: BLE001 — one bad day must not kill a backfill
            failed_days.append((day, f"{type(exc).__name__}: {exc}"))
            log.error("day %d/%d %s FAILED: %s — continuing", idx, total_days, day, exc)

    log.info("window fetch complete: %d/%d day(s) OK, %d failed, %d total row(s)",
             total_days - len(failed_days), total_days, len(failed_days), len(rows))
    for day, reason in failed_days:
        log.warning("  failed %s: %s", day, reason)

    if not rows and failed_days:
        raise RuntimeError(
            f"all {total_days} day(s) failed (or produced 0 rows) — nothing to merge; "
            f"first failure: {failed_days[0][1]}"
        )

    ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    for row in rows:
        row["ingested_at"] = ingested_at
        row["booking_created_at"] = None
        row["booking_created_at_source"] = None

    # Real booking-creation times, one search per distinct booking number.
    resolved: dict[str, str] = {}
    if args.no_booking_times:
        log.warning("booking times: DISABLED (--no-booking-times) — the manifest "
                    "carries no creation date, so booking_created_at is left untouched")
    else:
        numbers = {r["booking_number"] for r in rows}
        if not args.dry_run:
            try:
                resolved = fetch_known_booking_times(
                    bigquery.Client(project=project), table_id, numbers)
            except Exception as exc:  # noqa: BLE001 — never block the run on the cache
                log.warning("booking times: known-timestamp cache unavailable "
                            "(%s: %s) — resolving everything", type(exc).__name__, exc)
                resolved = {}
        pending = numbers - set(resolved)
        if pending:
            fresh, _ = resolve_booking_times(
                pending, token, account_id, user_id,
                workers=workers, retries=booking_retries, delay=booking_delay)
            resolved.update(fresh)
    stamped = apply_booking_times(rows, resolved)
    log.info("booking times: %d/%d row(s) carry a real creation time", stamped, len(rows))

    fetched = len(rows)
    rows = dedupe_rows(rows)
    log.info("fetched %d row(s) across %d day(s); %d unique key(s); %d passenger(s)",
             fetched, len(days), len(rows), sum(r["passenger_count"] or 0 for r in rows))

    if args.dry_run:
        log.info("dry run: %d row(s) parsed, nothing written", len(rows))
        for header in headers:
            log.info("  %s: activities/bookings header totalGuests=%s checkedIn=%s",
                     header["date"], header["total_guests"], header["total_guests_checked_in"])
        log.info("done (dry run)")
        return

    affected = upsert_bq(rows, project, dataset)
    log.info("normal refresh: %d row(s) merged into %s", affected, table_id)

    client = bigquery.Client(project=project)
    assert_unique(client, table_id, days[0], days[-1])
    log.info("done")


if __name__ == "__main__":
    main()

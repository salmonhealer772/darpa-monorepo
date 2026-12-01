#!/usr/bin/env python3
"""darpa-attribution-upload — daily offline-conversion upload.

Ports the proven 2026-11-25 batch path (tests/test_batch_upload.py, which
attributed 5.0 conversions / $2,318.76 to two campaigns on 2026-11-27) into a
Cloud Run job with a durable BigQuery ledger instead of a local JSON file.

What it does, once per run:
  1. Read WON Close deals (value in CENTS) and clientco bookings (value already
     DOLLARS, from clientco_value()) that ARRIVED since the last run — keyed on the
     booking time (`booking_created_at`, dispatch-2), with a LOOKBACK_DAYS (90)
     safety window. Never keyed on the trip date: a booking for next summer is
     sent on the next run, not next summer.
  2. Normalize + SHA-256 PII — Google and Meta get DIFFERENT hashes.
  3. Drop anything already recorded in darpa.upload_ledger (idempotent rerun).
  4. POST to Google Data Manager events:ingest and Meta CAPI /events.
  5. Record accepted transaction ids in darpa.upload_ledger, per chunk, only
     after that chunk's HTTP 200.

Read-only against Close, clientco, Ads and Meta. Uploads conversions only; never
touches campaign config.

PII rule: raw email/phone/name are never logged, never persisted, never sent
anywhere except as a SHA-256 hex digest. Logs show 16-char digest prefixes only.
`log()` actively redacts anything that looks like an email or phone number, so a
stray f-string cannot leak PII into Cloud Logging.

Known gap (documented, not hidden): neither daily_close_opportunity nor
daily_clientco carries a consent column, so this job cannot filter on recorded
consent. It declares CONSENT_GRANTED like the proven run. See RESIDUAL RISK in
infra/upload/README.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

try:  # google-auth is in requirements.txt
    import google.auth
    from google.auth.transport.requests import Request as AuthRequest
    from google.oauth2 import service_account
except ImportError:  # pragma: no cover
    raise SystemExit("google-auth missing: pip install -r requirements.txt")

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "run-job"))   # repo layout: run-job/clientco_value.py
from clientco_value import clientco_value  # noqa: E402

# ---------------------------------------------------------------- configuration

PROJECT = os.environ.get("GCP_PROJECT", "darpa-pipeline")
DATASET = os.environ.get("DARPA_DATASET", "darpa")
BQ_CLOSE = os.environ.get("BQ_CLOSE", f"{PROJECT}.{DATASET}.daily_close_opportunity")
BQ_clientco = os.environ.get("BQ_clientco", f"{PROJECT}.{DATASET}.daily_clientco")
LEDGER = os.environ.get("LEDGER_TABLE", f"{PROJECT}.{DATASET}.upload_ledger")
RUNS_TABLE = os.environ.get("RUNS_TABLE", f"{PROJECT}.{DATASET}.upload_runs")

LOOKBACK_DAYS = int(os.environ.get("LOOKBACK_DAYS", "90"))  # Google's match window
clientco_LIMIT = int(os.environ.get("clientco_LIMIT", "0"))  # 0 = every priced booking in window

# Per-platform event-time ceilings. A conversion timestamped at booking time can
# be older than a platform accepts (backfill / stale watermark). Google keeps the
# booking date inside its 90-day match window; Meta's CAPI rejects events older
# than 7 days. We DROP the ones past the ceiling and log the count — event_time is
# never moved forward to force an old conversion through.
GOOGLE_EVENT_MAX_AGE_DAYS = int(os.environ.get("GOOGLE_EVENT_MAX_AGE_DAYS",
                                               str(LOOKBACK_DAYS)))
META_EVENT_MAX_AGE_DAYS = int(os.environ.get("META_EVENT_MAX_AGE_DAYS", "7"))

GOOGLE_ADS_ACCOUNT_ID = os.environ.get("GOOGLE_ADS_ACCOUNT_ID", "REDACTED")
GOOGLE_CONVERSION_ACTION = os.environ.get("GOOGLE_CONVERSION_ACTION", "7915528261")
DM_ENDPOINT = "https://datamanager.googleapis.com/v1/events:ingest"
DM_STATUS_ENDPOINT = "https://datamanager.googleapis.com/v1/requestStatus:retrieve"
DM_SCOPE = "https://www.googleapis.com/auth/datamanager"

META_PIXEL_ID = os.environ.get("META_PIXEL_ID", "REDACTED")
META_GRAPH = f"https://graph.facebook.com/{os.environ.get('META_API_VERSION', 'v27.0')}"
META_TOKEN_SECRET = os.environ.get("META_TOKEN_SECRET", "darpa-meta-token")
META_TEST_CODE = os.environ.get("META_TEST_CODE", "DARPA_UPLOAD_TEST")
META_ACTION_SOURCE = os.environ.get("META_ACTION_SOURCE", "physical_store")

CONSENT_AD_USER_DATA = os.environ.get("CONSENT_AD_USER_DATA", "CONSENT_GRANTED")
CONSENT_AD_PERSONALIZATION = os.environ.get("CONSENT_AD_PERSONALIZATION", "CONSENT_GRANTED")

GOOGLE_CHUNK = int(os.environ.get("GOOGLE_CHUNK", "2000"))
META_CHUNK = int(os.environ.get("META_CHUNK", "500"))
GOOGLE_RPM_SLEEP = float(os.environ.get("GOOGLE_RPM_SLEEP", "0.3"))
TIMEOUT = int(os.environ.get("HTTP_TIMEOUT", "180"))

PACIFIC = ZoneInfo("America/Los_Angeles")
RUN_ID = (os.environ.get("CLOUD_RUN_EXECUTION") or f"local-{uuid.uuid4().hex[:8]}")


# ---------------------------------------------------------------------- logging

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{6,}\d")


def log(msg: str = "") -> None:
    """Print with a redaction net: nothing email- or phone-shaped survives."""
    msg = EMAIL_RE.sub("[REDACTED_EMAIL]", str(msg))
    msg = PHONE_RE.sub("[REDACTED_PHONE]", msg)
    print(msg, flush=True)


def short(h: str | None) -> str:
    return (h[:16] + "…") if h else "—"


# ---------------------------------------------------------------------- hashing
# Locked spec: infra/compliance/README.md. Google and Meta normalize DIFFERENTLY.
# A wrong hash uploads 200 OK and matches zero people — these functions are the
# product, so they are unit-tested in tests/test_upload_hashing.py.


def norm_email_google(raw: str | None) -> str | None:
    """trim -> lowercase -> (gmail/googlemail) strip dots + everything after '+'."""
    if not raw:
        return None
    e = raw.strip().lower()
    if "@" not in e:
        return None
    local, _, domain = e.rpartition("@")
    if domain in ("gmail.com", "googlemail.com"):
        local = local.split("+", 1)[0].replace(".", "")
    if not local or not domain:
        return None
    return f"{local}@{domain}"


def norm_email_meta(raw: str | None) -> str | None:
    """trim -> lowercase only. Dots and '+' are KEPT (Meta's rule)."""
    if not raw:
        return None
    e = raw.strip().lower()
    if "@" not in e:
        return None
    local, _, domain = e.rpartition("@")
    if not local or not domain:
        return None
    return f"{local}@{domain}"


def norm_phone_digits(raw: str | None) -> str | None:
    """digits only; bare 10-digit US numbers get the +1 country code."""
    if not raw:
        return None
    d = re.sub(r"\D", "", raw)
    if len(d) == 10:
        d = "1" + d
    if len(d) < 11 or len(d) > 15:
        return None
    return d


def norm_name(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    n = re.sub(r"[^\w\s]", "", raw.strip().lower())
    n = re.sub(r"\s+", " ", n).strip()
    return n or None


def sha256_hex(v: str) -> str:
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def hash_email_google(raw: str | None) -> str | None:
    n = norm_email_google(raw)
    return sha256_hex(n) if n else None


def hash_email_meta(raw: str | None) -> str | None:
    n = norm_email_meta(raw)
    return sha256_hex(n) if n else None


def hash_phone(raw: str | None, e164: bool) -> str | None:
    d = norm_phone_digits(raw)
    if not d:
        return None
    return sha256_hex("+" + d if e164 else d)


def hash_name(raw: str | None) -> str | None:
    n = norm_name(raw)
    return sha256_hex(n) if n else None


def split_name(raw: str | None) -> tuple[str | None, str | None]:
    if not raw or not raw.strip():
        return None, None
    parts = raw.strip().split()
    if len(parts) == 1:
        return parts[0], None
    return parts[0], parts[-1]


# ------------------------------------------------------------------------ auth

_CREDS = None
_BOOT = None
_KEY_INFO = "unset"
# Data Manager rejects a cloud-platform-only token with 403
# ACCESS_TOKEN_SCOPE_INSUFFICIENT, so every token is minted with its scope too.
DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/bigquery",
    DM_SCOPE,
]


def _bootstrap_token() -> str:
    """The runtime SA's own ADC token — used only to read the credential secret."""
    global _BOOT
    if _BOOT is None:
        _BOOT, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not _BOOT.valid:
        _BOOT.refresh(AuthRequest())
    return _BOOT.token


def _sa_key_info() -> dict | None:
    """Optional explicit credential for the upload principals.

    Google Ads authorizes the *identity*, not the project, and only the
    marketing SA is linked to Ads customer REDACTED. Cloud Run cannot actAs
    it (no serviceAccountUser), so the job can be pointed at a Secret Manager
    secret holding that key. Unset -> plain ADC, which is the preferred path
    once the IAM exists.
    """
    global _KEY_INFO
    if _KEY_INFO != "unset":
        return _KEY_INFO
    inline = os.environ.get("SA_KEY_JSON")
    if inline:
        _KEY_INFO = json.loads(inline)
        return _KEY_INFO
    secret = os.environ.get("SA_KEY_SECRET")
    if not secret:
        _KEY_INFO = None
        return None
    import base64
    url = (f"https://secretmanager.googleapis.com/v1/projects/{PROJECT}"
           f"/secrets/{secret}/versions/latest:access")
    r = requests.get(url, headers={"Authorization": f"Bearer {_bootstrap_token()}"}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"credential secret {secret} unreadable: {r.status_code} {r.text[:200]}")
    _KEY_INFO = json.loads(base64.b64decode(r.json()["payload"]["data"]).decode())
    log(f"auth: using service-account key from secret {secret} "
        f"({_KEY_INFO.get('client_email')})")
    return _KEY_INFO


def token(scopes: list[str] | None = None) -> str:
    global _CREDS
    scopes = scopes or DEFAULT_SCOPES
    if _CREDS is None:
        info = _sa_key_info()
        if info:
            _CREDS = service_account.Credentials.from_service_account_info(info, scopes=scopes)
        else:
            _CREDS, _ = google.auth.default(scopes=scopes)
    if not _CREDS.valid:
        _CREDS.refresh(AuthRequest())
    return _CREDS.token


def auth_headers() -> dict:
    return {"Authorization": f"Bearer {token()}", "Content-Type": "application/json"}


# ------------------------------------------------------------------ BigQuery IO

def bq_query(sql: str) -> list[dict]:
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{PROJECT}/queries"
    r = requests.post(url, headers=auth_headers(),
                      json={"query": sql, "useLegacySql": False, "timeoutMs": 120000},
                      timeout=TIMEOUT)
    if r.status_code != 200:
        raise RuntimeError(f"BigQuery query failed {r.status_code}: {r.text[:400]}")
    body = r.json()
    while not body.get("jobComplete"):
        jid = body["jobReference"]["jobId"]
        loc = body["jobReference"].get("location", "US")
        time.sleep(2)
        body = requests.get(
            f"https://bigquery.googleapis.com/bigquery/v2/projects/{PROJECT}/queries/{jid}",
            headers=auth_headers(), params={"location": loc}, timeout=TIMEOUT).json()
    names = [f["name"] for f in body.get("schema", {}).get("fields", [])]
    return [{names[i]: c.get("v") for i, c in enumerate(row["f"])}
            for row in body.get("rows", [])]


def bq_dml(sql: str) -> None:
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{PROJECT}/queries"
    r = requests.post(url, headers=auth_headers(),
                      json={"query": sql, "useLegacySql": False, "timeoutMs": 120000},
                      timeout=TIMEOUT)
    if r.status_code != 200:
        raise RuntimeError(f"BigQuery DML failed {r.status_code}: {r.text[:400]}")


def bq_insert(table: str, rows: list[dict], tok: str | None = None) -> int:
    """Streaming insert. insertId makes a retry within ~1min a no-op."""
    if not rows:
        return 0
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{PROJECT}/datasets/{DATASET}/tables/{table}/insertAll"
    payload = {"rows": [{"insertId": r["insert_id"], "json": r["json"]} for r in rows]}
    headers = {"Authorization": f"Bearer {tok or token()}", "Content-Type": "application/json"}
    r = requests.post(url, headers=headers, json=payload, timeout=TIMEOUT)
    if r.status_code != 200:
        raise RuntimeError(f"ledger insert failed {r.status_code}: {r.text[:400]}")
    body = r.json()
    if body.get("insertErrors"):
        raise RuntimeError(f"ledger insert errors: {json.dumps(body['insertErrors'])[:400]}")
    return len(rows)


def ensure_ledger() -> None:
    bq_dml(f"""
        CREATE TABLE IF NOT EXISTS `{LEDGER}` (
          transaction_id STRING NOT NULL,
          source STRING NOT NULL,
          platform STRING NOT NULL,
          value_usd FLOAT64,
          conversion_date DATE,
          sent_at TIMESTAMP NOT NULL,
          request_id STRING,
          run_id STRING
        )
        PARTITION BY DATE(sent_at)
        CLUSTER BY platform, transaction_id
    """)
    bq_dml(f"""
        CREATE TABLE IF NOT EXISTS `{RUNS_TABLE}` (
          run_id STRING,
          stage STRING,
          started_at TIMESTAMP,
          finished_at TIMESTAMP,
          candidates INT64,
          google_uploaded INT64,
          google_skipped INT64,
          meta_uploaded INT64,
          meta_skipped INT64,
          value_usd FLOAT64,
          status STRING,
          detail STRING
        )
        PARTITION BY DATE(started_at)
    """)
    log(f"ledger ready: {LEDGER}")
    log(f"runs table ready: {RUNS_TABLE}")


def record_run(summary: dict) -> None:
    """Durable run summary. Cloud Logging is not always readable by operators,
    so every run leaves a queryable row in darpa.upload_runs.

    Deliberately written with the runtime SA's own token (not the upload
    credential), so a broken credential still reports its failure.
    """
    row = {"insert_id": summary["run_id"], "json": summary}
    try:
        bq_insert(RUNS_TABLE.split(".")[-1], [row], tok=_bootstrap_token())
        log(f"RUN RECORDED {RUNS_TABLE} run_id={summary['run_id']} status={summary['status']}")
    except Exception as e:                                    # never fail the run for telemetry
        log(f"WARN could not record run summary: {e}")


def ledger_ids(platform: str) -> set[str]:
    sql = f"""
        SELECT DISTINCT transaction_id
        FROM `{LEDGER}`
        WHERE platform = '{platform}'
          AND sent_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 120 DAY)
    """
    try:
        return {str(r["transaction_id"]) for r in bq_query(sql)}
    except RuntimeError as e:
        log(f"WARN ledger read failed ({e}); treating as empty")
        return set()


# ------------------------------------------------------------------ event time
# A conversion must be timestamped at BOOKING time, not trip time. A winter
# booking for a July tour credited in July is far outside Google's ~90d and
# Meta's 7d click-match windows, so the attribution is silently lost.

_NUM_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def parse_bq_ts(raw) -> dt.datetime | None:
    """Parse a BigQuery TIMESTAMP value.

    The v2 REST API serialises TIMESTAMP as seconds-since-epoch, and it does so
    in SCIENTIFIC NOTATION for large values ("1.795416913554291E9"). ISO-8601
    strings are accepted too. Never raises: a bad value is logged (never echoed —
    a 10-digit epoch looks like a phone number to the redactor) and treated as
    missing, which falls back to the trip date.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in ("none", "null"):
        return None
    try:
        if _NUM_RE.match(s):
            return dt.datetime.fromtimestamp(float(s), tz=dt.timezone.utc)
        parsed = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except (ValueError, OSError, OverflowError) as exc:
        log(f"WARN unparseable timestamp value ({type(exc).__name__}: {exc}); "
            "using the trip-date fallback")
        return None


def noon_pacific(d: dt.date) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day, 12, 0, tzinfo=PACIFIC)


def clamp_not_future(ts: dt.datetime) -> dt.datetime:
    """Never send an event in the future (clock skew / derived timestamps)."""
    ceiling = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)
    return ceiling if ts > ceiling else ts


def trip_date_event_ts(date_str: str) -> dt.datetime:
    """Fallback conversion time: trip date at noon Pacific, never future."""
    d = dt.date.fromisoformat(str(date_str)[:10])
    return clamp_not_future(noon_pacific(d))


def resolve_event_ts(booking_created_at, trip_date: str) -> tuple[dt.datetime, str]:
    """Conversion time for one booking + the provenance of that timestamp.

    `booking_created_at` (dispatch-2, the real clientco booking time) wins. When it
    is null — or unparseable — fall back to the trip date and FLAG it, so the run
    log shows how many conversions were dated by trip rather than by booking.
    """
    ts = parse_bq_ts(booking_created_at)
    if ts is not None:
        return clamp_not_future(ts), "booking_created_at"
    return trip_date_event_ts(trip_date), "trip_date_fallback"


# --------------------------------------------------------------- record pickup

def pick_close(days: int, today: dt.date) -> list[dict]:
    """Every won Close deal in window with an email and a real value."""
    sql = f"""
        SELECT opportunity_id, lead_id, contact_email, contact_phone, contact_name,
               value, date_won, lead_source, lead_source_channel
        FROM `{BQ_CLOSE}`
        WHERE status_type = 'won'
          AND value > 0
          AND contact_email IS NOT NULL AND TRIM(contact_email) != ''
          AND date_won BETWEEN DATE_SUB('{today.isoformat()}', INTERVAL {days} DAY)
                           AND '{today.isoformat()}'
        ORDER BY date_won DESC, opportunity_id ASC
    """
    out = []
    for r in bq_query(sql):
        g = hash_email_google(r["contact_email"])
        if not g:
            continue
        fn, ln = split_name(r.get("contact_name"))
        date_won = str(r["date_won"])[:10]
        out.append({
            "source": "close",
            "id": str(r["opportunity_id"]),
            "date": date_won,
            # A Close deal's conversion moment is the day it was won.
            "event_ts": trip_date_event_ts(date_won),
            "event_ts_source": "date_won",
            "value": round(float(r["value"]) / 100.0, 2),   # CENTS -> DOLLARS
            "g_email": g,
            "m_email": hash_email_meta(r["contact_email"]),
            "g_phone": hash_phone(r.get("contact_phone"), e164=True),
            "m_phone": hash_phone(r.get("contact_phone"), e164=False),
            "fn": hash_name(fn),
            "ln": hash_name(ln),
        })
    return out


def previous_watermark() -> dt.datetime | None:
    """Start of the last successful real run — the incremental watermark.

    upload_runs gets its row at the END of a run with the run's started_at, so
    keying on started_at (not finished_at) guarantees a booking that arrived
    while the previous run was executing is re-read by this one. A missing table
    or failed read is logged and treated as "no watermark" — the LOOKBACK_DAYS
    safety window then covers the gap.
    """
    sql = f"""
        SELECT MAX(started_at) AS watermark
        FROM `{RUNS_TABLE}`
        WHERE status = 'ok' AND stage = 'real'
    """
    try:
        rows = bq_query(sql)
    except RuntimeError as e:
        log(f"WARN watermark read failed ({e}); using the {LOOKBACK_DAYS}d safety window")
        return None
    wm = parse_bq_ts(rows[0].get("watermark")) if rows else None
    if wm is None:
        log(f"watermark: none (no successful real run yet) -> {LOOKBACK_DAYS}d safety window")
    else:
        log(f"watermark: last successful run started {wm.isoformat()}")
    return wm


def pick_clientco(days: int, limit: int,
              watermark: dt.datetime | None = None) -> tuple[list[dict], dict]:
    """Every booking that ARRIVED in the window — keyed on booking time.

    The read window is on COALESCE(booking_created_at, ingested_at), never on the
    trip date: a customer who books a summer tour in winter is sent on the next
    run, not next summer. The window starts at the earlier of
    (last successful run's start, now - days): the watermark gives the "rows that
    entered since the last run" guarantee; the 90-day floor is the safety net if
    the watermark is missing, stale, or a timestamp is backfilled. The upload
    ledger is the idempotency backstop for the overlap.

    Value per booking is the sum of its non-retail activity rows (dispatch-1
    prices every real tour; retail SKUs remain unpriced and excluded).
    """
    now = dt.datetime.now(dt.timezone.utc)
    safety = now - dt.timedelta(days=days)
    start = min([t for t in (watermark, safety) if t is not None])
    sql = f"""
        SELECT booking_number,
               ANY_VALUE(date) AS date,
               activity_id, passenger_count, email, mobile,
               guest_first_name, guest_last_name,
               ANY_VALUE(booking_created_at) AS booking_created_at,
               ANY_VALUE(ingested_at) AS ingested_at
        FROM `{BQ_clientco}`
        WHERE COALESCE(booking_created_at, ingested_at)
                >= TIMESTAMP('{start.astimezone(dt.timezone.utc).isoformat()}')
          AND email IS NOT NULL AND TRIM(email) != ''
          AND activity_id IS NOT NULL
        GROUP BY booking_number, activity_id, passenger_count, email, mobile,
                 guest_first_name, guest_last_name
    """
    rows = bq_query(sql)
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(str(r["booking_number"]), []).append(r)

    candidates, no_price, multi, unpriced_ids = [], 0, 0, set()
    by_ts_source = {"booking_created_at": 0, "trip_date_fallback": 0}
    for bn, rws in by.items():
        vals = [clientco_value(r["activity_id"], r["passenger_count"]) for r in rws]
        priced = [v for v in vals if v is not None and v > 0]
        if not priced:
            # Dispatch-1 prices every real tour, so this is now a retail-only
            # booking (gratuity/gear/shipping) or an unknown activity id — never
            # a $0 conversion. Surface unknown ids instead of silently dropping.
            no_price += 1
            unpriced_ids.update(str(r["activity_id"]) for r in rws)
            continue
        if len(priced) > 1:
            multi += 1
        head = rws[0]
        g = hash_email_google(head.get("email"))
        if not g:
            continue
        event_dt, ts_source = resolve_event_ts(head.get("booking_created_at"),
                                               str(head["date"]))
        by_ts_source[ts_source] += 1
        candidates.append({
            "source": "clientco",
            "id": bn,
            "date": str(head["date"])[:10],
            "event_ts": event_dt,
            "event_ts_source": ts_source,
            "value": round(float(sum(priced)), 2),          # already DOLLARS
            "g_email": g,
            "m_email": hash_email_meta(head.get("email")),
            "g_phone": hash_phone(head.get("mobile"), e164=True),
            "m_phone": hash_phone(head.get("mobile"), e164=False),
            "fn": hash_name(head.get("guest_first_name")),
            "ln": hash_name(head.get("guest_last_name")),
        })

    # Newest ARRIVALS first, so clientco_LIMIT (if ever set) drops the oldest.
    candidates.sort(key=lambda r: (-r["event_ts"].timestamp(), r["id"]))
    if limit > 0:
        candidates = candidates[:limit]
    meta = {"bookings_total": len(by), "priced_total": len(candidates),
            "retail_only_skipped": no_price, "multi_row_summed": multi,
            "unpriced_activity_ids": sorted(unpriced_ids),
            "event_ts_booking": by_ts_source["booking_created_at"],
            "event_ts_trip_fallback": by_ts_source["trip_date_fallback"],
            "window_start": start.astimezone(dt.timezone.utc).isoformat(),
            "window_days": days,
            "watermark": watermark.isoformat() if watermark else None}
    return candidates, meta


def verify_records(records: list[dict]) -> None:
    """Invariants that must hold before a single byte goes to a platform."""
    now = dt.datetime.now(dt.timezone.utc)
    seen = {}
    for r in records:
        for k in ("g_email", "m_email", "g_phone", "m_phone", "fn", "ln"):
            h = r.get(k)
            if h is not None:
                assert re.fullmatch(r"[0-9a-f]{64}", h), f"bad sha256 in {k}"
        assert r["g_email"], f"record {r['id']} has no google email hash"
        assert r["m_email"], f"record {r['id']} has no meta email hash"
        assert r["value"] > 0, f"record {r['id']} has non-positive value"
        # Trip dates may be arbitrarily far in the future or past — only the
        # CONVERSION time is bounded, and only by "not in the future". Age
        # ceilings are per platform and applied in select_send_sets().
        ts = r.get("event_ts")
        assert isinstance(ts, dt.datetime) and ts.tzinfo is not None, \
            f"record {r['id']} has no timezone-aware event timestamp"
        assert ts <= now + dt.timedelta(minutes=5), \
            f"record {r['id']} has a future event timestamp {ts.isoformat()}"
        key = (r["source"], r["id"])
        assert key not in seen, f"duplicate transaction in {r['source']}: {r['id']}"
        seen[key] = 1


# ---------------------------------------------------------------- payload build

def google_event(r: dict) -> dict:
    ids = [{"emailAddress": r["g_email"]}]
    if r["g_phone"]:
        ids.append({"phoneNumber": r["g_phone"]})
    return {
        "transactionId": r["id"],
        "eventTimestamp": r["event_ts"].astimezone(dt.timezone.utc)
                                   .isoformat().replace("+00:00", "Z"),
        "eventSource": "WEB",
        "conversionValue": float(r["value"]),
        "currency": "USD",
        "userData": {"userIdentifiers": ids},
    }


def google_payload(events: list[dict], validate_only: bool) -> dict:
    return {
        "destinations": [{
            "operatingAccount": {"accountType": "GOOGLE_ADS", "accountId": GOOGLE_ADS_ACCOUNT_ID},
            "loginAccount": {"accountType": "GOOGLE_ADS", "accountId": GOOGLE_ADS_ACCOUNT_ID},
            "productDestinationId": GOOGLE_CONVERSION_ACTION,
        }],
        "events": events,
        "encoding": "HEX",
        "consent": {"adUserData": CONSENT_AD_USER_DATA,
                    "adPersonalization": CONSENT_AD_PERSONALIZATION},
        "validateOnly": validate_only,
    }


def meta_event(r: dict) -> dict:
    ud = {"em": [r["m_email"]]}
    if r["m_phone"]:
        ud["ph"] = [r["m_phone"]]
    if r["fn"]:
        ud["fn"] = [r["fn"]]
    if r["ln"]:
        ud["ln"] = [r["ln"]]
    return {
        "event_name": "Purchase",
        "event_time": int(r["event_ts"].timestamp()),
        "event_id": r["id"],
        "action_source": META_ACTION_SOURCE,
        "user_data": ud,
        "custom_data": {"currency": "usd", "value": float(r["value"]), "order_id": r["id"]},
    }


def post_retry(url: str, *, json_body: dict, attempts: int = 5) -> dict:
    last = {}
    for i in range(attempts):
        try:
            rr = requests.post(url, headers=auth_headers(), json=json_body, timeout=TIMEOUT)
            last = {"http": rr.status_code, "body": rr.json() if rr.content else {}}
        except Exception as e:                                    # network hiccup
            last = {"http": 0, "body": {"error": str(e)[:200]}}
        if last["http"] == 200:
            return last
        if last["http"] in (0, 429, 500, 502, 503, 504):
            time.sleep(min(2 ** i, 30))
            continue
        return last
    return last


def meta_token() -> str:
    tok = os.environ.get("META_TOKEN")
    if tok:
        return tok.strip()
    url = (f"https://secretmanager.googleapis.com/v1/projects/{PROJECT}"
           f"/secrets/{META_TOKEN_SECRET}/versions/latest:access")
    r = requests.get(url, headers=auth_headers(), timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"secret {META_TOKEN_SECRET} fetch failed {r.status_code}: {r.text[:200]}")
    import base64
    return base64.b64decode(r.json()["payload"]["data"]).decode().strip()


def post_meta(url: str, body: dict, attempts: int = 5) -> dict:
    """Meta takes the token in the body, so it can't use post_retry's headers."""
    last = {}
    for i in range(attempts):
        try:
            rr = requests.post(url, json=body, timeout=TIMEOUT)
            last = {"http": rr.status_code, "body": rr.json() if rr.content else {}}
        except Exception as e:
            last = {"http": 0, "body": {"error": str(e)[:200]}}
        if last["http"] == 200:
            return last
        if last["http"] in (0, 429, 500, 502, 503, 504):
            time.sleep(min(2 ** i, 30))
            continue
        return last
    return last


# ----------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["plan", "validate", "real"], default="real")
    ap.add_argument("--lookback-days", type=int, default=LOOKBACK_DAYS)
    ap.add_argument("--clientco-limit", type=int, default=clientco_LIMIT)
    a = ap.parse_args()

    log(f"=== darpa-attribution-upload run={RUN_ID} stage={a.stage} "
        f"project={PROJECT} lookback={a.lookback_days}d ===")
    summary = {"run_id": RUN_ID, "stage": a.stage,
               "started_at": dt.datetime.now(dt.timezone.utc).isoformat(),
               "finished_at": None, "candidates": 0,
               "google_uploaded": 0, "google_skipped": 0,
               "meta_uploaded": 0, "meta_skipped": 0,
               "value_usd": 0.0, "status": "failed", "detail": ""}
    # Every failure — including one before the first source query — leaves a row,
    # because Cloud Logging is not always readable by the operators on this box.
    try:
        return _run(a, summary)
    except SystemExit as e:
        summary["detail"] = str(e)[:900]
        summary["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        record_run(summary)
        raise
    except Exception as e:
        summary["detail"] = f"{type(e).__name__}: {e}"[:900]
        summary["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        record_run(summary)
        raise


def _run(a, summary: dict) -> int:
    today = dt.datetime.now(PACIFIC).date()

    watermark = previous_watermark()
    close = pick_close(a.lookback_days, today)
    clientco, zmeta = pick_clientco(a.lookback_days, a.clientco_limit, watermark=watermark)
    log(f"close : {len(close)} won deals  ${sum(r['value'] for r in close):,.2f}")
    log(f"clientco  : {len(clientco)} contactable bookings of {zmeta['bookings_total']} "
        f"arrived in window  ${sum(r['value'] for r in clientco):,.2f}")
    log(f"        window_start={zmeta['window_start']} days={zmeta['window_days']} "
        f"retail_only_skipped={zmeta['retail_only_skipped']} "
        f"multi-activity summed={zmeta['multi_row_summed']}")
    log(f"        event_ts: booking_created_at={zmeta['event_ts_booking']} "
        f"trip_date_fallback={zmeta['event_ts_trip_fallback']}")
    if zmeta["unpriced_activity_ids"]:
        log(f"WARN activity ids with no price (retail or unknown, not sent): "
            f"{zmeta['unpriced_activity_ids'][:20]}")

    records = close + clientco
    verify_records(records)
    log(f"TOTAL : {len(records)} records  ${sum(r['value'] for r in records):,.2f}  "
        f"with_phone={sum(1 for r in records if r['g_phone'])} "
        f"with_name={sum(1 for r in records if r['fn'])}")

    if a.stage == "plan":
        if records:
            log(f"SAMPLE email digests: g={short(records[0]['g_email'])} "
                f"m={short(records[0]['m_email'])} (differ: "
                f"{records[0]['g_email'] != records[0]['m_email']})")
        log("PLAN only — no platform calls, no ledger writes.")
        return 0

    ensure_ledger()
    summary["candidates"] = len(records)
    summary["value_usd"] = round(sum(r["value"] for r in records), 2)
    return _send(a, records, summary)


def select_send_sets(records: list[dict], sent_g: set[str], sent_m: set[str], *,
                     use_ledger: bool = True,
                     now: dt.datetime | None = None) -> tuple[list[dict], list[dict], dict]:
    """Split records into per-platform send sets.

    1. Ledger: an id already accepted by that platform is never re-sent.
    2. Event-time ceiling: Google accepts a conversion timestamped inside its
       ~90-day match window; Meta's CAPI rejects `event_time` older than 7 days.
       Anything past the ceiling is DROPPED (counted + logged), never re-dated.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    g_floor = now - dt.timedelta(days=GOOGLE_EVENT_MAX_AGE_DAYS)
    m_floor = now - dt.timedelta(days=META_EVENT_MAX_AGE_DAYS)
    to_g: list[dict] = []
    to_m: list[dict] = []
    stats = {"ledger_google": 0, "ledger_meta": 0,
             "google_too_old": 0, "meta_too_old": 0}
    for r in records:
        if use_ledger and r["id"] in sent_g:
            stats["ledger_google"] += 1
        elif r["event_ts"] >= g_floor:
            to_g.append(r)
        else:
            stats["google_too_old"] += 1
        if use_ledger and r["id"] in sent_m:
            stats["ledger_meta"] += 1
        elif r["event_ts"] >= m_floor:
            to_m.append(r)
        else:
            stats["meta_too_old"] += 1
    return to_g, to_m, stats


def _send(a, records: list[dict], summary: dict) -> int:
    sent_g_ids = ledger_ids("google")
    sent_m_ids = ledger_ids("meta")

    to_g, to_m, sstats = select_send_sets(
        records, sent_g_ids, sent_m_ids, use_ledger=(a.stage != "validate"))
    log(f"LEDGER: skip google={sstats['ledger_google']} meta={sstats['ledger_meta']} "
        f"-> send google={len(to_g)} meta={len(to_m)}")
    log(f"EVENT-TIME: dropped google older than {GOOGLE_EVENT_MAX_AGE_DAYS}d="
        f"{sstats['google_too_old']} meta older than {META_EVENT_MAX_AGE_DAYS}d="
        f"{sstats['meta_too_old']}")

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    g_accepted, g_requests, ledger_rows = 0, [], []

    for i in range(0, len(to_g), GOOGLE_CHUNK):
        chunk = to_g[i:i + GOOGLE_CHUNK]
        payload = google_payload([google_event(r) for r in chunk],
                                 validate_only=(a.stage == "validate"))
        res = post_retry(DM_ENDPOINT, json_body=payload)
        rid = (res["body"] or {}).get("requestId")
        log(f"GOOGLE chunk {i // GOOGLE_CHUNK + 1}: n={len(chunk)} HTTP {res['http']} "
            f"requestId={rid}")
        if res["http"] != 200:
            log(f"GOOGLE FAILED body={json.dumps(res['body'])[:600]}")
            raise SystemExit(f"Google chunk failed: HTTP {res['http']} "
                             f"{json.dumps(res['body'])[:700]}")
        g_accepted += len(chunk)
        g_requests.append({"requestId": rid, "n": len(chunk)})
        if a.stage == "real":
            for r in chunk:
                ledger_rows.append({"insert_id": f"google:{r['id']}", "json": {
                    "transaction_id": r["id"], "source": r["source"], "platform": "google",
                    "value_usd": r["value"], "conversion_date": r["date"],
                    "sent_at": now_iso, "request_id": rid, "run_id": RUN_ID}})
        time.sleep(GOOGLE_RPM_SLEEP)

    if a.stage == "real" and ledger_rows:
        n = bq_insert("upload_ledger", ledger_rows)
        log(f"LEDGER: recorded {n} google ids")
        ledger_rows = []

    mtok = meta_token()
    m_received, m_requests = 0, []
    for i in range(0, len(to_m), META_CHUNK):
        chunk = to_m[i:i + META_CHUNK]
        body = {"data": [meta_event(r) for r in chunk], "access_token": mtok}
        if a.stage == "validate":
            body["test_event_code"] = META_TEST_CODE
        res = post_meta(f"{META_GRAPH}/{META_PIXEL_ID}/events", body)
        got = int((res["body"] or {}).get("events_received") or 0)
        log(f"META chunk {i // META_CHUNK + 1}: n={len(chunk)} HTTP {res['http']} "
            f"events_received={got} fbtrace={(res['body'] or {}).get('fbtrace_id')}")
        if res["http"] != 200:
            log(f"META FAILED body={json.dumps(res['body'])[:400]}")
            raise SystemExit("Meta chunk failed — nothing recorded for this chunk")
        m_received += got
        m_requests.append({"n": len(chunk), "events_received": got,
                           "fbtrace_id": (res["body"] or {}).get("fbtrace_id")})
        if a.stage == "real":
            for r in chunk:
                ledger_rows.append({"insert_id": f"meta:{r['id']}", "json": {
                    "transaction_id": r["id"], "source": r["source"], "platform": "meta",
                    "value_usd": r["value"], "conversion_date": r["date"],
                    "sent_at": now_iso, "request_id": None, "run_id": RUN_ID}})

    if a.stage == "real" and ledger_rows:
        n = bq_insert("upload_ledger", ledger_rows)
        log(f"LEDGER: recorded {n} meta ids")

    g_status = {}
    if a.stage == "real":
        for req in g_requests:
            if not req["requestId"]:
                continue
            st = google_request_status(req["requestId"], wait_s=int(os.environ.get("STATUS_WAIT", "60")))
            per = (st.get("body") or {}).get("requestStatusPerDestination", [])
            g_status[req["requestId"]] = per[0].get("requestStatus") if per else "PROCESSING"
            log(f"GOOGLE requestStatus {req['requestId']}: {g_status[req['requestId']]}")

    g_skipped = len(records) - len(to_g) if a.stage == "real" else 0
    m_skipped = len(records) - len(to_m) if a.stage == "real" else 0
    log("")
    log(f"RESULT stage={a.stage} candidates={len(records)} "
        f"google_uploaded={g_accepted} google_skipped={g_skipped} "
        f"meta_uploaded={m_received} meta_skipped={m_skipped} "
        f"value_usd=${sum(r['value'] for r in records):,.2f}")
    log(f"SUMMARY_JSON {json.dumps({'run_id': RUN_ID, 'stage': a.stage,
                                    'candidates': len(records),
                                    'google_uploaded': g_accepted,
                                    'meta_uploaded': m_received,
                                    'value_usd': round(sum(r['value'] for r in records), 2),
                                    'google_requests': g_requests,
                                    'meta_requests': m_requests,
                                    'google_status': g_status})}")

    summary.update({
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "google_uploaded": g_accepted, "google_skipped": g_skipped,
        "meta_uploaded": m_received, "meta_skipped": m_skipped,
        "status": "ok",
        "detail": f"google_request_ids={[q['requestId'] for q in g_requests]} "
                  f"google_status={g_status}"[:400],
    })
    record_run(summary)
    return 0


def google_request_status(request_id: str, wait_s: int = 60) -> dict:
    deadline = time.time() + wait_s
    last: dict = {}
    while True:
        r = requests.get(DM_STATUS_ENDPOINT, headers=auth_headers(),
                         params={"requestId": request_id}, timeout=60)
        last = {"http": r.status_code, "body": r.json() if r.content else {}}
        per = (last["body"] or {}).get("requestStatusPerDestination", [])
        sts = {d.get("requestStatus", "UNKNOWN") for d in per}
        if per and sts <= {"SUCCESS", "FAILED", "PARTIAL_SUCCESS"}:
            return last
        if time.time() > deadline:
            return last
        time.sleep(6)


if __name__ == "__main__":
    raise SystemExit(main())

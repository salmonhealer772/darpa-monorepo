"""The shared Close.com client — credentials, auth, `_fields` projection, paging.

Every object module talks to Close through this file and nothing else, which is
what makes "READ-ONLY against Close" a property of one small module: the only
verb it can issue is GET, on a path the caller passes in.

Three responsibilities:

  1. **Auth.** HTTP Basic with the API key as username and an empty password,
     read from Secret Manager at run time. The key never reaches the log, the
     disk or the image.
  2. **Projection.** ``projection()`` turns an object module's declared field
     tuple into Close's ``_fields`` parameter — one place that decides how much
     of an object we ask for, so a new module cannot accidentally pull the full
     payload.
  3. **Pagination.** ``fetch_all()`` walks ``_skip``/``_limit`` until
     ``has_more`` is false, honours ``Retry-After`` / ``ratelimit-reset`` on 429
     and 5xx, and refuses a page set that repeats an object id (a paging defect
     that would otherwise inflate row counts silently).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from google.cloud import secretmanager

BASE_URL = "https://api.close.com/api/v1/"

log = logging.getLogger("darpa-close-loader")


class CloseApiError(RuntimeError):
    """Close answered, but not with usable JSON."""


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


def auth_header(api_key: str) -> str:
    """Close uses HTTP Basic: API key as username, empty password."""
    return "Basic " + base64.b64encode(f"{api_key}:".encode("utf-8")).decode("ascii")


def client_for(api_key: str):
    """Return the read-only client callable the object modules fetch through.

    ``get(path, params) -> dict`` — nothing else. The key is captured in the
    closure, never passed to a module, never logged, and the only verb this can
    issue is GET (see ``close_get``). This is the seam B2–B5 build against.
    """
    def get(path: str, params: dict | None = None) -> dict:
        return close_get(path, api_key, params)

    get.__name__ = "close_client.get"
    return get


# --------------------------------------------------------------------------- #
# The `_fields` projection
# --------------------------------------------------------------------------- #

def projection(fields) -> str:
    """Declared field names -> Close's `_fields` parameter value.

    Order is preserved, blanks dropped, duplicates collapsed. An empty
    projection is a bug (Close would return the full payload), so it raises.
    """
    if isinstance(fields, str):
        fields = (fields,)
    seen: list[str] = []
    for name in fields or ():
        name = str(name).strip()
        if name and name not in seen:
            seen.append(name)
    if not seen:
        raise ValueError("a Close object module must declare at least one field")
    return ",".join(seen)


# --------------------------------------------------------------------------- #
# Close.com reads (GET only)
# --------------------------------------------------------------------------- #

def _retry_delay(response_headers: dict, fallback: float) -> float:
    """Honour Retry-After, else the ratelimit-reset window, else our backoff."""
    for header in ("retry-after", "ratelimit-reset"):
        raw = (response_headers or {}).get(header)
        if raw is None:
            continue
        try:
            value = float(str(raw).strip())
        except ValueError:
            continue
        if value > 0:
            return min(value, 300.0)
    return min(fallback, 300.0)


def close_get(path: str, api_key: str, params: dict | None = None,
              timeout: int = 60, retries: int = 5,
              delay: float = 5.0) -> dict:
    """GET one Close API page. Read-only; retries 429/5xx with backoff.

    The Authorization header is built per call and never logged.
    """
    base = os.environ.get("CLOSE_BASE_URL", BASE_URL)
    url = base.rstrip("/") + "/" + path.strip("/") + "/"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    last: Exception | None = None
    for attempt in range(1, max(1, retries) + 1):
        request = urllib.request.Request(
            url, headers={"Authorization": auth_header(api_key),
                          "Accept": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                headers = {k.lower(): v for k, v in response.headers.items()}
            try:
                payload = json.loads(body)
            except json.JSONDecodeError as exc:
                raise CloseApiError(f"unparseable JSON from /{path}/: {exc}") from exc
            if isinstance(payload, dict) and payload.get("error"):
                raise CloseApiError(f"Close error from /{path}/: {payload['error']}")
            if headers.get("ratelimit-remaining") == "0":
                wait = _retry_delay(headers, delay)
                log.info("/%s/: rate limit exhausted, sleeping %.0fs", path, wait)
                time.sleep(wait)
            return payload
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:  # noqa: BLE001 — best-effort body for the log
                pass
            last = CloseApiError(f"Close HTTP {exc.code} on /{path}/: {detail}")
            if exc.code not in (429, 500, 502, 503, 504):
                raise last from exc
            if attempt < retries:
                wait = _retry_delay(dict(exc.headers or {}), delay)
                log.warning("%s (attempt %d/%d) — retrying in %.0fs",
                            last, attempt, retries, wait)
                time.sleep(wait)
                delay = min(delay * 2, 120.0)
                continue
        except urllib.error.URLError as exc:
            last = CloseApiError(f"Close unreachable on /{path}/: {exc.reason}")
            if attempt < retries:
                log.warning("%s (attempt %d/%d) — retrying in %.0fs",
                            last, attempt, retries, delay)
                time.sleep(min(delay, 120.0))
                delay = min(delay * 2, 120.0)
                continue
        if attempt >= retries:
            break
    raise CloseApiError(f"/{path}/ failed after {retries} attempt(s): {last}")


def fetch_all(path: str, get, fields: str, page_size: int,
              max_pages: int, max_rows: int | None = None) -> list[dict]:
    """Page through a Close list endpoint with _skip/_limit until has_more=false.

    ``get`` is the bound, read-only client callable — ``get(path, params) -> dict``
    — so a caller can pass either ``client_for(api_key)`` (a real pull) or a stub
    (tests, an offline parse).
    """
    rows: list[dict] = []
    skip = 0
    seen: set[str] = set()
    for page in range(1, max(1, max_pages) + 1):
        payload = get(path, {
            "_limit": page_size,
            "_skip": skip,
            "_fields": fields,
        })
        data = payload.get("data") or []
        total = payload.get("total_results")
        for obj in data:
            oid = obj.get("id")
            if oid and oid in seen:
                # A paging defect that repeats an object would inflate the
                # counts silently — treat it as a hard error.
                raise CloseApiError(
                    f"/{path}/ returned {oid} twice at _skip={skip}; paging is unstable")
            if oid:
                seen.add(oid)
            rows.append(obj)
        log.info("/%s/ page %d: %d object(s) (_skip=%d, has_more=%s, total_results=%s)",
                 path, page, len(data), skip, payload.get("has_more"), total)
        if not payload.get("has_more"):
            break
        if not data:
            raise CloseApiError(
                f"/{path}/ said has_more=true with an empty page at _skip={skip}")
        if max_rows is not None and len(rows) >= max_rows:
            log.info("/%s/: stopping at --max-rows cap (%d)", path, max_rows)
            return rows[:max_rows]
        skip += len(data)
    else:
        raise CloseApiError(f"/{path}/ hit the CLOSE_MAX_PAGES={max_pages} safety valve "
                            f"after {len(rows)} object(s)")
    log.info("/%s/: %d object(s) fetched (total_results=%s)", path, len(rows), total)
    return rows

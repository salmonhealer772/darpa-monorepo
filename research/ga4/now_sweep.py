#!/usr/bin/env python3
"""READ-ONLY GA4 Admin API sweep for DARPA SDD (dispatch 04-ga4).

GET only. No PATCH/POST/DELETE anywhere in this file.
Dumps raw JSON per resource to OUT/ and prints a compact summary.
"""
import json, os, sys, time

import google.auth.transport.requests
import requests
from google.oauth2 import service_account

KEY = "/srv/nov18/creds/clientco-marketing-key.json"
SCOPE = "https://www.googleapis.com/auth/analytics.edit"
BASE = "https://analyticsadmin.googleapis.com/v1beta"
OUT = "/root/darpa-research/ga4/now-2026-11-20"

PIDS = ["REDACTED", "REDACTED", "REDACTED", "REDACTED"]
BRANDS = {
    "REDACTED": "Adventure Co",
    "REDACTED": "clientco",
    "REDACTED": "Wine Tours",
    "REDACTED": "clientco",
}

os.makedirs(OUT, exist_ok=True)


def token():
    c = service_account.Credentials.from_service_account_file(KEY, scopes=[SCOPE])
    c.refresh(google.auth.transport.requests.Request())
    return c.token


HDR = {"Authorization": "Bearer " + token()}
LOG = []


def get(path, params=None, label=None):
    url = path if path.startswith("http") else f"{BASE}/{path}"
    for attempt in range(4):
        r = requests.get(url, headers=HDR, params=params, timeout=90)
        if r.status_code in (429, 500, 503):
            time.sleep(2 * (attempt + 1))
            continue
        break
    LOG.append({"label": label or url, "url": url, "params": params,
                "status": r.status_code, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    print(f"[{r.status_code}] GET {url}" + (f"  params={params}" if params else ""))
    if r.status_code != 200:
        print("  BODY:", r.text[:500])
        return None
    return r.json()


def dump(name, obj):
    if obj is None:
        return
    with open(os.path.join(OUT, name), "w") as f:
        json.dump(obj, f, indent=2, sort_keys=True)


# ---- 1. account summaries -------------------------------------------------
summ = get("accountSummaries", {"pageSize": 200}, "accountSummaries")
dump("accountSummaries.json", summ)

# ---- 2. account list (admin-level) ---------------------------------------
accts = get("accounts", {"pageSize": 200}, "accounts")
dump("accounts.json", accts)

# ---- 3. every property under the parent account REDACTED -------------------
props_in_acct = get("properties", {"filter": "parent:accounts/REDACTED", "pageSize": 200},
                    "properties?filter=parent:accounts/REDACTED")
dump("properties_parent-REDACTED.json", props_in_acct)

# ---- 4. per-property detail + streams + bq links + retention -------------
report = {}
for pid in PIDS:
    print(f"\n===== property {pid} ({BRANDS[pid]}) =====")
    p = get(f"properties/{pid}", label=f"property {pid}")
    dump(f"property-{pid}.json", p)

    ds = get(f"properties/{pid}/dataStreams", {"pageSize": 200}, f"dataStreams {pid}")
    dump(f"dataStreams-{pid}.json", ds)

    bq = get(f"properties/{pid}/bigQueryLinks", {"pageSize": 200}, f"bigQueryLinks {pid}")
    dump(f"bigQueryLinks-{pid}.json", bq)

    ret = get(f"properties/{pid}/dataRetentionSettings", None, f"retention {pid}")
    dump(f"retention-{pid}.json", ret)

    report[pid] = {"property": p, "dataStreams": ds, "bigQueryLinks": bq, "retention": ret}

dump("_report.json", report)
with open(os.path.join(OUT, "_http-log.json"), "w") as f:
    json.dump(LOG, f, indent=2)
print("\nHTTP calls:", len(LOG), "| non-200:", sum(1 for x in LOG if x["status"] != 200))

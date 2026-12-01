#!/usr/bin/env python3
"""READ-ONLY: v1alpha bigQueryLinks + account details. GET only."""
import json, os, time
import google.auth.transport.requests, requests
from google.oauth2 import service_account

KEY = "/srv/nov18/creds/clientco-marketing-key.json"
SCOPE = "https://www.googleapis.com/auth/analytics.edit"
V1B = "https://analyticsadmin.googleapis.com/v1beta"
V1A = "https://analyticsadmin.googleapis.com/v1alpha"
OUT = "/root/darpa-research/ga4/now-2026-11-20"
os.makedirs(OUT, exist_ok=True)

PIDS = {"REDACTED": "Adventure Co", "REDACTED": "clientco",
        "REDACTED": "Wine Tours", "REDACTED": "clientco"}
ACCTS = {"REDACTED": "Adventure Co", "REDACTED": "clientco",
         "REDACTED": "Wine Tours", "REDACTED": "clientco"}

c = service_account.Credentials.from_service_account_file(KEY, scopes=[SCOPE])
c.refresh(google.auth.transport.requests.Request())
HDR = {"Authorization": "Bearer " + c.token}
LOG = []


def get(url, params=None, label=""):
    for attempt in range(4):
        r = requests.get(url, headers=HDR, params=params, timeout=90)
        if r.status_code in (429, 500, 503):
            time.sleep(2 * (attempt + 1)); continue
        break
    LOG.append({"label": label, "url": url, "status": r.status_code})
    print(f"[{r.status_code}] {label}  {url}" + (f" ?{params}" if params else ""))
    if r.status_code != 200:
        print("   ", r.text[:200].replace("\n", " "))
        return None
    return r.json()


# account display names
for aid, brand in ACCTS.items():
    a = get(f"{V1B}/accounts/{aid}", None, f"account {aid}")
    if a:
        json.dump(a, open(f"{OUT}/account-{aid}.json", "w"), indent=2, sort_keys=True)

# every property in each of those four accounts (proves no 5th property is hiding)
for aid in ACCTS:
    p = get(f"{V1B}/properties", {"filter": f"parent:accounts/{aid}", "pageSize": 200},
            f"properties in accounts/{aid}")
    if p:
        json.dump(p, open(f"{OUT}/properties-in-account-{aid}.json", "w"), indent=2, sort_keys=True)

# BigQuery links — v1alpha only
print("\n--- bigQueryLinks via v1alpha ---")
bqall = {}
for pid, brand in PIDS.items():
    for base_name, base in (("v1alpha", V1A), ("v1beta", V1B)):
        d = get(f"{base}/properties/{pid}/bigQueryLinks", {"pageSize": 200},
                f"bigQueryLinks {pid} ({base_name})")
        if d is not None:
            json.dump(d, open(f"{OUT}/bigQueryLinks-{pid}-{base_name}.json", "w"),
                      indent=2, sort_keys=True)
            bqall[pid] = {"base": base_name, "data": d}
            break

json.dump({"bigQueryLinks": bqall, "http": LOG}, open(f"{OUT}/_bqlinks-report.json", "w"),
          indent=2, sort_keys=True)
print("\nnon-200:", sum(1 for x in LOG if x["status"] != 200), "of", len(LOG))

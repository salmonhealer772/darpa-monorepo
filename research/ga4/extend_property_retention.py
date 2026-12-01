#!/usr/bin/env python3
"""Extend GA4 event-data retention for an clientco property (DARPA).

GA4 standard properties retain event data for at most 14 months. A property left at
TWO_MONTHS silently discards event data after ~60 days, which caps how far back a
Data-API re-pull (e.g. into BigQuery `darpa.daily_ga4`) can reach. This script raises
a property to FOURTEEN_MONTHS, the ceiling for a standard (non-360) property.

Note: raising retention preserves future data and widens future re-pull reach. It does
NOT restore rows that were already purged.

Usage:
  # show current retention for every clientco property (read-only)
  python3 ga4_extend_retention.py --list

  # inspect one property, no writes
  python3 ga4_extend_retention.py --property REDACTED --dry-run

  # apply
  python3 ga4_extend_retention.py --property REDACTED --to FOURTEEN_MONTHS

Auth: service-account key with the Analytics Admin API scope analytics.edit.
Key path comes from --key-file, else $GA4_SA_KEY, else the default below.
"""
import argparse
import json
import os
import sys

import google.auth.transport.requests
from google.oauth2 import service_account
import requests

DEFAULT_KEY = "/srv/nov18/creds/clientco-marketing-key.json"
SCOPE = "https://www.googleapis.com/auth/analytics.edit"
BASE = "https://analyticsadmin.googleapis.com/v1alpha/properties"

# clientco properties (GA4 numeric property IDs).
BRANDS = {
    "REDACTED": "Adventure Co",
    "REDACTED": "clientco",
    "REDACTED": "Wine Tours",
    "REDACTED": "clientco",
}


def token(key_file):
    creds = service_account.Credentials.from_service_account_file(key_file, scopes=[SCOPE])
    creds.refresh(google.auth.transport.requests.Request())
    return creds.token


def get_settings(hdr, pid):
    r = requests.get(f"{BASE}/{pid}/dataRetentionSettings", headers=hdr, timeout=60)
    r.raise_for_status()
    return r.json()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--property", help="GA4 numeric property ID to change")
    ap.add_argument("--to", default="FOURTEEN_MONTHS",
                    choices=["TWO_MONTHS", "FOURTEEN_MONTHS", "TWENTY_SIX_MONTHS", "THIRTY_EIGHT_MONTHS", "FIFTY_MONTHS"])
    ap.add_argument("--list", action="store_true", help="print retention for all known clientco properties and exit")
    ap.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    ap.add_argument("--key-file", default=os.environ.get("GA4_SA_KEY", DEFAULT_KEY))
    a = ap.parse_args()

    hdr = {"Authorization": f"Bearer {token(a.key_file)}"}

    if a.list:
        for pid, name in BRANDS.items():
            s = get_settings(hdr, pid)
            print(f"{name:<24} property {pid}  eventDataRetention={s.get('eventDataRetention')}  "
                  f"userDataRetention={s.get('userDataRetention')}")
        return 0

    if not a.property:
        ap.error("--property is required unless --list is used")

    before = get_settings(hdr, a.property)
    print("BEFORE:", json.dumps(before, sort_keys=True))

    if before.get("eventDataRetention") == a.to and not a.dry_run:
        print(f"No change needed: eventDataRetention already {a.to}")
        return 0
    if a.dry_run:
        print(f"DRY-RUN: would PATCH eventDataRetention {before.get('eventDataRetention')} -> {a.to}")
        return 0

    # PATCH only eventDataRetention; userDataRetention and resetUserDataOnNewActivity stay as-is.
    r = requests.patch(
        f"{BASE}/{a.property}/dataRetentionSettings",
        headers=hdr,
        params={"updateMask": "eventDataRetention"},
        json={"name": before["name"], "eventDataRetention": a.to},
        timeout=60,
    )
    print("PATCH: HTTP", r.status_code)
    if r.status_code != 200:
        print(r.text)
        return 1
    print("PATCH BODY:", json.dumps(r.json(), sort_keys=True))

    after = get_settings(hdr, a.property)
    print("READ-BACK:", json.dumps(after, sort_keys=True))
    ok = (after.get("eventDataRetention") == a.to
          and after.get("userDataRetention") == before.get("userDataRetention"))
    print(f"VERDICT: {'PASS' if ok else 'FAIL'} eventDataRetention={after.get('eventDataRetention')} "
          f"(was {before.get('eventDataRetention')}), userDataRetention={after.get('userDataRetention')}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

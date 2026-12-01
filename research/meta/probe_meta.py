#!/usr/bin/env python3
"""
Reproduce the Meta read-only audit.

Reads the system-user token from a file (never hardcoded, never committed).
Every call is a GET. Nothing is written.

Usage:
    python3 meta/probe_meta.py --token-file /path/to/fb2.txt --account 472018590688805

The token file may contain the token bare, or in `TOKEN=...` / `TOKEN: ...` form
(the latter is the format in the office handoff files).
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

V = "v26.0"
BASE = f"https://graph.facebook.com/{V}"


def load_token(path):
    raw = open(path).read()
    m = re.search(r"TOKEN\s*[=:]\s*(.+)", raw, re.S)
    if m:
        return m.group(1).strip()
    return raw.strip()


def graph(token, path):
    sep = "&" if "?" in path else "?"
    url = f"{BASE}/{path}{sep}access_token={urllib.parse.quote(token)}"
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--account", required=True)
    ap.add_argument("--version", default=V)
    args = ap.parse_args()

    token = load_token(args.token_file)

    # 1. token health
    code, data = graph(token, f"debug_token?input_token={urllib.parse.quote(token)}")
    d = data.get("data", {}) if code == 200 else {}
    print(f"token: valid={d.get('is_valid')} type={d.get('type')} expires_at={d.get('expires_at')} app={d.get('application')}")

    ad = f"act_{args.account}"

    # 2. lifetime spend
    code, data = graph(token, f"{ad}/insights?fields=spend&date_preset=maximum&level=account")
    if code == 200 and data.get("data"):
        print(f"lifetime spend: ${data['data'][0].get('spend', '0')}")
    else:
        print(f"lifetime spend: ERROR {code} {json.dumps(data)[:200]}")

    # 3. 3-year spend (monthly)
    tr = urllib.parse.quote('{"since":"2023-11-17","until":"2026-11-17"}')
    code, data = graph(token, f"{ad}/insights?fields=spend&time_range={tr}&time_increment=monthly&level=account")
    total = 0.0
    if code == 200:
        for row in data.get("data", []):
            total += float(row.get("spend", 0))
        print(f"3-year spend (Nov 2023→now): ${total:,.2f}")
    else:
        print(f"3-year spend: ERROR {code} {json.dumps(data)[:200]}")

    # 4. funnel (lifetime)
    code, data = graph(token, f"{ad}/insights?fields=actions&date_preset=maximum&level=account")
    if code == 200:
        funnel = {}
        for row in data.get("data", []):
            for a in row.get("actions", []):
                t = a.get("action_type", "")
                for ev in ("view_content", "add_to_cart", "initiate_checkout", "purchase", "lead"):
                    if ev in t:
                        funnel[ev] = funnel.get(ev, 0) + int(a.get("value", 0))
        print("funnel (lifetime):", json.dumps(funnel))
    else:
        print(f"funnel: ERROR {code} {json.dumps(data)[:200]}")

    # 5. audiences
    code, data = graph(token, f"{ad}/customaudiences?fields=name,subtype,approximate_count_lower_bound,approximate_count_upper_bound")
    if code == 200:
        for a in data.get("data", []):
            print(f"  audience: {a.get('name')!r} type={a.get('subtype')} size≈{a.get('approximate_count_lower_bound')}-{a.get('approximate_count_upper_bound')}")
    else:
        print(f"audiences: ERROR {code} {json.dumps(data)[:200]}")


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""READ-ONLY Google Ads API probe harness (DARPA research).

Never sends a mutate request. Only:
  * customers:listAccessibleCustomers
  * customers/{cid}/googleAds:searchStream   (SELECT only)
  * googleAdsFields:search                   (field catalog; no account access needed)

Writes raw evidence JSON into ./evidence/ and prints a compact summary.
Usage: python3 probe.py --key /tmp/key.json --customer REDACTED --version v26
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://googleads.googleapis.com"


def mint(scope="https://www.googleapis.com/auth/adwords", key_path="/tmp/key.json"):
    import jwt  # PyJWT + cryptography

    with open(key_path) as f:
        key = json.load(f)
    now = int(time.time())
    claims = {
        "iss": key["client_email"],
        "scope": scope,
        "aud": "https://oauth2.googleapis.com/token",
        "iat": now,
        "exp": now + 3600,
    }
    assertion = jwt.encode(claims, key["private_key"], algorithm="RS256")
    data = urllib.parse.urlencode(
        {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}
    ).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data)
    with urllib.request.urlopen(req) as r:
        return json.load(r)["access_token"]


def call(method, path, token, body=None, extra_headers=None):
    url = f"{BASE}/{path}"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    headers.update(extra_headers or {})
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw_prefix": raw[:400]}


def first_error(body):
    if isinstance(body, list) and body and "error" in body[0]:
        det = body[0]["error"].get("details", [{}])
        return det[0].get("errors", [{}])[0] if det else {}
    if isinstance(body, dict) and "error" in body:
        det = body["error"].get("details", [{}])
        return det[0].get("errors", [{}])[0] if det else {}
    return None


def field_names(token, version, where):
    names, page = [], None
    while True:
        body = {"query": f"SELECT name WHERE {where}", "pageSize": 10000}
        if page:
            body["pageToken"] = page
        status, resp = call("POST", f"{version}/googleAdsFields:search", token, body)
        if status != 200:
            return status, resp
        names += [r["name"] for r in resp.get("results", [])]
        page = resp.get("nextPageToken")
        if not page:
            return 200, names


QUERIES = {
    "campaign": "SELECT campaign.id, campaign.name, campaign.status, "
    "campaign.advertising_channel_type, campaign.bidding_strategy_type, "
    "campaign_budget.amount_micros FROM campaign",
    "ad_group": "SELECT ad_group.id, ad_group.name, ad_group.status, ad_group.type, "
    "ad_group.cpc_bid_micros FROM ad_group",
    "keyword": "SELECT ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type, "
    "ad_group_criterion.status, ad_group_criterion.cpc_bid_micros FROM ad_group_criterion "
    "WHERE ad_group_criterion.type = 'KEYWORD'",
    "conversion_action": "SELECT conversion_action.id, conversion_action.name, "
    "conversion_action.status, conversion_action.type, conversion_action.category, "
    "conversion_action.origin, conversion_action.value_settings.default_value FROM conversion_action",
    "customer": "SELECT customer.id, customer.descriptive_name, customer.currency_code, "
    "customer.time_zone, customer.manager, customer.test_account FROM customer",
    "customer_client": "SELECT customer_client.id, customer_client.descriptive_name, "
    "customer_client.manager, customer_client.level FROM customer_client",
    "metrics": "SELECT campaign.name, metrics.cost_micros, metrics.clicks, metrics.conversions, "
    "metrics.conversions_value FROM campaign WHERE segments.date DURING LAST_7_DAYS",
}

CATALOG = {
    "campaign": "name LIKE 'campaign.%'",
    "campaign_budget": "name LIKE 'campaign_budget.%'",
    "ad_group": "name LIKE 'ad_group.%'",
    "ad_group_criterion": "name LIKE 'ad_group_criterion.%'",
    "ad_group_ad": "name LIKE 'ad_group_ad.%'",
    "conversion_action": "name LIKE 'conversion_action.%'",
    "customer": "name LIKE 'customer.%'",
    "metrics": "name LIKE 'metrics.%'",
    "segments": "name LIKE 'segments.%'",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", default="/tmp/key.json")
    ap.add_argument("--customer", default="REDACTED")
    ap.add_argument("--version", default="v26")
    ap.add_argument("--evidence", default="evidence")
    a = ap.parse_args()
    os.makedirs(a.evidence, exist_ok=True)
    tok = mint(key_path=a.key)
    out = {}

    st, body = call("GET", f"{a.version}/customers:listAccessibleCustomers", tok)
    out["listAccessibleCustomers"] = {"http_status": st, "response": body}

    st, body = call(
        "POST", f"{a.version}/customers/{a.customer}/googleAds:searchStream", tok,
        {"query": "SELECT customer.id, customer.descriptive_name FROM customer"},
    )
    out["account_read"] = {"http_status": st, "error": first_error(body)}

    out["bogus_customer_control"] = {}
    for cid in ["1234567890", "9999999999"]:
        st, body = call(
            "POST", f"{a.version}/customers/{cid}/googleAds:searchStream", tok,
            {"query": "SELECT customer.id FROM customer"},
        )
        out["bogus_customer_control"][cid] = {"http_status": st, "error": first_error(body)}

    out["queries"] = {}
    for k, q in QUERIES.items():
        st, body = call(
            "POST", f"{a.version}/customers/{a.customer}/googleAds:searchStream", tok, {"query": q}
        )
        json.dump({"query": q, "http_status": st, "response": body},
                  open(f"{a.evidence}/query_{k}.json", "w"), indent=2)
        out["queries"][k] = {"http_status": st, "error": first_error(body)}

    out["versions"] = {}
    for v in ["v17", "v21", "v22", "v23", "v24", "v25", "v26", "v27"]:
        st, body = call(
            "POST", f"{v}/customers/{a.customer}/googleAds:searchStream", tok,
            {"query": "SELECT customer.id FROM customer"},
        )
        e = first_error(body) or {}
        out["versions"][v] = {"http_status": st, "error_code": e.get("errorCode")}

    out["catalog"] = {}
    for cat in ["RESOURCE", "ATTRIBUTE", "METRIC", "SEGMENT"]:
        st, names = field_names(tok, a.version, f"category = '{cat}'")
        out["catalog"][cat] = {"http_status": st,
                               "count": len(names) if isinstance(names, list) else None}

    out["catalog_fields"] = {}
    for k, where in CATALOG.items():
        st, names = field_names(tok, a.version, where)
        out["catalog_fields"][k] = names
        json.dump(names, open(f"{a.evidence}/fields_{k}.json", "w"), indent=2)

    json.dump(out, open(f"{a.evidence}/summary.json", "w"), indent=2)
    compact = dict(out)
    compact["catalog_fields"] = {k: (len(v) if isinstance(v, list) else v)
                                 for k, v in out["catalog_fields"].items()}
    print(json.dumps(compact, indent=2))


if __name__ == "__main__":
    main()

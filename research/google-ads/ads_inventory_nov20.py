#!/usr/bin/env python3
"""READ-ONLY Google Ads inventory harness for the 2026-11-20 SDD info-dump.

Only ever sends:
  * POST customers:listAccessibleCustomers (GET)
  * POST customers/{cid}/googleAds:searchStream  -- SELECT queries only
  * POST googleAdsFields:search                  -- schema catalog

Never calls any :mutate endpoint. Writes raw evidence JSON per query.
Usage: python3 ads_inventory.py --key /srv/nov18/creds/clientco-marketing-key.json \
        --customer REDACTED --version v26 --outdir /tmp/ads-evidence
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://googleads.googleapis.com"


def mint(key_path):
    import jwt
    with open(key_path) as f:
        key = json.load(f)
    now = int(time.time())
    claims = {
        "iss": key["client_email"],
        "scope": "https://www.googleapis.com/auth/adwords",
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


def call(method, path, token, body=None):
    req = urllib.request.Request(
        f"{BASE}/{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"_raw_prefix": raw[:600]}


def err(body):
    d = body if isinstance(body, dict) else (body[0] if body else {})
    if isinstance(d, dict) and "error" in d:
        det = d["error"].get("details", [{}])
        if det and isinstance(det[0], dict):
            errs = det[0].get("errors", [{}])
            if errs:
                return {"code": errs[0].get("errorCode"), "message": errs[0].get("message")}
        return {"message": d["error"].get("message")}
    return None


def run_query(token, version, cid, name, query, outdir):
    st, body = call("POST", f"{version}/customers/{cid}/googleAds:searchStream", token,
                    {"query": query})
    path = os.path.join(outdir, f"q_{name}.json")
    with open(path, "w") as f:
        json.dump({"query": query, "http_status": st, "response": body}, f, indent=2)
    rows = []
    if st == 200 and isinstance(body, list):
        for batch in body:
            rows.extend(batch.get("results", []))
    return st, rows, err(body)


def catalog(token, version, where, outdir=None, tag=None):
    names, page = [], None
    while True:
        b = {"query": f"SELECT name WHERE {where}", "pageSize": 10000}
        if page:
            b["pageToken"] = page
        st, resp = call("POST", f"{version}/googleAdsFields:search", token, b)
        if st != 200:
            return st, resp
        names += [r["name"] for r in resp.get("results", [])]
        page = resp.get("nextPageToken")
        if not page:
            break
    if outdir and tag:
        json.dump(names, open(os.path.join(outdir, f"fields_{tag}.json"), "w"), indent=2)
    return 200, names


QUERIES = {
    "customer": """SELECT customer.id, customer.descriptive_name, customer.currency_code,
        customer.time_zone, customer.manager, customer.test_account, customer.status,
        customer.auto_tagging_enabled,
        customer.conversion_tracking_setting.conversion_tracking_id,
        customer.conversion_tracking_setting.conversion_tracking_status,
        customer.remarketing_setting.google_global_site_tag,
        customer.tracking_url_template, customer.final_url_suffix,
        customer.optimization_score
        FROM customer""",

    "customer_client": """SELECT customer_client.id, customer_client.descriptive_name,
        customer_client.manager, customer_client.level, customer_client.currency_code,
        customer_client.time_zone, customer_client.status
        FROM customer_client""",

    "campaign": """SELECT campaign.id, campaign.name, campaign.status,
        campaign.serving_status, campaign.advertising_channel_type,
        campaign.advertising_channel_sub_type, campaign.bidding_strategy_type,
        campaign_budget.id, campaign_budget.name, campaign_budget.amount_micros,
        campaign_budget.delivery_method, campaign_budget.explicitly_shared,
        campaign_budget.reference_count, campaign_budget.period,
        campaign_budget.total_amount_micros,
        campaign.start_date_time, campaign.end_date_time
        FROM campaign""",

    "campaign_targets": """SELECT campaign.id, campaign.name, campaign.bidding_strategy_type,
        campaign.target_cpa.target_cpa_micros, campaign.target_roas.target_roas,
        campaign.maximize_conversions.target_cpa_micros,
        campaign.maximize_conversion_value.target_roas,
        campaign.manual_cpc.enhanced_cpc_enabled,
        campaign.target_spend.cpc_bid_ceiling_micros,
        campaign.percent_cpc.cpc_bid_ceiling_micros
        FROM campaign""",

    "campaign_budget": """SELECT campaign_budget.id, campaign_budget.name,
        campaign_budget.amount_micros, campaign_budget.delivery_method,
        campaign_budget.explicitly_shared, campaign_budget.reference_count,
        campaign_budget.period, campaign_budget.status, campaign_budget.type,
        campaign_budget.total_amount_micros, campaign_budget.has_recommended_budget
        FROM campaign_budget""",

    "bidding_strategy": """SELECT bidding_strategy.id, bidding_strategy.name,
        bidding_strategy.type, bidding_strategy.status,
        bidding_strategy.campaign_count
        FROM bidding_strategy""",

    "ad_group": """SELECT campaign.id, campaign.name, ad_group.id, ad_group.name,
        ad_group.status, ad_group.type, ad_group.cpc_bid_micros
        FROM ad_group""",

    "keyword": """SELECT campaign.id, campaign.name, ad_group.id, ad_group.name,
        ad_group_criterion.criterion_id, ad_group_criterion.keyword.text,
        ad_group_criterion.keyword.match_type, ad_group_criterion.status,
        ad_group_criterion.negative, ad_group_criterion.cpc_bid_micros,
        ad_group_criterion.effective_cpc_bid_micros,
        ad_group_criterion.quality_info.quality_score,
        ad_group_criterion.system_serving_status
        FROM ad_group_criterion
        WHERE ad_group_criterion.type = 'KEYWORD'""",

    "conversion_action": """SELECT conversion_action.id, conversion_action.name,
        conversion_action.status, conversion_action.type, conversion_action.category,
        conversion_action.origin, conversion_action.counting_type,
        conversion_action.value_settings.default_value,
        conversion_action.value_settings.default_currency_code,
        conversion_action.value_settings.always_use_default_value,
        conversion_action.click_through_lookback_window_days,
        conversion_action.view_through_lookback_window_days,
        conversion_action.primary_for_goal,
        conversion_action.include_in_conversions_metric,
        conversion_action.attribution_model_settings.attribution_model,
        conversion_action.google_analytics_4_settings.property_id,
        conversion_action.google_analytics_4_settings.property_name,
        conversion_action.google_analytics_4_settings.event_name,
        conversion_action.owner_customer
        FROM conversion_action""",

    "metrics_30d_campaign": """SELECT campaign.id, campaign.name, campaign.status,
        metrics.impressions, metrics.clicks, metrics.cost_micros,
        metrics.conversions, metrics.conversions_value,
        metrics.all_conversions, metrics.all_conversions_value,
        metrics.average_cpc, metrics.ctr, metrics.cost_per_conversion
        FROM campaign
        WHERE segments.date BETWEEN '2026-10-22' AND '2026-11-20'""",

    "metrics_30d_customer": """SELECT customer.id, customer.descriptive_name,
        metrics.impressions, metrics.clicks, metrics.cost_micros,
        metrics.conversions, metrics.conversions_value,
        metrics.all_conversions, metrics.all_conversions_value
        FROM customer
        WHERE segments.date BETWEEN '2026-10-22' AND '2026-11-20'""",

    "metrics_daily_campaign": """SELECT campaign.id, campaign.name, segments.date,
        metrics.cost_micros, metrics.clicks, metrics.impressions, metrics.conversions
        FROM campaign
        WHERE segments.date BETWEEN '2026-10-22' AND '2026-11-20'""",

    "metrics_30d_convaction": """SELECT campaign.id, campaign.name,
        segments.conversion_action, segments.conversion_action_name,
        segments.conversion_action_category,
        metrics.all_conversions, metrics.all_conversions_value, metrics.conversions
        FROM campaign
        WHERE segments.date BETWEEN '2026-10-22' AND '2026-11-20'""",

    "campaign_criterion": """SELECT campaign.id, campaign.name, campaign_criterion.type,
        campaign_criterion.negative, campaign_criterion.status
        FROM campaign_criterion""",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", default="/srv/nov18/creds/clientco-marketing-key.json")
    ap.add_argument("--customer", default="REDACTED")
    ap.add_argument("--version", default="v26")
    ap.add_argument("--outdir", default="/tmp/ads-evidence")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    tok = mint(a.key)

    st, body = call("GET", f"{a.version}/customers:listAccessibleCustomers", tok)
    json.dump({"http_status": st, "response": body},
              open(os.path.join(a.outdir, "q_listAccessibleCustomers.json"), "w"), indent=2)
    print(f"listAccessibleCustomers http={st} {json.dumps(body)[:200]}")

    # schema catalog first (account-independent; tells us which fields really exist)
    for tag, where in {
        "campaign_criterion": "name LIKE 'campaign_criterion.%'",
        "ad_group_criterion": "name LIKE 'ad_group_criterion.%'",
        "personal": "name LIKE '%personal%'",
        "campaign": "name LIKE 'campaign.%'",
    }.items():
        s, names = catalog(tok, a.version, where, a.outdir, tag)
        print(f"catalog {tag}: http={s} count={len(names) if isinstance(names, list) else names}")

    only = set(a.only.split(",")) if a.only else None
    for name, q in QUERIES.items():
        if only and name not in only:
            continue
        st, rows, e = run_query(tok, a.version, a.customer, name, q, a.outdir)
        print(f"QUERY {name}: http={st} rows={len(rows)} err={json.dumps(e) if e else 'none'}")


if __name__ == "__main__":
    main()

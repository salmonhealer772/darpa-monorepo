#!/usr/bin/env python3
"""READ-ONLY Google Ads second-pass queries (enabled-campaign targeting, keywords,
YTD conversion-action metrics, change history). SELECT-only; no mutate anywhere."""
import argparse, json, os, time, urllib.error, urllib.parse, urllib.request

BASE = "https://googleads.googleapis.com"


def mint(key_path):
    import jwt
    key = json.load(open(key_path))
    now = int(time.time())
    claims = {"iss": key["client_email"], "scope": "https://www.googleapis.com/auth/adwords",
              "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600}
    assertion = jwt.encode(claims, key["private_key"], algorithm="RS256")
    data = urllib.parse.urlencode(
        {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data)
    return json.load(urllib.request.urlopen(req))["access_token"]


def run(token, version, cid, name, query, outdir):
    req = urllib.request.Request(
        f"{BASE}/{version}/customers/{cid}/googleAds:searchStream",
        data=json.dumps({"query": query}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST")
    try:
        st, body = 200, json.loads(urllib.request.urlopen(req).read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            st, body = e.code, json.loads(raw)
        except json.JSONDecodeError:
            st, body = e.code, {"_raw": raw[:400]}
    rows = []
    if st == 200:
        for b in body:
            rows.extend(b.get("results", []))
    json.dump({"query": query, "http_status": st, "response": body},
              open(os.path.join(outdir, f"q_{name}.json"), "w"), indent=2)
    msg = ""
    if st != 200:
        try:
            msg = body[0]["error"]["details"][0]["errors"][0].get("message", "")[:200]
        except Exception:
            msg = json.dumps(body)[:200]
    print(f"QUERY {name}: http={st} rows={len(rows)} {msg}")


Q = {
 "crit_enabled": """SELECT campaign.id, campaign.name, campaign_criterion.type,
    campaign_criterion.negative, campaign_criterion.status,
    campaign_criterion.location.geo_target_constant,
    campaign_criterion.language.language_constant,
    campaign_criterion.device.type,
    campaign_criterion.user_interest.user_interest_category,
    campaign_criterion.user_list.user_list,
    campaign_criterion.proximity.radius, campaign_criterion.proximity.radius_units,
    campaign_criterion.proximity.address.city_name,
    campaign_criterion.ad_schedule.day_of_week,
    campaign_criterion.ad_schedule.start_hour, campaign_criterion.ad_schedule.end_hour,
    campaign_criterion.negative
    FROM campaign_criterion
    WHERE campaign.status = 'ENABLED'""",

 "kw_enabled": """SELECT campaign.id, campaign.name, ad_group.id, ad_group.name,
    ad_group.status, ad_group.cpc_bid_micros,
    ad_group_criterion.criterion_id, ad_group_criterion.keyword.text,
    ad_group_criterion.keyword.match_type, ad_group_criterion.status,
    ad_group_criterion.cpc_bid_micros, ad_group_criterion.effective_cpc_bid_micros,
    ad_group_criterion.quality_info.quality_score
    FROM ad_group_criterion
    WHERE campaign.status = 'ENABLED' AND ad_group_criterion.type = 'KEYWORD'""",

 "ad_group_enabled": """SELECT campaign.id, campaign.name, ad_group.id, ad_group.name,
    ad_group.status, ad_group.type, ad_group.cpc_bid_micros,
    ad_group.target_cpa_micros, ad_group.target_roas
    FROM ad_group
    WHERE campaign.status = 'ENABLED'""",

 "ad_group_ad_enabled": """SELECT campaign.id, campaign.name, ad_group.id, ad_group.name,
    ad_group_ad.ad.id, ad_group_ad.status, ad_group_ad.ad.type
    FROM ad_group_ad
    WHERE campaign.status = 'ENABLED'""",

 "metrics_ytd_convaction": """SELECT campaign.name, segments.conversion_action,
    segments.conversion_action_name, segments.conversion_action_category,
    metrics.all_conversions, metrics.all_conversions_value, metrics.conversions
    FROM campaign
    WHERE segments.date BETWEEN '2026-01-01' AND '2026-11-20'""",

 "metrics_ytd_campaign": """SELECT campaign.id, campaign.name, campaign.status,
    metrics.cost_micros, metrics.clicks, metrics.impressions, metrics.conversions,
    metrics.all_conversions
    FROM campaign
    WHERE segments.date BETWEEN '2026-01-01' AND '2026-11-20'""",

 "change_event_365": """SELECT change_event.change_date_time,
    change_event.change_resource_type, change_event.resource_change_operation,
    change_event.client_type, change_event.user_email, change_event.changed_fields,
    change_event.campaign
    FROM change_event
    WHERE change_event.change_date_time BETWEEN '2026-10-22 00:00:00' AND '2026-11-20 23:59:59'
    ORDER BY change_event.change_date_time DESC
    LIMIT 500""",
}

ap = argparse.ArgumentParser()
ap.add_argument("--key", default="/srv/nov18/creds/clientco-marketing-key.json")
ap.add_argument("--customer", default="REDACTED")
ap.add_argument("--version", default="v26")
ap.add_argument("--outdir", default="/root/darpa-research/google-ads/evidence-nov20")
ap.add_argument("--only", default="")
a = ap.parse_args()
os.makedirs(a.outdir, exist_ok=True)
tok = mint(a.key)
only = set(a.only.split(",")) if a.only else None
for n, q in Q.items():
    if only and n not in only:
        continue
    run(tok, a.version, a.customer, n, q, a.outdir)

#!/usr/bin/env python3
"""READ-ONLY Google Ads fourth pass: campaign settings, geo names, bid modifiers.
SELECT-only; no mutate anywhere."""
import argparse, json, os, time, urllib.error, urllib.parse, urllib.request
BASE = "https://googleads.googleapis.com"


def mint(key_path):
    import jwt
    key = json.load(open(key_path)); now = int(time.time())
    c = {"iss": key["client_email"], "scope": "https://www.googleapis.com/auth/adwords",
         "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600}
    a = jwt.encode(c, key["private_key"], algorithm="RS256")
    data = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": a}).encode()
    return json.load(urllib.request.urlopen(urllib.request.Request(
        "https://oauth2.googleapis.com/token", data=data)))["access_token"]


def run(tok, ver, cid, name, q, outdir):
    req = urllib.request.Request(f"{BASE}/{ver}/customers/{cid}/googleAds:searchStream",
        data=json.dumps({"query": q}).encode(),
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}, method="POST")
    try:
        st, body = 200, json.loads(urllib.request.urlopen(req).read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            st, body = e.code, json.loads(raw)
        except json.JSONDecodeError:
            st, body = e.code, {"_raw": raw[:400]}
    rows = [r for b in body for r in b.get("results", [])] if st == 200 else []
    json.dump({"query": q, "http_status": st, "response": body},
              open(os.path.join(outdir, f"q_{name}.json"), "w"), indent=2)
    msg = ""
    if st != 200:
        try:
            msg = body[0]["error"]["details"][0]["errors"][0].get("message", "")[:160]
        except Exception:
            msg = json.dumps(body)[:160]
    print(f"QUERY {name}: http={st} rows={len(rows)} {msg}")


GEO = "1013962,1014248,1014332,9041427,9057157,9057159,9057173,21137,9057137,1013655,1013822,1014255,9052192,9052467,1014091,9057133,9057150,9057153,2840"
Q = {
 "campaign_settings": """SELECT campaign.id, campaign.name, campaign.status,
    campaign.advertising_channel_type,
    campaign.network_settings.target_google_search,
    campaign.network_settings.target_search_network,
    campaign.network_settings.target_content_network,
    campaign.network_settings.target_partner_search_network,
    campaign.network_settings.target_youtube,
    campaign.geo_target_type_setting.positive_geo_target_type,
    campaign.geo_target_type_setting.negative_geo_target_type,
    campaign.ai_max_setting.enable_ai_max,
    campaign.brand_guidelines_enabled,
    campaign.view_through_conversion_optimization_enabled,
    campaign.optimization_score,
    campaign.ad_serving_optimization_status
    FROM campaign
    WHERE campaign.status = 'ENABLED'""",

 "geo_names": f"""SELECT geo_target_constant.id, geo_target_constant.name,
    geo_target_constant.canonical_name, geo_target_constant.target_type,
    geo_target_constant.country_code, geo_target_constant.status
    FROM geo_target_constant
    WHERE geo_target_constant.id IN ({GEO})""",

 "bid_modifiers": """SELECT campaign.name, campaign_criterion.type,
    campaign_criterion.bid_modifier, campaign_criterion.device.type,
    campaign_criterion.ad_schedule.day_of_week,
    campaign_criterion.ad_schedule.start_hour,
    campaign_criterion.ad_schedule.end_hour
    FROM campaign_criterion
    WHERE campaign.status = 'ENABLED' AND campaign_criterion.type IN ('DEVICE', 'AD_SCHEDULE')""",
}

ap = argparse.ArgumentParser()
ap.add_argument("--key", default="/srv/nov18/creds/clientco-marketing-key.json")
ap.add_argument("--customer", default="REDACTED")
ap.add_argument("--version", default="v26")
ap.add_argument("--outdir", default="/root/darpa-research/google-ads/evidence-nov20")
a = ap.parse_args()
tok = mint(a.key)
os.makedirs(a.outdir, exist_ok=True)
for n, q in Q.items():
    run(tok, a.version, a.customer, n, q, a.outdir)

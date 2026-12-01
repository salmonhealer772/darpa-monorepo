#!/usr/bin/env python3
"""Read-only probe #4: targeting vocabulary, budget floors, edge cases. GET only."""
import json, os, urllib.parse, urllib.request, urllib.error

V = "v26.0"
BASE = "https://graph.facebook.com/" + V
ACT = "act_REDACTED"
RAW = "/root/darpa-research/meta/v2/raw"
TOK = open("/root/darpa-research/meta/v2/.tok").read().strip()


def get(path, params=None, name=None, host=None):
    p = dict(params or {})
    p["access_token"] = TOK
    base = host or BASE
    url = "%s/%s?%s" % (base, path, urllib.parse.urlencode(p))
    try:
        with urllib.request.urlopen(url, timeout=90) as r:
            code, body = r.status, json.load(r)
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            body = json.loads(e.read().decode())
        except Exception:
            body = {"raw": "unparsable"}
    except Exception as e:
        code, body = -1, {"error": {"message": repr(e)}}
    if name:
        open(RAW + "/" + name + ".json", "w").write(json.dumps(
            {"path": path, "params": {k: v for k, v in p.items() if k != "access_token"},
             "http": code, "body": body}, indent=1))
    return code, body


def show(label, code, body, n=3):
    if code != 200:
        e = (body or {}).get("error", {}) or {}
        print("[%s] HTTP %s ERR %s/%s %s" % (label, code, e.get("code"),
              e.get("error_subcode"), str(e.get("message", ""))[:180]))
        return
    rows = (body or {}).get("data", [])
    print("[%s] HTTP 200 rows=%d" % (label, len(rows)))
    for r in rows[:n]:
        print("   " + json.dumps(r)[:260])


# 1 USD budget floor
code, body = get(ACT + "/minimum_budgets", {"fields": "currency,min_daily_budget_imp,"
                  "min_daily_budget_high_freq,min_daily_budget_low_freq,min_daily_budget_video_views"},
                  "minimum_budgets")
if code == 200:
    usd = [r for r in body.get("data", []) if r.get("currency") == "USD"]
    print("[minimum_budgets USD] %s" % json.dumps(usd))

# 2 reach estimate with a clean minimal spec
spec = {"geo_locations": {"cities": [{"key": "2421897", "radius": 25, "distance_unit": "mile"}]},
        "age_min": 21, "age_max": 65}
code, body = get(ACT + "/reachestimate", {"targeting_spec": json.dumps(spec),
                  "optimization_goal": "IMPRESSIONS"}, "reachestimate2")
print("[reachestimate clean] HTTP %s keys=%s" % (code, sorted((body or {}).keys())))
print("   body=%s" % json.dumps(body)[:500])

# 3 the pixel named in the prior audit
code, body = get("REDACTED", {"fields": "id,name,last_fired_time,is_created_by_business,"
                  "owner_ad_account,owner_business,creation_time"}, "pixel_7708")
print("[pixel REDACTED] HTTP %s %s" % (code, json.dumps(body)[:400]))

# 4 pixel custom conversions error detail
code, body = get("REDACTED/customconversions", {"fields": "id,name"}, "pixel_cc")
print("[pixel/customconversions minimal] HTTP %s %s" % (code, json.dumps(body)[:300]))

# 5 full readable field set on one campaign
CF = ("id,name,status,effective_status,configured_status,objective,buying_type,daily_budget,"
      "lifetime_budget,budget_remaining,spend_cap,bid_strategy,start_time,stop_time,"
      "special_ad_categories,source_campaign_id,topline_id,is_skadnetwork_attribution,"
      "can_use_spend_cap,can_create_brand_lift_study,issues_info,recommendations,"
      "pacing_type,created_time,updated_time,account_id,adsets{id}")
code, body = get("120249983938280242", {"fields": CF}, "campaign_full")
print("[campaign full] HTTP %s keys=%s" % (code, sorted((body or {}).keys())))
if code == 200:
    slim = {k: v for k, v in body.items() if k != "adsets"}
    print("   %s" % json.dumps(slim)[:1200])
    print("   adsets_n=%d" % len((body.get("adsets") or {}).get("data", [])))

# 6 targeting vocabulary in use across all ad sets
code, body = get(ACT + "/adsets", {"fields": "id,name,targeting", "limit": "200"}, "adsets_targeting")
if code == 200:
    rows = body.get("data", [])
    print("[adsets targeting] HTTP 200 n=%d" % len(rows))
    keys = {}
    feats = {"excluded_custom_audiences": 0, "custom_audiences": 0, "flexible_spec": 0,
             "exclusions": 0, "geo_locations": 0, "publisher_platforms": 0, "genders": 0,
             "locales": 0, "user_os": 0, "targeting_automation": 0, "brand_safety_content_filter_levels": 0,
             "device_platforms": 0, "connections": 0, "excluded_geo_locations": 0,
             "work_positions": 0, "work_employers": 0, "education_statuses": 0, "income": 0}
    for r in rows:
        tg = r.get("targeting") or {}
        for k in tg:
            keys[k] = keys.get(k, 0) + 1
        for f in feats:
            if tg.get(f):
                feats[f] += 1
    print("   keys_present=%s" % json.dumps(keys))
    print("   feature_usage=%s" % json.dumps(feats))
    for r in rows[:1]:
        print("   sample_adset=%s" % r.get("id"))

# 7 one custom audience's rule (readable?)
code, body = get("120252153095170242", {"fields": "id,name,subtype,rule,data_source,"
                  "customer_file_source,retention_days,delivery_status,operation_status,"
                  "time_created,time_updated,sharing_status,is_value_based,lookalike_spec"}, "audience_one")
print("[audience rule] HTTP %s %s" % (code, json.dumps(body)[:700]))

# 8 geo / interest / behaviour search vocabulary (needed to BUILD targeting)
code, body = get("search", {"type": "adgeolocation", "q": "clientco",
                  "location_types": json.dumps(["city", "region"])}, "search_geo")
show("search adgeolocation", code, body, 3)
code, body = get("search", {"type": "adinterest", "q": "kayaking"}, "search_interest")
show("search adinterest", code, body, 2)
code, body = get("search", {"type": "adTargetingCategory", "class": "interests", "limit": "5"}, "search_cat")
show("search adTargetingCategory", code, body, 2)
code, body = get("search", {"type": "adlocale", "q": "en"}, "search_locale")
show("search adlocale", code, body, 2)

# 9 ad-level insights (granularity for ingest) + campaign-level
code, body = get(ACT + "/insights", {"fields": "spend,impressions,clicks,actions", "level": "ad",
                  "date_preset": "last_90d", "limit": "3"}, "insights_ad_level")
if code == 200:
    rows = body.get("data", [])
    print("[insights level=ad] HTTP 200 rows=%d keys=%s" % (len(rows), sorted(rows[0].keys()) if rows else []))
    print("   sample=%s" % json.dumps({k: rows[0].get(k) for k in ("ad_id", "campaign_name", "spend")})[:200] if rows else "none")

# 10 ad set schedules / dayparting support on the account (any adset with adset_schedule)
code, body = get(ACT + "/adsets", {"fields": "id,name,adset_schedule,frequency_control_specs,"
                  "is_dynamic_creative,destination_type,promoted_object", "limit": "200"}, "adsets_sched")
if code == 200:
    rows = body.get("data", [])
    sched = [r for r in rows if r.get("adset_schedule")]
    freq = [r for r in rows if r.get("frequency_control_specs")]
    promo = [r for r in rows if r.get("promoted_object")]
    print("[adsets sched] n=%d with_adset_schedule=%d with_frequency_control=%d with_promoted_object=%d"
          % (len(rows), len(sched), len(freq), len(promo)))
    if promo:
        print("   promoted_object_sample=%s" % json.dumps(promo[0].get("promoted_object")))

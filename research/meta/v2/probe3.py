#!/usr/bin/env python3
"""Read-only probe #3: deep field-level reads. GET only. Never prints token."""
import json, os, urllib.parse, urllib.request, urllib.error

V = "v26.0"
BASE = "https://graph.facebook.com/" + V
ACT = "act_REDACTED"
RAW = "/root/darpa-research/meta/v2/raw"
os.makedirs(RAW, exist_ok=True)
TOK = open("/root/darpa-research/meta/v2/.tok").read().strip()
print("[acct] %s" % ACT)


def get(path, params=None, name=None):
    p = dict(params or {})
    p["access_token"] = TOK
    url = "%s/%s?%s" % (BASE, path, urllib.parse.urlencode(p))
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
        with open(RAW + "/" + name + ".json", "w") as f:
            json.dump({"path": path, "params": {k: v for k, v in p.items() if k != "access_token"},
                       "http": code, "body": body}, f, indent=1)
    return code, body


def err(label, code, body):
    e = (body or {}).get("error", {}) or {}
    print("[%s] HTTP %s ERROR %s/%s %s" % (label, code, e.get("code"), e.get("error_subcode"),
          str(e.get("message", ""))[:200]))


def page_all(path, params, cap=10):
    out, code, nxt = [], None, True
    url = None
    while nxt and len(out) < 5000:
        if url is None:
            code, body = get(path, params)
            if code != 200:
                return code, out, body
        else:
            try:
                with urllib.request.urlopen(url, timeout=90) as r:
                    body = json.load(r)
            except Exception as e:
                return -1, out, {"error": {"message": repr(e)}}
        out.extend(body.get("data", []) or [])
        url = (body.get("paging") or {}).get("next")
        nxt = bool(url)
    return 200, out, None


# --- A. custom audiences (reduced fields; the 500 was a payload-size problem)
UF = ("id,name,subtype,approximate_count_lower_bound,approximate_count_upper_bound,"
      "delivery_status,operation_status,retention_days,time_updated")
code, auds, b = page_all(ACT + "/customaudiences", {"fields": UF, "limit": "50"})
print("[customaudiences] HTTP %s n=%d" % (code, len(auds) if code == 200 else -1))
if code != 200:
    err("customaudiences", code, b)
else:
    for a in auds:
        print("   %s | %s | %s | %s-%s | ret=%s | op=%s" % (
            a.get("id"), a.get("name"), a.get("subtype"),
            a.get("approximate_count_lower_bound"), a.get("approximate_count_upper_bound"),
            a.get("retention_days"), a.get("operation_status")))

# --- B. full ad count by status
code, ads, b = page_all(ACT + "/ads", {"fields": "id,name,status,effective_status,adset_id", "limit": "200"})
print("[ads] HTTP %s total=%d" % (code, len(ads) if code == 200 else -1))
if code == 200:
    st = {}
    for a in ads:
        st[a.get("effective_status")] = st.get(a.get("effective_status"), 0) + 1
    print("   by_effective_status=%s" % json.dumps(st))

# --- C. adset count by status + CBO/ABO split
code, adsets, b = page_all(ACT + "/adsets", {"fields": "id,name,status,effective_status,campaign_id,"
      "daily_budget,lifetime_budget,bid_strategy,optimization_goal,billing_event,bid_amount", "limit": "200"})
print("[adsets] HTTP %s total=%d" % (code, len(adsets) if code == 200 else -1))
if code == 200:
    st = {}
    withbud = 0
    bidstrat = {}
    opt = {}
    for a in adsets:
        st[a.get("effective_status")] = st.get(a.get("effective_status"), 0) + 1
        if a.get("daily_budget") or a.get("lifetime_budget"):
            withbud += 1
        bidstrat[a.get("bid_strategy")] = bidstrat.get(a.get("bid_strategy"), 0) + 1
        opt[a.get("optimization_goal")] = opt.get(a.get("optimization_goal"), 0) + 1
    print("   by_effective_status=%s" % json.dumps(st))
    print("   adsets_with_own_budget=%d / %d" % (withbud, len(adsets)))
    print("   bid_strategy=%s" % json.dumps(bidstrat))
    print("   optimization_goal=%s" % json.dumps(opt))
    withbid = len([a for a in adsets if a.get("bid_amount")])
    print("   adsets_with_bid_amount=%d" % withbid)

# --- D. full targeting JSON for the newest wine ad set
TID = "120254411167240242"
code, body = get(TID, {"fields": "id,name,status,daily_budget,lifetime_budget,bid_strategy,billing_event,"
      "optimization_goal,bid_amount,bid_constraints,start_time,end_time,adset_schedule,"
      "frequency_control_specs,attribution_spec,destination_type,promoted_object,pacing_type,"
      "targeting,is_dynamic_creative,effective_status,configured_status,"
      "multi_optimization_goal_weight"}, "adset_targeting")
if code == 200:
    tg = body.get("targeting", {}) or {}
    print("[adset %s] HTTP 200 keys=%s" % (TID, sorted(body.keys())))
    print("   targeting_keys=%s" % sorted(tg.keys()))
    print("   targeting_key_sample=%s" % json.dumps({k: tg.get(k) for k in
          ["geo_locations", "age_min", "age_max", "genders", "publisher_platforms",
           "facebook_positions", "instagram_positions", "device_platforms",
           "custom_audiences", "excluded_custom_audiences", "flexible_spec",
           "exclusions", "targeting_automation", "brand_safety_content_filter_levels",
           "user_os", "locales", "interests"]})[:2600])
    print("   budget/bid: daily=%s lifetime=%s strategy=%s bid_amount=%s constraints=%s"
          % (body.get("daily_budget"), body.get("lifetime_budget"), body.get("bid_strategy"),
             body.get("bid_amount"), json.dumps(body.get("bid_constraints"))[:200]))
    print("   schedule: start=%s end=%s adset_schedule=%s freq=%s attribution=%s"
          % (body.get("start_time"), body.get("end_time"), json.dumps(body.get("adset_schedule")),
             json.dumps(body.get("frequency_control_specs"))[:200],
             json.dumps(body.get("attribution_spec"))))
    print("   promoted_object=%s pacing=%s" % (json.dumps(body.get("promoted_object")),
                                               json.dumps(body.get("pacing_type"))))
    open(RAW + "/targeting_spec_full.json", "w").write(json.dumps(tg, indent=1))
else:
    err("adset_targeting", code, body)

# --- E. targetingsentencelines (human-readable targeting, read edge)
code, body = get(TID + "/targetingsentencelines", {}, "targetingsentencelines")
if code == 200:
    print("[targetingsentencelines] HTTP 200 n=%d" % len(body.get("data", [])))
    for row in body.get("data", [])[:14]:
        print("   %s: %s" % (row.get("content"), str(row.get("targetingsentencelines"))[:160]))
else:
    err("targetingsentencelines", code, body)

# --- F. reach estimate (GET, non-mutating) using that ad set's spec
if os.path.exists(RAW + "/targeting_spec_full.json"):
    spec = open(RAW + "/targeting_spec_full.json").read().strip()
    code, body = get(ACT + "/reachestimate", {"targeting_spec": spec,
                      "optimization_goal": "LANDING_PAGE_VIEWS"}, "reachestimate")
    if code == 200:
        print("[reachestimate] HTTP 200 users_lower=%s users_upper=%s estimate_ready=%s"
              % (body.get("users_lower_bound"), body.get("users_upper_bound"), body.get("estimate_ready")))
        open(RAW + "/reachestimate_body.json", "w").write(json.dumps(body, indent=1))
    else:
        err("reachestimate", code, body)

# --- G. delivery estimate
code, body = get(ACT + "/delivery_estimate", {"optimization_goal": "OFFSITE_CONVERSIONS",
                  "targeting_spec": json.dumps({"geo_locations": {"countries": ["US"]}}),
                  "daily_budget": "10000"}, "delivery_estimate")
if code == 200:
    rows = body.get("data", [])
    print("[delivery_estimate] HTTP 200 rows=%d sample=%s" % (len(rows), json.dumps(rows[:1])[:320]))
else:
    err("delivery_estimate", code, body)

# --- H. minimum budgets (what the account is allowed to spend per day)
code, body = get("act_REDACTED/minimum_budgets",
                 {"fields": "currency,min_daily_budget_imp,min_daily_budget_high_freq,"
                            "min_daily_budget_low_freq,min_daily_budget_video_views"}, "minimum_budgets")
print("[minimum_budgets] HTTP %s %s" % (code, json.dumps((body or {}).get("data", body))[:400]))

# --- I. business-level pixels (README's REDACTED lives here?)
code, body = get("897625827089532/adspixels", {"fields": "id,name,code,last_fired_time,"
                  "is_created_by_business,owner_ad_account,owner_business", "limit": "50"}, "biz_adspixels")
print("[business/adspixels] HTTP %s n=%d" % (code, len((body or {}).get("data", []))))
if code == 200:
    for p in body.get("data", []):
        print("   %s | %s | last_fired=%s | owner_acct=%s | by_business=%s" % (
            p.get("id"), p.get("name"), p.get("last_fired_time"),
            json.dumps(p.get("owner_ad_account"))[:60], p.get("is_created_by_business")))

# --- J. custom conversions on the pixel + on the account (fuller read)
code, body = get("REDACTED/customconversions", {"fields": "id,name,event_source_type,"
                  "custom_event_type,status,rule,default_conversion_value", "limit": "50"}, "pixel_customconversions")
print("[pixel/customconversions] HTTP %s n=%d" % (code, len((body or {}).get("data", []))))
if code == 200:
    for c in body.get("data", []):
        print("   %s | %s | type=%s src=%s value=%s | rule=%s" % (
            c.get("id"), c.get("name"), c.get("custom_event_type"), c.get("event_source_type"),
            c.get("default_conversion_value"), json.dumps(c.get("rule"))[:120]))

# --- K. ad creatives count (creative write surface)
code, creatives, b = page_all(ACT + "/adcreatives", {"fields": "id,name,object_type,status", "limit": "200"})
print("[adcreatives] HTTP %s total=%d" % (code, len(creatives) if code == 200 else -1))

# --- L. change history (proves we can read mutations made in the GUI)
code, body = get(ACT + "/activities", {"fields": "event_type,event_time,object_id,object_type,"
                  "actor_name,actor_id,extra_data,translated_event_type", "limit": "25"}, "activities")
if code == 200:
    print("[activities] HTTP 200 n=%d" % len(body.get("data", [])))
    for a in body.get("data", [])[:12]:
        print("   %s | %s | %s | actor=%s | %s" % (a.get("event_time"), a.get("translated_event_type"),
              a.get("object_type"), a.get("actor_name"), str(a.get("extra_data"))[:80]))
else:
    err("activities", code, body)

# --- M. who holds MANAGE on the account (the real write gate)
code, body = get(ACT + "/assigned_users", {"fields": "id,name,tasks,business{id,name}",
                  "business": "897625827089532", "limit": "100"}, "assigned_users_biz")
if code == 200:
    print("[assigned_users] HTTP 200 n=%d" % len(body.get("data", [])))
    for u in body.get("data", []):
        print("   %s | %s | tasks=%s" % (u.get("id"), u.get("name"), json.dumps(u.get("tasks"))))
else:
    err("assigned_users", code, body)

# --- N. demographic + placement breakdowns (audience reporting read depth)
code, body = get(ACT + "/insights", {"fields": "spend,impressions,clicks", "level": "account",
                  "date_preset": "maximum", "breakdowns": "age,gender", "limit": "50"}, "insights_age_gender")
if code == 200:
    rows = body.get("data", [])
    print("[insights breakdowns=age,gender] HTTP 200 rows=%d" % len(rows))
    tot = {}
    for r in rows:
        k = "%s/%s" % (r.get("age"), r.get("gender"))
        tot[k] = round(tot.get(k, 0) + float(r.get("spend", 0) or 0), 2)
    for k in sorted(tot)[:12]:
        print("   %s spend=$%s" % (k, tot[k]))
else:
    err("insights_age_gender", code, body)

code, body = get(ACT + "/insights", {"fields": "spend,impressions", "level": "account",
                  "date_preset": "maximum", "breakdowns": "publisher_platform,platform_position",
                  "limit": "50"}, "insights_placement")
if code == 200:
    rows = body.get("data", [])
    print("[insights breakdowns=placement] HTTP 200 rows=%d" % len(rows))
    tot = {}
    for r in rows:
        k = "%s/%s" % (r.get("publisher_platform"), r.get("platform_position"))
        tot[k] = round(tot.get(k, 0) + float(r.get("spend", 0) or 0), 2)
    for k in sorted(tot, key=lambda x: -tot[x])[:10]:
        print("   %s spend=$%s" % (k, tot[k]))
else:
    err("insights_placement", code, body)

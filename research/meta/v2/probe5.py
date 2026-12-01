#!/usr/bin/env python3
"""Read-only probe #5: pixel ownership, creative assets, ad health. GET only."""
import json, urllib.parse, urllib.request, urllib.error

V = "v26.0"
BASE = "https://graph.facebook.com/" + V
ACT = "act_REDACTED"
RAW = "/root/darpa-research/meta/v2/raw"
TOK = open("/root/darpa-research/meta/v2/.tok").read().strip()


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
        open(RAW + "/" + name + ".json", "w").write(json.dumps(
            {"path": path, "params": {k: v for k, v in p.items() if k != "access_token"},
             "http": code, "body": body}, indent=1))
    return code, body


def brief(label, code, body):
    if code != 200:
        e = (body or {}).get("error", {}) or {}
        print("[%s] HTTP %s ERR %s %s" % (label, code, e.get("code"), str(e.get("message", ""))[:170]))
    else:
        print("[%s] HTTP 200 %s" % (label, json.dumps(body)[:600]))


# 1 the second active account and its pixels (candidate owner of pixel REDACTED)
brief("acct REDACTED", *get("act_REDACTED", {"fields": "id,name,account_status,currency,"
      "business,amount_spent,created_time"}, "acct_REDACTED"))
code, body = get("act_REDACTED/adspixels", {"fields": "id,name,last_fired_time,owner_ad_account,"
                  "is_created_by_business"}, "pixels_REDACTED")
print("[act_REDACTED/adspixels] HTTP %s n=%d" % (code, len((body or {}).get("data", []))))
for p in (body or {}).get("data", []):
    print("   %s | %s | last_fired=%s" % (p.get("id"), p.get("name"), p.get("last_fired_time")))

# 2 the pixel we CAN see, in detail + its stats edge
brief("pixel REDACTED", *get("REDACTED", {"fields": "id,name,last_fired_time,"
      "creation_time,is_created_by_business,owner_ad_account,owner_business,data_use_setting,"
      "first_party_cookie_status,automatic_matching_fields,enable_automatic_matching"}, "pixel_detail"))
code, body = get("REDACTED/stats", {"aggregation": "event", "start_time": "2026-11-01"}, "pixel_stats")
print("[pixel/stats] HTTP %s %s" % (code, json.dumps(body)[:500]))

# 3 ad-level health issues (one ad is WITH_ISSUES)
code, body = get(ACT + "/ads", {"fields": "id,name,effective_status,issues_info,adset_id", "limit": "200"}, "ads_issues")
if code == 200:
    bad = [a for a in body.get("data", []) if a.get("issues_info")]
    print("[ads issues] n=%d with_issues=%d" % (len(body.get("data", [])), len(bad)))
    for a in bad[:3]:
        print("   %s | %s | %s" % (a.get("id"), a.get("name"), json.dumps(a.get("issues_info"))[:400]))

# 4 creative assets
for edge, nm in (("adimages", "adimages"), ("advideos", "advideos")):
    code, body = get(ACT + "/" + edge, {"fields": "id" if edge == "advideos" else "hash,name",
                      "limit": "100"}, nm)
    n = len((body or {}).get("data", [])) if code == 200 else -1
    print("[%s] HTTP %s n=%s" % (edge, code, n))

# 5 a creative in full (the write surface for creatives)
code, body = get(ACT + "/adcreatives", {"fields": "id,name,object_type,status,title,body,"
                  "call_to_action_type,link_url,object_story_spec,url_tags,degrees_of_freedom_spec,"
                  "asset_feed_spec,effective_object_story_id", "limit": "2"}, "adcreatives_sample")
if code == 200:
    rows = body.get("data", [])
    print("[adcreatives sample] n=%d" % len(rows))
    for c in rows[:2]:
        print("   keys=%s" % sorted(c.keys()))
        print("   %s" % json.dumps({k: c.get(k) for k in ("id", "name", "object_type",
              "call_to_action_type", "link_url", "effective_object_story_id")})[:300])
        print("   story_spec_keys=%s" % (sorted((c.get("object_story_spec") or {}).keys())))
        print("   dof_keys=%s" % (sorted((c.get("degrees_of_freedom_spec") or {}).keys())))

# 6 insights level=ad with ad_id + level=adset with adset_id (ingest granularity)
for lvl, idf in (("adset", "adset_id"), ("ad", "ad_id")):
    code, body = get(ACT + "/insights", {"fields": "spend,impressions,clicks," + idf,
                      "level": lvl, "date_preset": "last_30d", "limit": "2"}, "insights_lvl_" + lvl)
    if code == 200:
        rows = body.get("data", [])
        print("[insights level=%s] HTTP 200 rows=%d first_keys=%s" % (lvl, len(rows),
              sorted(rows[0].keys()) if rows else []))
        if rows:
            print("   %s" % json.dumps(rows[0])[:260])
    else:
        brief("insights " + lvl, code, body)

# 7 website-audience rule (pixel-based audience config readable?)
code, body = get("120212519274360242", {"fields": "id,name,subtype,rule,retention_days,"
                  "data_source,delivery_status,operation_status,time_updated"}, "audience_website")
brief("audience WEBSITE rule", code, body)

# 8 lookalike audience spec (readable?)
code, body = get("120232903883540242", {"fields": "id,name,subtype,lookalike_spec,origin_audience_id,"
                  "operation_status"}, "audience_lookalike")
brief("audience LOOKALIKE", code, body)

# 9 account funding / billing read (does the box know the money state?)
brief("account billing", *get(ACT, {"fields": "funding_source_details,balance,amount_spent,spend_cap,"
      "next_bill_date,is_prepay_account,adspaymentcycle{threshold_amount,peak_amount,"
      "billing_period}"}, "account_billing"))

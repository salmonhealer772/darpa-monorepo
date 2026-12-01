#!/usr/bin/env python3
"""Read-only probe #6: counts, system user authorization, billing, ad-level metrics."""
import json, urllib.parse, urllib.request, urllib.error

V = "v26.0"
BASE = "https://graph.facebook.com/" + V
ACT = "act_REDACTED"
BIZ = "897625827089532"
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


# 1 object counts via summary=true (total_count) — the inventory the box must page through
for edge, extra in (("campaigns", ""), ("adsets", ""), ("ads", ""), ("adcreatives", ""),
                    ("adimages", "hash"), ("advideos", "id"), ("customaudiences", "")):
    params = {"summary": "true", "limit": "1", "fields": extra or "id"}
    code, body = get(ACT + "/" + edge, params, "count_" + edge)
    tot = ((body or {}).get("summary") or {}).get("total_count")
    print("[count %s] HTTP %s total_count=%s" % (edge, code, tot))

# 2 system user authorization on the business (the real write gate)
code, body = get(BIZ + "/system_users", {"fields": "id,name,tasks,created_time,role", "limit": "50"},
                 "biz_system_users")
if code == 200:
    rows = body.get("data", [])
    print("[biz system_users] HTTP 200 n=%d" % len(rows))
    for u in rows:
        print("   %s | %s | tasks=%s | role=%s" % (u.get("id"), u.get("name"),
              json.dumps(u.get("tasks")), u.get("role")))
else:
    e = (body or {}).get("error", {}) or {}
    print("[biz system_users] HTTP %s ERR %s %s" % (code, e.get("code"), str(e.get("message"))[:180]))

# 3 business users (who can log into the GUI)
code, body = get(BIZ + "/business_users", {"fields": "id,name,role,email", "limit": "50"}, "biz_users")
if code == 200:
    print("[biz business_users] HTTP 200 n=%d" % len(body.get("data", [])))
    for u in body.get("data", []):
        print("   %s | %s | role=%s" % (u.get("id"), u.get("name"), u.get("role")))
else:
    e = (body or {}).get("error", {}) or {}
    print("[biz business_users] HTTP %s ERR %s %s" % (code, e.get("code"), str(e.get("message"))[:160]))

# 4 our own identity (system user has no /me — confirm)
code, body = get("me", {"fields": "id,name"}, "me")
print("[me] HTTP %s %s" % (code, json.dumps(body)[:200]))

# 5 billing / payment cycle
code, body = get(ACT, {"fields": "adspaymentcycle{threshold_amount,peak_amount,billing_period},"
                  "funding_source_details,balance,amount_spent,spend_cap,is_prepay_account,"
                  "currency,min_daily_budget"}, "billing")
print("[billing] HTTP %s %s" % (code, json.dumps(body)[:500]))

# 6 ad-level insights over all time (off-season => nothing in last 30d)
code, body = get(ACT + "/insights", {"fields": "ad_id,ad_name,adset_id,campaign_id,spend,impressions,"
                  "clicks,actions", "level": "ad", "date_preset": "maximum", "limit": "2"}, "insights_ad_max")
if code == 200:
    rows = body.get("data", [])
    print("[insights level=ad maximum] HTTP 200 rows=%d keys=%s" % (len(rows),
          sorted(rows[0].keys()) if rows else []))
    if rows:
        print("   %s" % json.dumps({k: rows[0].get(k) for k in ("ad_id", "adset_id", "campaign_id", "spend")}))
else:
    e = (body or {}).get("error", {}) or {}
    print("[insights ad max] HTTP %s ERR %s %s" % (code, e.get("code"), str(e.get("message"))[:160]))

# 7 conversions/pixel-level reporting across the account (which pixel events are attributed)
code, body = get(ACT + "/insights", {"fields": "spend,actions,action_values", "level": "account",
                  "date_preset": "maximum", "action_attribution_windows": json.dumps(["7d_click", "1d_view"]),
                  "limit": "1"}, "insights_values")
if code == 200:
    rows = body.get("data", [])
    if rows:
        av = rows[0].get("action_values", [])
        print("[action_values] n=%d sample=%s" % (len(av), json.dumps(av[:6])[:400]))
else:
    e = (body or {}).get("error", {}) or {}
    print("[action_values] HTTP %s ERR %s" % (code, e.get("code")))

# 8 adsets that optimize on each pixel (which pixel the money depends on)
code, body = get(ACT + "/adsets", {"fields": "id,name,promoted_object,optimization_goal,status",
                  "limit": "200"}, "adsets_promoted")
if code == 200:
    counts = {}
    for a in body.get("data", []):
        po = a.get("promoted_object") or {}
        pid = po.get("pixel_id") or "-"
        counts[str(pid)] = counts.get(str(pid), 0) + 1
    print("[adsets by pixel] %s" % json.dumps(counts))

# 9 can we see the account's scheduled/automated rules (automation the office already built)?
code, body = get(ACT + "/adrules_library", {"fields": "id,name,status,schedule_spec,execution_spec,"
                  "evaluation_spec", "limit": "20"}, "adrules")
if code == 200:
    rows = body.get("data", [])
    print("[adrules_library] HTTP 200 n=%d" % len(rows))
    for r in rows[:6]:
        print("   %s | %s | status=%s | sched=%s" % (r.get("id"), r.get("name"),
              r.get("status"), json.dumps(r.get("schedule_spec"))[:100]))
else:
    e = (body or {}).get("error", {}) or {}
    print("[adrules_library] HTTP %s ERR %s %s" % (code, e.get("code"), str(e.get("message"))[:160]))

#!/usr/bin/env python3
"""Read-only Meta Marketing API capability probe. GET only. Never prints token."""
import json, os, sys, urllib.parse, urllib.request, urllib.error

V = "v26.0"
BASE = "https://graph.facebook.com/" + V
ACT = "act_REDACTED"
RAW = "/root/darpa-research/meta/v2/raw"
os.makedirs(RAW, exist_ok=True)
TOK = open("/root/darpa-research/meta/v2/.tok").read().strip()


def get(path, params=None, name=None):
    p = dict(params or {})
    p["access_token"] = TOK
    url = "%s/%s?%s" % (BASE, path, urllib.parse.urlencode(p))
    try:
        with urllib.request.urlopen(url, timeout=90) as r:
            code = r.status
            body = json.load(r)
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            body = json.loads(e.read().decode())
        except Exception:
            body = {"raw": "unparsable"}
    except Exception as e:
        code = -1
        body = {"error": {"message": repr(e)}}
    if name:
        safe = {"path": path,
                "params": {k: v for k, v in p.items() if k != "access_token"},
                "http": code, "body": body}
        with open(RAW + "/" + name + ".json", "w") as f:
            json.dump(safe, f, indent=1)
    return code, body


def summarize(label, code, body, key="data", fields=None, maxrows=40):
    if code != 200:
        err = (body or {}).get("error", {}) or {}
        print("[%s] HTTP %s ERROR %s/%s %s" % (label, code, err.get("code"),
              err.get("error_subcode"), str(err.get("message", ""))[:200]))
        return
    rows = (body or {}).get(key, []) or []
    nxt = bool(((body or {}).get("paging") or {}).get("next"))
    print("[%s] HTTP 200 rows=%d has_next=%s" % (label, len(rows), nxt))
    shown = 0
    for r in rows[:maxrows]:
        if fields:
            print("   " + " | ".join("%s=%s" % (f, json.dumps(r.get(f))[:80]) for f in fields))
        else:
            print("   " + json.dumps(r)[:300])
        shown += 1
    if len(rows) > shown:
        print("   ... (%d more)" % (len(rows) - shown))


# 0 token health
code, body = get("debug_token", {"input_token": TOK}, "debug_token")
d = (body or {}).get("data", {}) if code == 200 else {}
print("[token] valid=%s type=%s expires_at=%s app_id=%s" % (
    d.get("is_valid"), d.get("type"), d.get("expires_at"), d.get("app_id")))
print("[token] scopes=%s" % sorted(d.get("scopes", [])))
print("[token] granular=%s" % json.dumps(d.get("granular_scopes", []))[:700])
print("[token] app=%s" % d.get("application"))

# 1 account
acct_fields = ("id,name,account_status,currency,timezone_name,amount_spent,balance,"
               "spend_cap,funding_source_details,business,created_time,is_prepay_account,"
               "min_campaign_group_spend_cap,min_daily_budget,age,disable_reason,business_country_code")
code, body = get(ACT, {"fields": acct_fields}, "account")
print("[account] HTTP %s %s" % (code, json.dumps({k: v for k, v in (body or {}).items()
      if k not in ("data",)})[:1000]))

# 2 campaigns
CF = ("id,name,status,effective_status,configured_status,objective,buying_type,"
      "daily_budget,lifetime_budget,budget_remaining,bid_strategy,start_time,stop_time,"
      "created_time,updated_time,special_ad_categories,special_ad_category,"
      "smart_promotion_type,pacing_type,is_skadnetwork_attribution")
code, body = get(ACT + "/campaigns", {"fields": CF, "limit": "100"}, "campaigns")
summarize("campaigns", code, body, fields=["id", "name", "status", "effective_status",
          "objective", "daily_budget", "lifetime_budget", "bid_strategy", "start_time", "stop_time"])

# 3 adsets
AF = ("id,name,status,effective_status,configured_status,campaign_id,daily_budget,"
      "lifetime_budget,budget_remaining,bid_strategy,billing_event,optimization_goal,"
      "bid_amount,bid_constraints,start_time,end_time,destination_type,promoted_object,"
      "pacing_type,attribution_spec,frequency_control_specs,adset_schedule,"
      "is_dynamic_creative,dsa_beneficiary,dsa_payor")
code, body = get(ACT + "/adsets", {"fields": AF, "limit": "100"}, "adsets")
summarize("adsets", code, body, fields=["id", "name", "status", "effective_status", "campaign_id",
          "daily_budget", "lifetime_budget", "bid_strategy", "billing_event", "optimization_goal",
          "bid_amount", "start_time", "end_time", "destination_type"])

# 4 ads
DF = ("id,name,status,effective_status,configured_status,adset_id,campaign_id,"
      "creative{id,name,object_type,call_to_action_type,link_url,url_tags,effective_object_story_id},"
      "tracking_specs,conversion_specs,created_time,updated_time")
code, body = get(ACT + "/ads", {"fields": DF, "limit": "50"}, "ads")
summarize("ads", code, body, fields=["id", "name", "status", "effective_status", "adset_id", "campaign_id"])

# 5 custom audiences
UF = ("id,name,subtype,approximate_count_lower_bound,approximate_count_upper_bound,"
      "delivery_status,operation_status,data_source,retention_days,rule,time_updated,"
      "account_id,sharing_status")
code, body = get(ACT + "/customaudiences", {"fields": UF, "limit": "100"}, "customaudiences")
summarize("customaudiences", code, body, fields=["id", "name", "subtype",
          "approximate_count_lower_bound", "approximate_count_upper_bound", "operation_status",
          "retention_days"])

# 6 pixels
code, body = get(ACT + "/adspixels", {"fields": "id,name,code,creation_time,last_fired_time,"
      "is_created_by_business,data_use_setting,automatic_matching_fields,"
      "first_party_cookie_status,enable_automatic_matching,owner_business,owner_ad_account"}, "adspixels")
summarize("adspixels", code, body, fields=["id", "name", "code", "last_fired_time",
          "is_created_by_business", "automatic_matching_fields", "first_party_cookie_status"])

# 7 custom conversions
code, body = get(ACT + "/customconversions", {"fields": "id,name,rule,event_source_type,"
      "custom_event_type,status,creation_time,default_conversion_value,is_archived,description"},
      "customconversions")
summarize("customconversions", code, body, fields=["id", "name", "event_source_type",
          "custom_event_type", "status", "default_conversion_value"])

# 8 insights compact
code, body = get(ACT + "/insights", {"fields": "spend,impressions,clicks,actions,purchase_roas",
      "date_preset": "maximum", "level": "account",
      "action_attribution_windows": json.dumps(["7d_click", "1d_view"])}, "insights_max")
if code == 200:
    tot = {}
    for r in (body or {}).get("data", []):
        for k in ("spend", "impressions", "clicks"):
            tot[k] = float(tot.get(k, 0)) + float(r.get(k, 0) or 0)
        for a in r.get("actions", []) or []:
            key = "act:" + a["action_type"]
            tot[key] = tot.get(key, 0) + float(a["value"])
    nact = len([k for k in tot if k.startswith("act:")])
    print("[insights] HTTP 200 spend=%s impressions=%s clicks=%s n_action_types=%d"
          % (tot.get("spend"), tot.get("impressions"), tot.get("clicks"), nact))
    for k in sorted(tot):
        if k.startswith("act:"):
            print("   %s = %s" % (k, int(tot[k])))
else:
    summarize("insights", code, body)

# 9 business discovery
code, body = get("897625827089532", {"fields": "id,name,primary_page,created_time,"
      "verification_status"}, "business")
print("[business] HTTP %s %s" % (code, json.dumps(body)[:400]))
code, body = get("897625827089532/owned_ad_accounts", {"fields": "id,name,account_status,currency",
      "limit": "100"}, "owned_ad_accounts")
summarize("owned_ad_accounts", code, body, fields=["id", "name", "account_status"])
code, body = get("897625827089532/client_ad_accounts", {"fields": "id,name,account_status",
      "limit": "100"}, "client_ad_accounts")
summarize("client_ad_accounts", code, body, fields=["id", "name", "account_status"])
code, body = get("897625827089532/owned_pages", {"fields": "id,name,verification_status",
      "limit": "100"}, "owned_pages")
summarize("owned_pages", code, body, fields=["id", "name", "verification_status"])

# 10 assigned users / permissions on account
code, body = get(ACT + "/assigned_users", {"fields": "id,name,tasks,business{id,name}",
      "limit": "100"}, "assigned_users")
summarize("assigned_users", code, body, fields=["id", "name", "tasks"])

# 11 account users
code, body = get(ACT + "/users", {"fields": "id,permissions", "limit": "100"}, "users")
summarize("users", code, body, fields=["id", "permissions"])

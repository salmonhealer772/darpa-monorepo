import json, urllib.parse, urllib.request, urllib.error
V="v26.0"; BASE="https://graph.facebook.com/"+V
ACT="act_REDACTED"
TOK=open("/root/darpa-research/meta/v2/.tok").read().strip()
def get(path, params=None):
    p=dict(params or {}); p["access_token"]=TOK
    url="%s/%s?%s"%(BASE,path,urllib.parse.urlencode(p))
    try:
        with urllib.request.urlopen(url,timeout=60) as r: return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read().decode())
        except Exception: return e.code, {"raw":"x"}
    except Exception as e: return -1, {"error":{"message":repr(e)}}

# full granular scopes (does ads_management carry target_ids = this ad account?)
code, body = get("debug_token", {"input_token": TOK})
d = (body or {}).get("data", {})
for g in d.get("granular_scopes", []):
    if g.get("scope") in ("ads_management","ads_read","business_management","read_insights","pages_manage_ads","leads_retrieval"):
        print("[granular] %s target_ids=%s" % (g.get("scope"), json.dumps(g.get("target_ids"))[:220]))
print("[token] app_id=%s app=%s type=%s expires_at=%s issued_at=%s" % (d.get("app_id"), d.get("application"), d.get("type"), d.get("expires_at"), d.get("issued_at")))

# campaigns: CBO vs ABO, budget shapes
code, body = get(ACT+"/campaigns", {"fields":"id,name,status,objective,daily_budget,lifetime_budget,bid_strategy,special_ad_categories,start_time,stop_time","limit":"100"})
cs = body.get("data", [])
cbo=[c for c in cs if c.get("daily_budget") or c.get("lifetime_budget")]
print("[campaigns] n=%d cbo=%d abo=%d lifetime=%d objectives=%s special=%s" % (
    len(cs), len(cbo), len(cs)-len(cbo), len([c for c in cs if c.get("lifetime_budget")]),
    json.dumps({o: len([c for c in cs if c.get("objective")==o]) for o in set(c.get("objective") for c in cs)}),
    json.dumps(sorted(set(json.dumps(c.get("special_ad_categories")) for c in cs)))))
print("[campaigns] all_have_start=%s all_have_stop=%s bid_strategies=%s" % (
    all(c.get("start_time") for c in cs), len([c for c in cs if c.get("stop_time")]),
    json.dumps({str(c.get("bid_strategy")): 0 for c in cs})))

# adsets shapes
code, body = get(ACT+"/adsets", {"fields":"id,name,status,billing_event,optimization_goal,destination_type,pacing_type,daily_budget,lifetime_budget,bid_amount,bid_constraints,start_time,end_time,adset_schedule,frequency_control_specs,attribution_spec,is_dynamic_creative,campaign_id","limit":"200"})
as_ = body.get("data", [])
def cnt(f):
    d={}
    for a in as_:
        k=str(a.get(f))
        d[k]=d.get(k,0)+1
    return d
print("[adsets] n=%d" % len(as_))
for f in ("billing_event","optimization_goal","destination_type","pacing_type","is_dynamic_creative"):
    print("   %s=%s" % (f, json.dumps(cnt(f))))
print("   with_start=%d with_end=%d with_daily=%d with_lifetime=%d with_bid_amount=%d with_bid_constraints=%d with_schedule=%d with_freq=%d with_attrib=%d" % (
    len([a for a in as_ if a.get("start_time")]), len([a for a in as_ if a.get("end_time")]),
    len([a for a in as_ if a.get("daily_budget")]), len([a for a in as_ if a.get("lifetime_budget")]),
    len([a for a in as_ if a.get("bid_amount")]), len([a for a in as_ if a.get("bid_constraints")]),
    len([a for a in as_ if a.get("adset_schedule")]), len([a for a in as_ if a.get("frequency_control_specs")]),
    len([a for a in as_ if a.get("attribution_spec")])))
print("   attribution_values=%s" % json.dumps(sorted(set(json.dumps(a.get("attribution_spec")) for a in as_)))[:300])
print("   daily_budget_values=%s" % json.dumps(sorted(set(a.get("daily_budget") for a in as_ if a.get("daily_budget")), key=lambda x: int(x))))

# ads: creative linkage + status
code, body = get(ACT+"/ads", {"fields":"id,name,status,effective_status,creative{id},adset_id,tracking_specs","limit":"200"})
ads = body.get("data", [])
print("[ads] n=%d with_creative=%d with_tracking_specs=%d" % (len(ads), len([a for a in ads if (a.get("creative") or {}).get("id")]), len([a for a in ads if a.get("tracking_specs")])))
print("   statuses=%s" % json.dumps({s: len([a for a in ads if a.get("effective_status")==s]) for s in set(a.get("effective_status") for a in ads)}))

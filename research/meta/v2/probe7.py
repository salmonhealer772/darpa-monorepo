import json, urllib.parse, urllib.request, urllib.error
V="v26.0"; BASE="https://graph.facebook.com/"+V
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
for pid in ("REDACTED","REDACTED","REDACTED","REDACTED"):
    code,body=get(pid,{"fields":"id,name,last_fired_time,owner_ad_account,owner_business,is_created_by_business,creation_time"})
    e=(body or {}).get("error",{}) or {}
    print("[pixel %s] HTTP %s %s"%(pid,code, json.dumps(body)[:300] if code==200 else "ERR %s %s"%(e.get("code"),str(e.get("message"))[:110])))
# which adsets use which pixel, naming the campaign
code,body=get("act_REDACTED/adsets",{"fields":"id,name,status,promoted_object,optimization_goal","limit":"200"})
if code==200:
    for a in body.get("data",[]):
        po=a.get("promoted_object") or {}
        if po.get("pixel_id") and str(po.get("pixel_id"))!="REDACTED":
            print("  adset %s | %s | pixel=%s | event=%s | goal=%s"%(a["id"],a["name"][:44],po.get("pixel_id"),po.get("custom_event_type"),a.get("optimization_goal")))
# account-level fields that DO exist for billing
for f in ("funding_source_details,balance,amount_spent,spend_cap,is_prepay_account,currency,min_daily_budget,disable_reason,account_status,failed_delivery_checks,business_city,business_country_code","owner,owner_business_info,default_dsa_beneficiary,default_dsa_payor,tos_accepted"):
    code,body=get("act_REDACTED",{"fields":f})
    print("[acct fields %s...] HTTP %s %s"%(f[:40],code,json.dumps(body)[:300]))

import json, urllib.parse, urllib.request, urllib.error
V="v26.0"; BASE="https://graph.facebook.com/"+V; ACT="act_REDACTED"
TOK=open("/root/darpa-research/meta/v2/.tok").read().strip()
def get(path, params=None):
    p=dict(params or {}); p["access_token"]=TOK
    try:
        with urllib.request.urlopen("%s/%s?%s"%(BASE,path,urllib.parse.urlencode(p)),timeout=60) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())
print("recheck at (UTC):", __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()))
tot=0
for edge,extra in (("campaigns","id,status,effective_status"),("adsets","id,status"),("ads","id,effective_status")):
    code,body=get(ACT+"/"+edge,{"fields":extra,"limit":"200","summary":"true"})
    rows=body.get("data",[])
    st={}
    for r in rows: st[r.get("effective_status")]=st.get(r.get("effective_status"),0)+1
    print("  %-10s HTTP %s rows=%s total_count=%s status=%s"%(edge,code,len(rows),((body.get("summary") or {}).get("total_count")),json.dumps(st)))
code,body=get(ACT,{"fields":"name,account_status,amount_spent,currency"})
print("  account      HTTP %s %s"%(code,json.dumps(body)))
code,body=get(ACT+"/insights",{"fields":"spend","date_preset":"maximum","level":"account"})
print("  lifetime spend HTTP %s %s"%(code,json.dumps(body.get("data"))))

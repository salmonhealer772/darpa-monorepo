#!/usr/bin/env python3
"""GTM read-only live enumeration. 2026-11-20. Scope: tagmanager.readonly only."""
import json, os, sys, time, urllib.request, urllib.error

KEY = "/srv/nov18/creds/clientco-marketing-key.json"
SCOPE = "https://www.googleapis.com/auth/tagmanager.readonly"
OUT = sys.argv[1] if len(sys.argv) > 1 else "/root/darpa-research/gtm/live-20261120"
os.makedirs(OUT, exist_ok=True)

import jwt  # PyJWT
import requests
from cryptography.hazmat.primitives import serialization

sa = json.load(open(KEY))
now = int(time.time())
claims = {
    "iss": sa["client_email"],
    "scope": SCOPE,
    "aud": "https://oauth2.googleapis.com/token",
    "iat": now,
    "exp": now + 3600,
}
key = serialization.load_pem_private_key(sa["private_key"].encode(), password=None)
assertion = jwt.encode(claims, key, algorithm="RS256")
if isinstance(assertion, bytes):
    assertion = assertion.decode()
r = requests.post("https://oauth2.googleapis.com/token", data={
    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
    "assertion": assertion,
}, timeout=60)
r.raise_for_status()
tok = r.json()["access_token"]
open(os.path.join(OUT, "_token.txt"), "w").write(tok)
print("TOKEN OK len=%d" % len(tok))

BASE = "https://tagmanager.googleapis.com/tagmanager/v2"
S = requests.Session()
S.headers.update({"Authorization": "Bearer " + tok})


def get(path, label, quiet=False):
    """GET and record status; returns (status, json|None)."""
    url = BASE + path
    try:
        resp = S.get(url, timeout=120)
        st = resp.status_code
        try:
            body = resp.json()
        except Exception:
            body = {"_raw": resp.text[:2000]}
        if not quiet:
            print("%-6s %-3d %s" % (label, st, path))
        return st, body, url
    except Exception as e:
        print("%-6s ERR %s -> %s" % (label, path, e))
        return 0, {"_err": str(e)}, url


log = {}

# 1. accounts
st, body, url = get("/accounts", "accounts")
log["accounts"] = {"status": st, "url": url, "body": body}
json.dump(body, open(os.path.join(OUT, "01-accounts.json"), "w"), indent=2)
accts = body.get("account", []) if st == 200 else []
print("ACCOUNT COUNT = %d" % len(accts))
for a in accts:
    print("  account %s  %s" % (a["accountId"], a["name"]))

# 1b. the old gap probe - is it still 404?
for tg in ["GTM-T9L9TK3"]:
    st2, body2, url2 = get("/accounts/containers:lookup?tagId=" + tg, "lookup")
    log["lookup_" + tg] = {"status": st2, "url": url2, "body": body2}
    print("  LOOKUP %s -> %d %s" % (tg, st2, json.dumps(body2)[:300]))

inv = {"observed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "accounts": []}

for a in accts:
    aid = a["accountId"]
    rec = {"accountId": aid, "name": a["name"], "containers": []}
    st, body, url = get("/accounts/%s/containers" % aid, "cntrs")
    log["containers_" + aid] = {"status": st, "url": url, "body": body}
    json.dump(body, open(os.path.join(OUT, "02-containers-%s.json" % aid), "w"), indent=2)
    for c in body.get("container", []):
        cid = c["containerId"]
        ctag = c.get("publicId")
        print("  CONTAINER %s %s %s" % (aid, cid, ctag))
        crec = {
            "containerId": cid, "name": c.get("name"), "publicId": ctag,
            "usageContext": c.get("usageContext"), "domainName": c.get("domainName"),
            "notes": c.get("notes"),
        }
        # workspaces
        st, body, url = get("/accounts/%s/containers/%s/workspaces" % (aid, cid), "wsp")
        log["workspaces_%s_%s" % (aid, cid)] = {"status": st, "url": url, "body": body}
        ws = body.get("workspace", [])
        crec["workspaceIds"] = [w["workspaceId"] for w in ws]
        crec["workspaces"] = [{"workspaceId": w["workspaceId"], "name": w.get("name")} for w in ws]
        if ws:
            wid = ws[0]["workspaceId"]
            crec["workspaceId"] = wid
            for kind, fname in (("tags", "03-tags"), ("triggers", "04-triggers"), ("variables", "05-variables")):
                st, body, url = get("/accounts/%s/containers/%s/workspaces/%s/%s" % (aid, cid, wid, kind), kind[:4])
                log["%s_%s_%s" % (kind, aid, cid)] = {"status": st, "url": url, "body": body}
                json.dump(body, open(os.path.join(OUT, "%s-%s-%s.json" % (fname, aid, cid)), "w"), indent=2)
                crec[kind] = body.get(kind[:-1], []) if st == 200 else []
                print("    %-9s -> %d  n=%d" % (kind, st, len(crec[kind])))
        # live version
        st, body, url = get("/accounts/%s/containers/%s/versions:live" % (aid, cid), "live")
        log["live_%s_%s" % (aid, cid)] = {"status": st, "url": url,
                                          "body": {k: v for k, v in (body or {}).items()
                                                   if k not in ("tag", "trigger", "variable")}}
        json.dump(body, open(os.path.join(OUT, "06-live-%s-%s.json" % (aid, cid)), "w"), indent=2)
        cv = (body or {}).get("containerVersion", {}) or {}
        crec["liveVersion"] = cv.get("containerVersionId")
        crec["liveVersionName"] = cv.get("name")
        crec["liveVersionTagCount"] = len(cv.get("tag", []) or [])
        crec["liveVersionTriggerCount"] = len(cv.get("trigger", []) or [])
        crec["liveVersionVariableCount"] = len(cv.get("variable", []) or [])
        # headers
        st, body, url = get("/accounts/%s/containers/%s/version_headers?includeDeleted=false" % (aid, cid), "vhdr")
        log["vhdr_%s_%s" % (aid, cid)] = {"status": st, "url": url, "body": body}
        json.dump(body, open(os.path.join(OUT, "07-vheaders-%s-%s.json" % (aid, cid)), "w"), indent=2)
        vh = body.get("containerVersionHeader", []) if st == 200 else []
        crec["versionCount"] = len(vh)
        crec["latestVersionHeaders"] = vh[:4]
        # environments
        st, body, url = get("/accounts/%s/containers/%s/environments" % (aid, cid), "env")
        log["env_%s_%s" % (aid, cid)] = {"status": st, "url": url, "body": body}
        json.dump(body, open(os.path.join(OUT, "08-env-%s-%s.json" % (aid, cid)), "w"), indent=2)
        crec["environments"] = body.get("environment", []) if st == 200 else []
        # container detail
        st, body, url = get("/accounts/%s/containers/%s" % (aid, cid), "cdet")
        log["cdet_%s_%s" % (aid, cid)] = {"status": st, "url": url, "body": body}
        json.dump(body, open(os.path.join(OUT, "09-cdet-%s-%s.json" % (aid, cid)), "w"), indent=2)
        crec["features"] = (body or {}).get("features")
        # workspace status (drift)
        if crec.get("workspaceId"):
            st, body, url = get("/accounts/%s/containers/%s/workspaces/%s/status" % (aid, cid, crec["workspaceId"]), "wstat")
            log["wstat_%s_%s" % (aid, cid)] = {"status": st, "url": url, "body": body}
            crec["workspaceStatus"] = body
        rec["containers"].append(crec)
    inv["accounts"].append(rec)

json.dump(inv, open(os.path.join(OUT, "inventory-live-20261120.json"), "w"), indent=2)
# strip bodies from log to keep it small, keep statuses/urls
logsmall = {k: {"status": v.get("status"), "url": v.get("url"),
                "body_keys": list(v.get("body", {}).keys()) if isinstance(v.get("body"), dict) else None}
            for k, v in log.items()}
json.dump(logsmall, open(os.path.join(OUT, "99-call-log.json"), "w"), indent=2)

print("\n=== HTTP CALL SUMMARY ===")
for k, v in log.items():
    print("%-40s %s" % (k, v["status"]))
print("\nDONE -> " + OUT)

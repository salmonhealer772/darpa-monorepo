#!/usr/bin/env python3
"""Retry clientco (6245510968) enumeration with exponential backoff on 429."""
import json, os, time, sys
import requests

OUT = "/root/darpa-research/gtm/live-20261120"
tok = open(os.path.join(OUT, "_token.txt")).read().strip()
BASE = "https://tagmanager.googleapis.com/tagmanager/v2"
S = requests.Session()
S.headers.update({"Authorization": "Bearer " + tok})

AID = "6245510968"


def get(path, label, tries=8):
    for i in range(tries):
        r = S.get(BASE + path, timeout=120)
        if r.status_code == 429:
            wait = min(2 ** i * 2, 60)
            print("  429 on %s, sleep %ds (try %d)" % (label, wait, i + 1))
            time.sleep(wait)
            continue
        try:
            body = r.json()
        except Exception:
            body = {"_raw": r.text[:2000]}
        print("%-6s %-3d %s" % (label, r.status_code, path))
        return r.status_code, body
    print("%-6s FAIL %s" % (label, path))
    return 429, {}


statuses = {}
st, body = get("/accounts/%s/containers" % AID, "cntrs")
statuses["containers"] = st
json.dump(body, open(os.path.join(OUT, "02-containers-%s.json" % AID), "w"), indent=2)
time.sleep(2)

rec = {"accountId": AID, "name": "clientco", "containers": []}
for c in body.get("container", []):
    cid = c["containerId"]
    print("CONTAINER %s %s" % (cid, c.get("publicId")))
    crec = {"containerId": cid, "name": c.get("name"), "publicId": c.get("publicId"),
            "usageContext": c.get("usageContext"), "domainName": c.get("domainName"),
            "notes": c.get("notes")}
    st, body2 = get("/accounts/%s/containers/%s/workspaces" % (AID, cid), "wsp")
    statuses["workspaces"] = st
    time.sleep(2)
    ws = body2.get("workspace", [])
    crec["workspaceIds"] = [w["workspaceId"] for w in ws]
    crec["workspaces"] = [{"workspaceId": w["workspaceId"], "name": w.get("name")} for w in ws]
    if ws:
        wid = ws[0]["workspaceId"]
        crec["workspaceId"] = wid
        for kind, fname in (("tags", "03-tags"), ("triggers", "04-triggers"), ("variables", "05-variables")):
            st, body3 = get("/accounts/%s/containers/%s/workspaces/%s/%s" % (AID, cid, wid, kind), kind[:4])
            statuses[kind] = st
            json.dump(body3, open(os.path.join(OUT, "%s-%s-%s.json" % (fname, AID, cid)), "w"), indent=2)
            crec[kind] = body3.get(kind[:-1], []) if st == 200 else []
            print("   %s n=%d" % (kind, len(crec[kind])))
            time.sleep(2)
    st, body4 = get("/accounts/%s/containers/%s/versions:live" % (AID, cid), "live")
    statuses["live"] = st
    json.dump(body4, open(os.path.join(OUT, "06-live-%s-%s.json" % (AID, cid)), "w"), indent=2)
    cv = (body4 or {}).get("containerVersion", {}) or {}
    crec["liveVersion"] = cv.get("containerVersionId")
    crec["liveVersionName"] = cv.get("name")
    crec["liveVersionTagCount"] = len(cv.get("tag", []) or [])
    crec["liveVersionTriggerCount"] = len(cv.get("trigger", []) or [])
    crec["liveVersionVariableCount"] = len(cv.get("variable", []) or [])
    time.sleep(2)
    st, body5 = get("/accounts/%s/containers/%s/version_headers?includeDeleted=false" % (AID, cid), "vhdr")
    statuses["vhdr"] = st
    json.dump(body5, open(os.path.join(OUT, "07-vheaders-%s-%s.json" % (AID, cid)), "w"), indent=2)
    vh = body5.get("containerVersionHeader", []) if st == 200 else []
    crec["versionCount"] = len(vh)
    crec["latestVersionHeaders"] = vh[:4]
    time.sleep(2)
    st, body6 = get("/accounts/%s/containers/%s/environments" % (AID, cid), "env")
    statuses["env"] = st
    json.dump(body6, open(os.path.join(OUT, "08-env-%s-%s.json" % (AID, cid)), "w"), indent=2)
    crec["environments"] = body6.get("environment", []) if st == 200 else []
    time.sleep(2)
    st, body7 = get("/accounts/%s/containers/%s" % (AID, cid), "cdet")
    statuses["cdet"] = st
    json.dump(body7, open(os.path.join(OUT, "09-cdet-%s-%s.json" % (AID, cid)), "w"), indent=2)
    crec["features"] = (body7 or {}).get("features")
    time.sleep(2)
    if crec.get("workspaceId"):
        st, body8 = get("/accounts/%s/containers/%s/workspaces/%s/status" % (AID, cid, crec["workspaceId"]), "wstat")
        statuses["wstat"] = st
        crec["workspaceStatus"] = body8
    rec["containers"].append(crec)

json.dump(rec, open(os.path.join(OUT, "inventory-clientco-live.json"), "w"), indent=2)
json.dump(statuses, open(os.path.join(OUT, "99-clientco-statuses.json"), "w"), indent=2)
print(json.dumps(statuses))

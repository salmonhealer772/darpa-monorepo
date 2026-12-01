#!/usr/bin/env python3
"""Workspace drift status + latest version headers per container (read-only)."""
import json, os, time, requests

OUT = "/root/darpa-research/gtm/live-20261120"
BASE = "https://tagmanager.googleapis.com/tagmanager/v2"
tok = open(os.path.join(OUT, "_token.txt")).read().strip()
S = requests.Session(); S.headers.update({"Authorization": "Bearer " + tok})

SETS = [("6000561349", "30626501", "52", "GTM-T6SX446"),
        ("6000810626", "30933512", "23", "GTM-NCS24CC"),
        ("6071888000", "101960400", "6", "GTM-T9L9TK3"),
        ("6245510968", "193102707", "10", "GTM-K7ZRXKMN")]

def get(path, tries=6):
    for i in range(tries):
        r = S.get(BASE + path, timeout=90)
        if r.status_code == 429:
            time.sleep(min(2 ** i * 2, 40)); continue
        try: return r.status_code, r.json()
        except Exception: return r.status_code, {"_raw": r.text[:500]}
    return 429, {}

res = {}
for aid, cid, wid, pub in SETS:
    st, b = get("/accounts/%s/containers/%s/workspaces/%s/status" % (aid, cid, wid))
    print("%-14s workspace %s status -> %d %s" % (pub, wid, st, json.dumps(b)))
    res[pub] = {"workspaceStatus": {"http": st, "body": b}}
    time.sleep(1)
    st2, b2 = get("/accounts/%s/containers/%s/version_headers?includeDeleted=false" % (aid, cid))
    vh = b2.get("containerVersionHeader", [])
    vh_sorted = sorted(vh, key=lambda h: int(h["containerVersionId"]), reverse=True)
    print("  %-14s version_headers -> %d  n=%d  newest:" % (pub, st2, len(vh)))
    for h in vh_sorted[:6]:
        print("     v%-3s %-45s tags=%-4s trig=%-4s vars=%-3s" % (
            h["containerVersionId"], (h.get("name") or "")[:45], h.get("numTags"), h.get("numTriggers"), h.get("numVariables")))
    res[pub]["latestHeaders"] = vh_sorted[:8]
    res[pub]["versionCount"] = len(vh)
    time.sleep(1)

json.dump(res, open(os.path.join(OUT, "10-wstatus-vheaders.json"), "w"), indent=2)
print("\nWROTE 10-wstatus-vheaders.json")

#!/usr/bin/env python3
"""Build a compact digest of the 4 GTM containers from the live dumps."""
import json, os, glob, re

OUT = "/root/darpa-research/gtm/live-20261120"

ACCTS = [
    ("6000561349", "SBAC Websites", "30626501"),
    ("6000810626", "Wine Country Tours", "30933512"),
    ("6071888000", "clientco", "101960400"),
    ("6245510968", "clientco", "193102707"),
]

def load(p):
    try:
        return json.load(open(p))
    except Exception:
        return {}

def flatten_params(params, depth=0):
    """Return dict of simple key->value pairs (recursive into list/map)."""
    out = {}
    if not isinstance(params, list):
        return out
    for p in params:
        k = p.get("key")
        if "value" in p:
            out[k] = p["value"]
        elif "list" in p:
            out[k] = [ {q.get("key"): q.get("value") for q in (item.get("map") or [])} or item for item in p["list"] ]
        elif "map" in p:
            out[k] = {q.get("key"): q.get("value") for q in p["map"]}
        elif "template" in p:
            out[k] = "TEMPLATE:" + str(p["template"])[:200]
    return out

digest = {"observed": "2026-11-20", "accounts": []}

for aid, aname, cid in ACCTS:
    tags = load(os.path.join(OUT, "03-tags-%s-%s.json" % (aid, cid))).get("tag", [])
    trigs = load(os.path.join(OUT, "04-triggers-%s-%s.json" % (aid, cid))).get("trigger", [])
    vars_ = load(os.path.join(OUT, "05-variables-%s-%s.json" % (aid, cid))).get("variable", [])
    live_raw = load(os.path.join(OUT, "06-live-%s-%s.json" % (aid, cid)))
    live = live_raw.get("containerVersion") or (live_raw if live_raw.get("containerVersionId") else {})
    vh = load(os.path.join(OUT, "07-vheaders-%s-%s.json" % (aid, cid))).get("containerVersionHeader", [])
    env = load(os.path.join(OUT, "08-env-%s-%s.json" % (aid, cid))).get("environment", [])
    cdet = load(os.path.join(OUT, "09-cdet-%s-%s.json" % (aid, cid)))
    wstat = None
    # workspace status file is not dumped separately; live_enum stored it only in rec
    a = {"accountId": aid, "accountName": aname, "containerId": cid,
         "publicId": cdet.get("publicId"), "containerName": cdet.get("name"),
         "usageContext": cdet.get("usageContext"), "domainName": cdet.get("domainName"),
         "features": cdet.get("features"), "tagManagerUrl": cdet.get("tagManagerUrl"),
         "fingerprint": cdet.get("fingerprint"),
         "counts": {"tags": len(tags), "triggers": len(trigs), "variables": len(vars_),
                    "versions": len(vh)},
         "live": {"containerVersionId": live.get("containerVersionId"), "name": live.get("name"),
                  "numTags": len(live.get("tag", []) or []),
                  "numTriggers": len(live.get("trigger", []) or []),
                  "numVariables": len(live.get("variable", []) or []),
                  "numFolders": len(live.get("folder", []) or []),
                  "numZones": len(live.get("zone", []) or []),
                  "numCustomTemplates": len(live.get("customTemplate", []) or []),
                  "numBuiltInVariables": len(live.get("builtInVariable", []) or []),
                  "builtInVariables": [b.get("type") for b in (live.get("builtInVariable") or [])]},
         "recentVersions": [{"id": h.get("containerVersionId"), "name": h.get("name"),
                             "tags": h.get("numTags"), "triggers": h.get("numTriggers"),
                             "vars": h.get("numVariables")} for h in vh[:8]],
         "environments": [{"id": e.get("environmentId"), "type": e.get("type"), "name": e.get("name"),
                           "authorizationTimestamp": e.get("authorizationTimestamp"),
                           "workspaceId": e.get("workspaceId")} for e in env],
         "tags": [], "triggers": [], "variables": []}

    tag_ids = {t["tagId"]: t.get("name") for t in tags}
    trig_ids = {t["triggerId"]: t.get("name") for t in trigs}

    for t in sorted(tags, key=lambda x: int(x["tagId"])):
        fp = flatten_params(t.get("parameter"))
        rec = {"tagId": t["tagId"], "name": t.get("name"), "type": t.get("type"),
               "paused": t.get("paused", False),
               "firingTriggerId": t.get("firingTriggerId"),
               "firingTriggerNames": [trig_ids.get(x, "?" + str(x)) for x in (t.get("firingTriggerId") or [])],
               "blockingTriggerId": t.get("blockingTriggerId"),
               "blockingTriggerNames": [trig_ids.get(x, "?" + str(x)) for x in (t.get("blockingTriggerId") or [])],
               "tagFiringOption": t.get("tagFiringOption"),
               "consentSettings": t.get("consentSettings"),
               "notes": t.get("notes"),
               "keys": sorted(fp.keys())}
        # surface the identifying params, and truncated html bodies
        for k in ("conversionId", "conversionLabel", "trackingId", "measurementId", "tagId",
                  "pixelId", "id", "eventName", "eventSettingsTable", "html", "url",
                  "function", "checkConsent", "adStorage", "analyticsStorage", "waitForTags"):
            if k in fp:
                v = fp[k]
                if isinstance(v, str) and len(v) > 400:
                    v = v[:400] + "…[%d chars]" % len(fp[k])
                rec[k] = v
        a["tags"].append(rec)

    for t in sorted(trigs, key=lambda x: int(x["triggerId"])):
        fp = flatten_params(t.get("parameter"))
        a["triggers"].append({
            "triggerId": t["triggerId"], "name": t.get("name"), "type": t.get("type"),
            "customEventFilter": t.get("customEventFilter"),
            "filter": t.get("filter"), "autoEventFilter": t.get("autoEventFilter"),
            "params": fp, "notes": t.get("notes"),
            "usedByTags": [tag_ids[k] for k, v in ((x.get("tagId"), x) for x in []) ] if False else
                          [t2["name"] for t2 in tags if t["triggerId"] in (t2.get("firingTriggerId") or [])],
            "usedAsBlock": [t2["name"] for t2 in tags if t["triggerId"] in (t2.get("blockingTriggerId") or [])],
        })

    for v in sorted(vars_, key=lambda x: int(x["variableId"])):
        fp = flatten_params(v.get("parameter"))
        a["variables"].append({"variableId": v["variableId"], "name": v.get("name"),
                               "type": v.get("type"), "params": fp,
                               "usedByTags": [t2["name"] for t2 in tags if v["variableId"] in json.dumps(t2.get("parameter") or [])]})
    digest["accounts"].append(a)

json.dump(digest, open(os.path.join(OUT, "digest.json"), "w"), indent=1)
print("WROTE digest.json  size=%d" % os.path.getsize(os.path.join(OUT, "digest.json")))
for a in digest["accounts"]:
    print("%s | %s | %s | %s | tags=%d trig=%d var=%d ver=%d live=v%s(%s)" % (
        a["accountId"], a["accountName"], a["publicId"], a["containerName"],
        a["counts"]["tags"], a["counts"]["triggers"], a["counts"]["variables"], a["counts"]["versions"],
        a["live"]["containerVersionId"], a["live"]["name"]))
print("TOTAL tags=%d triggers=%d variables=%d versions=%d" % (
    sum(a["counts"]["tags"] for a in digest["accounts"]),
    sum(a["counts"]["triggers"] for a in digest["accounts"]),
    sum(a["counts"]["variables"] for a in digest["accounts"]),
    sum(a["counts"]["versions"] for a in digest["accounts"])))

#!/usr/bin/env python3
"""Extract vendor IDs from tag params + dump trigger/variable tables, compact."""
import json, os, re

OUT = "/root/darpa-research/gtm/live-20261120"
SETS = [("6000561349", "30626501", "SBAC GTM-T6SX446"),
        ("6000810626", "30933512", "WT GTM-NCS24CC"),
        ("6071888000", "101960400", "COASTAL GTM-T9L9TK3"),
        ("6245510968", "193102707", "IK GTM-K7ZRXKMN")]

def load(p):
    try:
        return json.load(open(p))
    except Exception:
        return {}

def params_text(obj):
    return json.dumps(obj)

for aid, cid, label in SETS:
    tags = load(os.path.join(OUT, "03-tags-%s-%s.json" % (aid, cid))).get("tag", [])
    trigs = load(os.path.join(OUT, "04-triggers-%s-%s.json" % (aid, cid))).get("trigger", [])
    vars_ = load(os.path.join(OUT, "05-variables-%s-%s.json" % (aid, cid))).get("variable", [])
    print("\n" + "=" * 100)
    print("##", label, " tags=%d trig=%d var=%d" % (len(tags), len(trigs), len(vars_)))
    print("-- VENDOR IDS FOUND IN TAG BODIES --")
    for t in tags:
        txt = params_text(t.get("parameter") or [])
        found = set()
        for pat, tag in ((r"G-[A-Z0-9]{6,}", "GA4"), (r"AW-\d{6,}", "AW"), (r"UA-\d{4,}-\d+", "UA"),
                         (r"GTM-[A-Z0-9]{6,}", "GTM"), (r"\b\d{15,16}\b", "FB16"),
                         (r"'(\d{13,16})'", "FBq"), (r"pixelId\"?:?\s*\\?\"([A-Za-z0-9]{10,})", "OAIPIXEL"),
                         (r"partnerId\",\s*\"value\":\s*\"(\d+)\"", "LI_PARTNER"),
                         (r"\"id\",\s*\"value\":\s*\"(\d+)\"", "LI_ID"),
                         (r"YONDER__CLIENT_CODE\s*=\s*'([^']+)'", "YONDER"),
                         (r"CollectId',\s*'([^']+)'", "TOURFILL"),
                         (r"673|66e8aa66f4318a97acfbbf70", "raw")):
            for m in re.findall(pat, txt):
                found.add(tag + ":" + (m if isinstance(m, str) else str(m)))
        print("  tag %-22s %-38s %-14s -> %s" % (t.get("tagId"), (t.get("name") or "")[:38], t.get("type"), sorted(found)))
    print("-- TRIGGERS --")
    for t in sorted(trigs, key=lambda x: int(x["triggerId"]) if str(x["triggerId"]).isdigit() else 0):
        used = [x.get("name") for x in tags if t["triggerId"] in (x.get("firingTriggerId") or [])]
        blk = [x.get("name") for x in tags if t["triggerId"] in (x.get("blockingTriggerId") or [])]
        filt = json.dumps(t.get("customEventFilter") or t.get("filter") or t.get("autoEventFilter") or {})
        filt = filt.replace('{"type": "template", "key": "arg0", "value": ', "[").replace('},{"type": "template", "key": "arg1", "value": ', "] ").replace("}]", "]")
        print("  trig %-12s %-42s %-12s %s | fires:%s%s" % (
            t["triggerId"], (t.get("name") or "")[:42], t.get("type"), filt[:200],
            used, (" BLOCKS:" + str(blk)) if blk else ""))
    print("-- VARIABLES --")
    for v in vars_:
        print("  var %-24s %-26s %-10s %s" % (v.get("variableId"), (v.get("name") or "")[:26], v.get("type"),
                                              json.dumps(v.get("parameter") or [])[:260]))

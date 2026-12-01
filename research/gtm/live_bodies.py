#!/usr/bin/env python3
"""Print full bodies of the specific tags of interest (truncated to 1200 chars each)."""
import json, os

OUT = "/root/darpa-research/gtm/live-20261120"

def load(p):
    try: return json.load(open(p))
    except Exception: return {}

want = [("6000561349", "30626501", {"5", "7", "12", "14", "15", "20", "24", "26", "57", "87", "89"}),
        ("6071888000", "101960400", {"5", "7", "8"})]

for aid, cid, ids in want:
    tags = load(os.path.join(OUT, "03-tags-%s-%s.json" % (aid, cid))).get("tag", [])
    print("#" * 100)
    print("## tags for %s/%s" % (aid, cid))
    for t in tags:
        if t["tagId"] not in ids: continue
        print("\n--- tag %s  %s  type=%s paused=%s" % (t["tagId"], t.get("name"), t.get("type"), t.get("paused", False)))
        for p in (t.get("parameter") or []):
            k = p.get("key"); v = p.get("value")
            if v is None:
                v = json.dumps({kk: vv for kk, vv in p.items() if kk not in ("key", "type")})
            v = str(v)
            print("   [%s] %s" % (k, v if len(v) < 1200 else v[:1200] + "…[%d]" % len(v)))

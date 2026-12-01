#!/usr/bin/env python3
"""READ-ONLY Google Ads fifth pass: lifetime (max-retention) conversion-action totals."""
import argparse, json, os, time, urllib.error, urllib.parse, urllib.request
BASE = "https://googleads.googleapis.com"


def mint(key_path):
    import jwt
    key = json.load(open(key_path)); now = int(time.time())
    c = {"iss": key["client_email"], "scope": "https://www.googleapis.com/auth/adwords",
         "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600}
    a = jwt.encode(c, key["private_key"], algorithm="RS256")
    data = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": a}).encode()
    return json.load(urllib.request.urlopen(urllib.request.Request(
        "https://oauth2.googleapis.com/token", data=data)))["access_token"]


def run(tok, ver, cid, name, q, outdir):
    req = urllib.request.Request(f"{BASE}/{ver}/customers/{cid}/googleAds:searchStream",
        data=json.dumps({"query": q}).encode(),
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}, method="POST")
    try:
        st, body = 200, json.loads(urllib.request.urlopen(req).read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            st, body = e.code, json.loads(raw)
        except json.JSONDecodeError:
            st, body = e.code, {"_raw": raw[:400]}
    rows = [r for b in body for r in b.get("results", [])] if st == 200 else []
    json.dump({"query": q, "http_status": st, "response": body},
              open(os.path.join(outdir, f"q_{name}.json"), "w"), indent=1)
    msg = ""
    if st != 200:
        try:
            msg = body[0]["error"]["details"][0]["errors"][0].get("message", "")[:160]
        except Exception:
            msg = json.dumps(body)[:160]
    print(f"QUERY {name}: http={st} rows={len(rows)} {msg}")


Q = {
 "conv_lifetime": """SELECT segments.conversion_action_name, segments.conversion_action,
    metrics.all_conversions, metrics.conversions, metrics.all_conversions_value
    FROM campaign
    WHERE segments.date BETWEEN '2023-11-01' AND '2026-11-20'""",
}
ap = argparse.ArgumentParser()
ap.add_argument("--key", default="/srv/nov18/creds/clientco-marketing-key.json")
ap.add_argument("--customer", default="REDACTED")
ap.add_argument("--version", default="v26")
ap.add_argument("--outdir", default="/root/darpa-research/google-ads/evidence-nov20")
a = ap.parse_args()
tok = mint(a.key)
os.makedirs(a.outdir, exist_ok=True)
for n, q in Q.items():
    run(tok, a.version, a.customer, n, q, a.outdir)

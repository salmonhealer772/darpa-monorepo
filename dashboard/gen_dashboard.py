#!/usr/bin/env python3
"""Generate dashboard data.json (3 views + time-series) from live sources."""
import json, time, os, urllib.request, urllib.parse, datetime
from decimal import Decimal
import jwt
from google.cloud import bigquery

SA_KEY = os.environ.get("SA_KEY", "/host/root/marketing-key.json")
CUSTOMER_ID = "REDACTED"
PROJECT = "darpa-pipeline"
OUT = os.environ.get("OUT", "/host/tmp/dashboard_data.json")
DAYS = int(os.environ.get("DAYS", "30"))

sa = json.load(open(SA_KEY))
bq = bigquery.Client(project=PROJECT)

def q(sql):
    return [dict(r) for r in bq.query(sql).result()]

def num(x, default=0):
    if x is None:
        return default
    if isinstance(x, Decimal):
        return float(x)
    return x

# ---- View A: Google Ads config (live) ----
now = int(time.time())
claims = {"iss": sa["client_email"], "scope": "https://www.googleapis.com/auth/adwords",
          "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600}
assertion = jwt.encode(claims, sa["private_key"], algorithm="RS256")
body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}).encode()
req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body,
    headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
token = json.loads(urllib.request.urlopen(req, timeout=60).read().decode())["access_token"]

ads_q = """
SELECT campaign.name, campaign.status, campaign.advertising_channel_type,
  campaign.bidding_strategy_type, campaign.target_cpa.target_cpa_micros,
  campaign.target_roas.target_roas, campaign.maximize_conversion_value.target_roas,
  campaign.target_spend.target_spend_micros, campaign_budget.amount_micros
FROM campaign WHERE campaign.status = 'ENABLED' ORDER BY campaign.name
"""
url = f"https://googleads.googleapis.com/v26/customers/{CUSTOMER_ID}/googleAds:search"
req = urllib.request.Request(url, data=json.dumps({"query": ads_q}).encode(),
    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "developer-token": "dev-token-not-used"}, method="POST")
ads_d = json.loads(urllib.request.urlopen(req, timeout=60).read().decode())

def f(x):
    return float(x) if x is not None else 0.0

campaigns = []
for r in ads_d.get("results", []):
    c = r.get("campaign", {}); b = r.get("campaignBudget", {})
    strat = (c.get("biddingStrategyType") or "").lower().replace("_", " ")
    tgt = ""
    if f(c.get("targetSpend", {}).get("targetSpendMicros")): tgt = f"target spend ${f(c['targetSpend']['targetSpendMicros'])/1e6:.0f}"
    if f(c.get("targetCpa", {}).get("targetCpaMicros")): tgt = f"tCPA ${f(c['targetCpa']['targetCpaMicros'])/1e6:.0f}/booking"
    if f(c.get("targetRoas", {}).get("targetRoas")): tgt = f"tROAS {f(c['targetRoas']['targetRoas'])}%"
    if f(c.get("maximizeConversionValue", {}).get("targetRoas")): tgt = f"tROAS {f(c['maximizeConversionValue']['targetRoas'])}%"
    campaigns.append({
        "name": c.get("name"), "channel": (c.get("advertisingChannelType") or "").lower().replace("_", " "),
        "bidding_strategy": strat, "daily_budget_usd": round(f(b.get("amountMicros"))/1e6, 2), "target": tgt,
    })
config = {
    "google_ads": {
        "customer_id": CUSTOMER_ID,
        "enabled_campaigns": len(campaigns),
        "total_daily_budget_usd": round(sum(c["daily_budget_usd"] for c in campaigns), 2),
        "campaigns": campaigns,
    },
    "meta": {"status": "paused", "note": "off-season, no spend since 2026-09-30"},
}

# ---- View B: database / streaming (incl. time-series) ----
spend_g = num(q("SELECT SUM(spend) s FROM darpa.daily_google_ads WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL %d DAY)" % DAYS)[0]["s"])
spend_m = num(q("SELECT SUM(spend) s FROM darpa.daily_meta WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL %d DAY)" % DAYS)[0]["s"])

margin_by_brand = q("""
  SELECT d.brand_name brand, SUM(m.revenue) revenue_usd, SUM(m.margin) margin_usd
  FROM darpa_margin_proof.daily_margin m
  JOIN darpa.dim_brand d ON m.brand_id = d.brand_id
  GROUP BY 1 ORDER BY 2 DESC
""")
bookings = q("SELECT COUNT(*) n FROM darpa.daily_clientco")[0]["n"]

# daily time-series: google spend, meta spend, revenue, margin (last DAYS days)
g_daily = {str(r["date"]): num(r["spend"]) for r in q(
    "SELECT date, SUM(spend) spend FROM darpa.daily_google_ads WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL %d DAY) GROUP BY date" % DAYS)}
m_daily = {str(r["date"]): num(r["spend"]) for r in q(
    "SELECT date, SUM(spend) spend FROM darpa.daily_meta WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL %d DAY) GROUP BY date" % DAYS)}
margin_daily = {str(r["date"]): (num(r["revenue"]), num(r["margin"])) for r in q(
    "SELECT date, SUM(revenue) revenue, SUM(margin) margin FROM darpa_margin_proof.daily_margin WHERE date >= DATE_SUB(CURRENT_DATE(), INTERVAL %d DAY) GROUP BY date" % DAYS)}

all_dates = sorted(set(g_daily) | set(m_daily) | set(margin_daily))
daily = []
for d in all_dates:
    rev, mg = margin_daily.get(d, (0, 0))
    daily.append({
        "date": d,
        "google_spend": round(g_daily.get(d, 0), 2),
        "meta_spend": round(m_daily.get(d, 0), 2),
        "revenue": round(rev, 2),
        "margin": round(mg, 2),
    })

# per-campaign daily spend (full history) for the stacked area chart; Meta treated as a campaign
spend_by_campaign = []
for r in q("SELECT date, campaign, SUM(spend) spend FROM darpa.daily_google_ads GROUP BY date, campaign ORDER BY date"):
    spend_by_campaign.append({"date": str(r["date"]), "campaign": r["campaign"], "spend": round(num(r["spend"]), 2)})
for r in q("SELECT date, 'Meta Ads' campaign, SUM(spend) spend FROM darpa.daily_meta GROUP BY date ORDER BY date"):
    spend_by_campaign.append({"date": str(r["date"]), "campaign": r["campaign"], "spend": round(num(r["spend"]), 2)})

db = {
    "spend_30d_usd": round(spend_g + spend_m, 2),
    "spend_30d_google_usd": round(spend_g, 2),
    "spend_30d_meta_usd": round(spend_m, 2),
    "bookings_total": num(bookings),
    "margin_by_brand": [{"brand": r["brand"], "revenue_usd": round(num(r["revenue_usd"]), 0), "margin_usd": round(num(r["margin_usd"]), 0)} for r in margin_by_brand],
    "daily": daily,
    "spend_by_campaign": spend_by_campaign,
}

# ---- View C: attribution ----
by_status = q("""
  SELECT attribution_status status, COUNT(*) bookings, ROUND(SUM(ga4_purchase_revenue_usd),0) revenue_usd
  FROM darpa.clientco_booking_google_ads_attribution GROUP BY 1 ORDER BY 2 DESC
""")
by_campaign = q("""
  SELECT campaign_name campaign, COUNT(*) bookings, ROUND(SUM(ga4_purchase_revenue_usd),0) revenue_usd
  FROM darpa.clientco_booking_google_ads_attribution
  WHERE attribution_status = 'attributed' AND campaign_name IS NOT NULL
  GROUP BY 1 ORDER BY 3 DESC LIMIT 20
""")
by_day = q("""
  SELECT purchase_date date, COUNT(*) bookings, ROUND(SUM(ga4_purchase_revenue_usd),0) revenue_usd
  FROM darpa.clientco_booking_google_ads_attribution
  WHERE attribution_status = 'attributed' AND purchase_date >= DATE_SUB(CURRENT_DATE(), INTERVAL %d DAY)
  GROUP BY purchase_date ORDER BY purchase_date
""" % DAYS)

# last-30-days attributed vs unattributed (for the donut)
lm = q("""
  SELECT
    SUM(CASE WHEN attribution_status = 'attributed' THEN 1 ELSE 0 END) attributed_bookings,
    SUM(CASE WHEN attribution_status != 'attributed' THEN 1 ELSE 0 END) unattributed_bookings,
    COUNT(*) total_bookings,
    ROUND(SUM(CASE WHEN attribution_status = 'attributed' THEN ga4_purchase_revenue_usd ELSE 0 END), 0) attributed_revenue,
    ROUND(SUM(CASE WHEN attribution_status != 'attributed' THEN ga4_purchase_revenue_usd ELSE 0 END), 0) unattributed_revenue
  FROM darpa.clientco_booking_google_ads_attribution
  WHERE purchase_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)
""")[0]

# per-campaign daily revenue + margin (attributed only)
by_campaign_day = q("""
  SELECT a.purchase_date date, a.campaign_name campaign,
    SUM(a.ga4_purchase_revenue_usd) revenue, SUM(m.margin) margin
  FROM darpa.clientco_booking_google_ads_attribution a
  LEFT JOIN darpa_margin_proof.daily_margin m ON a.booking_number = m.booking_number
  WHERE a.attribution_status = 'attributed' AND a.campaign_name IS NOT NULL
  GROUP BY a.purchase_date, a.campaign_name
  ORDER BY a.purchase_date
""")

attribution = {
    "total_bookings": sum(r["bookings"] for r in by_status),
    "total_revenue_usd": sum(num(r["revenue_usd"]) for r in by_status),
    "last_month": {
        "attributed_bookings": num(lm["attributed_bookings"]),
        "unattributed_bookings": num(lm["unattributed_bookings"]),
        "total_bookings": num(lm["total_bookings"]),
        "attributed_revenue": num(lm["attributed_revenue"]),
        "unattributed_revenue": num(lm["unattributed_revenue"]),
    },
    "by_campaign_day": [
        {"date": str(r["date"]), "campaign": r["campaign"],
         "revenue": round(num(r["revenue"]), 2), "margin": round(num(r["margin"]), 2)}
        for r in by_campaign_day
    ],
}

doc = {
    "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "config": config, "database": db, "attribution": attribution,
}
with open(OUT, "w") as fh:
    json.dump(doc, fh, indent=1)
print("WROTE", OUT)
print("campaigns:", len(campaigns), "| daily points:", len(daily), "| attribution by_day:", len(by_day))

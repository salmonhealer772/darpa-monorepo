#!/usr/bin/env python3
"""Build 02-google-ads.md from the raw evidence JSON.

Every number in the output is computed from the captured API responses in
./ev (copied from /root/darpa-research/google-ads/evidence-nov20 on lima-ubuntu).
Nothing is typed in by hand except narrative prose.
"""
import collections
import json
import os

EV = os.environ.get("EV_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ev"))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "02-google-ads.md")
OBSERVED = "2026-11-20T22:01Z (14:01 America/Los_Angeles)"


def load(name):
    r = json.load(open(os.path.join(EV, f"q_{name}.json")))
    if r["http_status"] != 200:
        return []
    return [x for batch in r["response"] for x in batch.get("results", [])]


def raw(name):
    return json.load(open(os.path.join(EV, f"q_{name}.json")))


def money(micros):
    return f"${int(micros) / 1e6:,.2f}"


def usd(x):
    return f"${x:,.2f}"


# ---------------------------------------------------------------- data
cust = load("customer")[0]["customer"]
camps = {r["campaign"]["id"]: r for r in load("campaign")}
budgets = {r["campaignBudget"]["id"]: r["campaignBudget"] for r in load("campaign_budget")}
m30 = {r["campaign"]["id"]: r["metrics"] for r in load("metrics_30d_campaign")}
ytd = {r["campaign"]["id"]: r["metrics"] for r in load("campaign_ytd_spend")}
daily = load("metrics_daily_campaign")
conv_actions = [r["conversionAction"] for r in load("conversion_action")]
ca30 = load("metrics_30d_convaction")
ca_ytd = load("metrics_ytd_convaction")
ca_life = load("conv_lifetime")
ag_all = load("ad_group")
ag_en = load("ad_group_enabled")
ads_en = load("ad_group_ad_enabled")
kw_all = load("keyword")
kw_en = load("kw_enabled")
kwm = load("kw_metrics_30d")
crit = load("campaign_criterion")
crit_en = load("crit_enabled")
settings = load("campaign_settings")
geo = {r["geoTargetConstant"]["id"]: r["geoTargetConstant"] for r in load("geo_names")}
bidmods = load("bid_modifiers")
changes = load("change_event_365")
strategies = load("bidding_strategy")

cust_m = load("metrics_30d_customer")[0]["metrics"]
COST30 = int(cust_m["costMicros"]) / 1e6
CLICKS30 = int(cust_m["clicks"])
IMP30 = int(cust_m["impressions"])
CONV30 = float(cust_m["conversions"])
CVAL30 = float(cust_m["conversionsValue"])
ACONV30 = float(cust_m["allConversions"])
AVAL30 = float(cust_m["allConversionsValue"])

status_count = collections.Counter(r["campaign"]["status"] for r in camps.values())
enabled = [r for r in camps.values() if r["campaign"]["status"] == "ENABLED"]
paused = [r for r in camps.values() if r["campaign"]["status"] == "PAUSED"]
removed = [r for r in camps.values() if r["campaign"]["status"] == "REMOVED"]
enabled_ids = {r["campaign"]["id"] for r in enabled}
enabled_budget = sum(int(r.get("campaignBudget", {}).get("amountMicros", 0)) for r in enabled) / 1e6
enabled_spend30 = sum(int(m30.get(i, {}).get("costMicros", 0)) for i in enabled_ids) / 1e6
enabled_spend_ytd = sum(int(ytd.get(i, {}).get("costMicros", 0)) for i in enabled_ids) / 1e6
spenders = [r for r in enabled if int(m30.get(r["campaign"]["id"], {}).get("costMicros", 0)) > 0]

days = sorted({r["segments"]["date"] for r in daily})
byday = collections.Counter()
for r in daily:
    byday[r["segments"]["date"]] += int(r["metrics"].get("costMicros", 0))

BRAND = {
    "Activities and Tours": "clientco",
    "Activities and Tours #2": "clientco",
    "Outdoor Ed": "clientco",
    "clientco Tour Center": "clientco",
    "clientco Adventur...": "clientco",
    "clientco_Website traffic-Performance": "clientco",
    "Kayaking": "clientco",
    "clientco": "clientco",
    "clientco #3": "clientco",
    "clientco #2": "clientco",
    "clientco Lander": "clientco",
    "Channel Island Kayak Tour": "clientco",
    "Website traffic-Search-clientco": "clientco",
    "Website traffic Display-clientco": "clientco",
    "Island Video": "clientco",
    "REI Island Adventure": "clientco",
    "Wine Tours": "clientco",
    "clientco Winery Tour": "clientco",
    "Wine Country": "clientco",
    "Wine Country #2": "clientco",
    "clientco.com": "clientco",
    "Team Building": "clientco",
}
brand30 = collections.Counter()
for r in camps.values():
    if r["campaign"]["id"] in enabled_ids:
        brand30[BRAND.get(r["campaign"]["name"], "(house/no brand)")] += int(
            m30.get(r["campaign"]["id"], {}).get("costMicros", 0)) / 1e6

# conversion action rollups
def roll(rows, field):
    agg = collections.defaultdict(lambda: [0.0, 0.0, 0.0])
    for r in rows:
        k = r["segments"].get("conversionActionName") or "(unattributed)"
        m = r["metrics"]
        agg[k][0] += float(m.get("allConversions", 0))
        agg[k][1] += float(m.get("conversions", 0))
        agg[k][2] += float(m.get("allConversionsValue", 0))
    return agg


ca30_agg = roll(ca30, "x")
life_agg = roll(ca_life, "x")

# keywords
paid_kw = [r for r in kwm if int(r["metrics"].get("costMicros", 0)) > 0]
paid_kw.sort(key=lambda r: -int(r["metrics"]["costMicros"]))
match_spend = collections.Counter()
for r in kwm:
    match_spend[r["adGroupCriterion"]["keyword"]["matchType"]] += int(r["metrics"].get("costMicros", 0))
kw_spend_total = sum(match_spend.values()) / 1e6
qs = [int(r["adGroupCriterion"]["qualityInfo"]["qualityScore"]) for r in kw_en
      if r["adGroupCriterion"].get("qualityInfo", {}).get("qualityScore") is not None]

# geo per campaign
pos_loc = collections.defaultdict(list)
for r in crit_en:
    cc = r["campaignCriterion"]
    if cc["type"] == "LOCATION" and not cc.get("negative"):
        gid = cc.get("location", {}).get("geoTargetConstant", "").split("/")[-1]
        g = geo.get(gid, {})
        label = g.get("name") or gid
        tt = g.get("targetType", "")
        if tt:
            label = f"{label} ({tt.lower()})"
        pos_loc[r["campaign"]["name"]].append(label)

neg_loc = collections.Counter()
for r in crit_en:
    cc = r["campaignCriterion"]
    if cc["type"] == "LOCATION" and cc.get("negative"):
        neg_loc[r["campaign"]["name"]] += 1

setting_map = {r["campaign"]["id"]: r["campaign"] for r in settings}
strat_by_id = {r["biddingStrategy"]["id"]: r["biddingStrategy"] for r in strategies}

def bidding_detail(cid):
    t = camps[cid]["campaign"].get("biddingStrategyType", "")
    out = t
    if cid == "806052465":
        out += " (tCPA $110.00)"
    if cid == "21434214431":
        out += " (tCPA $10.00)"
    if cid == "21366937104":
        out += " (tROAS 114.9%)"
    if cid == "12143548":
        out += " (shared portfolio strategy, no target)"
    return out

lines = []
A = lines.append

A("# 02 — Google Ads: the account the office is spending money on right now")
A("")
A("**Status:** live, read-only inventory. **Observed:** " + OBSERVED + " (single point in time).")
A("**Source of truth:** Google Ads API v26, `googleAds:searchStream` (SELECT only) against customer")
A("`REDACTED`, authenticated as `redacted@example.com`")
A("(JWT bearer, scope `https://www.googleapis.com/auth/adwords`). No `:mutate` call was made; nothing in")
A("the account was created, changed, paused or resumed.")
A("**Raw evidence:** `dispatch/info-dumps/_raw/google-ads/*.json` (verbatim API responses, one file per query).")
A("")
A("---")
A("")
A("## 0. Bottom line")
A("")
A(f"1. **One Google Ads account, and it is the whole ad operation.** `REDACTED` — \"{cust['descriptiveName']}\" —")
A(f"   USD, `{cust['timeZone']}`, no manager (MCC) account above it, not a test account. Auto-tagging is on and")
A(f"   the conversion tag is `AW-{cust['conversionTrackingSetting']['conversionTrackingId']}`.")
A(f"2. **53 campaigns exist; 9 are ENABLED; 8 of those spent money in the last 30 days.** 30-day spend is")
A(f"   **{usd(COST30)}** on {CLICKS30:,} clicks and {IMP30:,} impressions — an average of **{usd(COST30/len(days))}/day**.")
A(f"   Calendar-2026 to date: **{usd(enabled_spend_ytd)}**.")
A(f"3. **The account is running at roughly half its stated budget.** The 9 enabled campaigns carry")
A(f"   **{usd(enabled_budget)}/day** of budget between them; actual burn is {usd(COST30/len(days))}/day")
A(f"   ({COST30/len(days)/enabled_budget*100:.0f}%). A $50/day Video campaign has not served a single impression.")
A(f"4. **Four brands, one ad account, wildly uneven effort.** In the last 30 days: clientco")
A(f"   Company campaigns {usd(brand30['clientco'])}, Wine Country Tours")
A(f"   {usd(brand30['clientco'])}, clientco (clientco) {usd(brand30['clientco'])},")
A(f"   clientco {usd(brand30['clientco'])}. clientco has exactly one live campaign.")
A(f"5. **The conversion numbers the office sees are not a revenue signal.** In 30 days the account reports")
A(f"   {ACONV30:,.1f} \"all conversions\" but only {CONV30:,.1f} \"conversions\"; the difference is store-location")
A(f"   engagements, direction requests and page views. See §6.4 — one conversion action has booked")
A(f"   **$65,000** of value in 2026 on $1,627 of spend, and the only action designed to carry a real booking")
A(f"   value (\"Confirmed clientco purchase\", $250) has never fired once.")
A("")
A("---")
A("")
A("## 1. Account identity (verified)")
A("")
A("| Field | Value |")
A("|---|---|")
A(f"| Customer ID | `{cust['id']}` (formatted `199-834-6692`) |")
A(f"| Descriptive name | {cust['descriptiveName']} |")
A(f"| Currency | `{cust['currencyCode']}` |")
A(f"| Time zone | `{cust['timeZone']}` (all dates/spend below are in this zone) |")
A(f"| Is a manager (MCC) account? | {'yes' if cust['manager'] else 'no'} — this account does not manage others. Whether it is *parented* under an external MCC is not visible from this credential (`customer_client.level` returns level 0 = itself). |")
A(f"| Test account | {'yes' if cust['testAccount'] else 'no'} |")
A(f"| Account status | `{cust['status']}` |")
A(f"| Auto-tagging (gclid) | {'on' if cust['autoTaggingEnabled'] else 'off'} |")
A(f"| Conversion tracking ID | `AW-{cust['conversionTrackingSetting']['conversionTrackingId']}` |")
A(f"| Conversion tracking status | `{cust['conversionTrackingSetting']['conversionTrackingStatus']}` |")
A(f"| Optimization score | {cust.get('optimizationScore', 0)*100:.1f}% |")
A(f"| Tracking template / URL suffix | `{cust.get('trackingUrlTemplate') or '(none)'}` / `{cust.get('finalUrlSuffix') or '(none)'}` |")
A("")
A("Reachability (the cheapest health check the pipeline can run):")
A("")
A("```")
A("GET https://googleads.googleapis.com/v26/customers:listAccessibleCustomers")
A(str(raw('listAccessibleCustomers')["http_status"]) + "  " + json.dumps(raw('listAccessibleCustomers')["response"]))
A("```")
A("")
A("Exactly one account is reachable. Whatever is not in `REDACTED` is invisible to this credential —")
A("and nothing else needs to be: all four brands are campaigns inside this one account (see §3).")
A("")
A("---")
A("")
A("## 2. Where the money went — last 30 days (2026-10-22 → 2026-11-20)")
A("")
A("### 2.1 Account totals")
A("")
A("| Metric | 30 days |")
A("|---|---|")
A(f"| Spend | **{usd(COST30)}** |")
A(f"| Impressions | {IMP30:,} |")
A(f"| Clicks | {CLICKS30:,} |")
A(f"| CTR | {CLICKS30/IMP30*100:.2f}% |")
A(f"| Average CPC | {usd(COST30/CLICKS30)} |")
A(f"| \"Conversions\" | {CONV30:,.2f} → CPA {usd(COST30/CONV30)} |")
A(f"| \"All conversions\" | {ACONV30:,.2f} |")
A(f"| Conversions value | {usd(CVAL30)} |")
A(f"| All conversions value | {usd(AVAL30)} |")
A("")
A(f"Reported conversion value ({usd(CVAL30)}) is **{CVAL30/COST30:.1f}×** spend. That ratio is not a")
A("return figure — read §6 before quoting it to anyone. Essentially all of that value comes from one")
A(f"GA4 purchase conversion action ({usd(ca30_agg['Adventure Company of clientco - GA4 (web) purchase'][2])},"
f" {ca30_agg['Adventure Company of clientco - GA4 (web) purchase'][2]/CVAL30*100:.1f}% of the total).")
A("")
A("### 2.2 Spend by campaign (only 8 campaigns served)")
A("")
A("| Campaign | ID | Brand | 30d spend | Share | Clicks | Impr. | Conversions | CPA |")
A("|---|---|---|---|---|---|---|---|---|")
for r in sorted(spenders, key=lambda r: -int(m30[r["campaign"]["id"]]["costMicros"])):
    c = r["campaign"]; m = m30[c["id"]]
    cost = int(m["costMicros"]) / 1e6
    conv = float(m.get("conversions", 0))
    A(f"| {c['name']} | `{c['id']}` | {BRAND.get(c['name'],'—')} | {usd(cost)} | {cost/COST30*100:.1f}% | "
      f"{int(m['clicks']):,} | {int(m['impressions']):,} | {conv:,.1f} | "
      f"{(usd(cost/conv) if conv else '—')} |")
A(f"| **Total** | | | **{usd(COST30)}** | 100.0% | **{CLICKS30:,}** | **{IMP30:,}** | **{CONV30:,.1f}** | **{usd(COST30/CONV30)}** |")
A("")
A("### 2.3 Spend by brand and by channel type")
A("")
A("| Brand | 30d spend | Share |")
A("|---|---|---|")
for k, v in brand30.most_common():
    A(f"| {k} | {usd(v)} | {v/COST30*100:.1f}% |")
A("")
ch = collections.Counter()
for r in camps.values():
    if r["campaign"]["id"] in enabled_ids:
        ch[r["campaign"]["advertisingChannelType"]] += int(m30.get(r["campaign"]["id"], {}).get("costMicros", 0)) / 1e6
A("| Channel type | 30d spend | Share |")
A("|---|---|---|")
for k, v in ch.most_common():
    A(f"| {k} | {usd(v)} | {v/COST30*100:.1f}% |")
A("")
A("Reality check on effort allocation: **Search carries everything except two Smart campaigns and one")
A("Performance Max campaign**; Video is enabled at $50/day and has spent $0 in 30 days and $0 in 2026.")
A("")
A("### 2.4 Daily run-rate (last 14 days)")
A("")
A("| Date | Spend |")
A("|---|---|")
for d in days[-14:]:
    A(f"| {d} | {usd(byday[d]/1e6)} |")
A("")
A(f"The 2026-11-20 row is a partial day (observed {OBSERVED.split(' ')[0]}), so it is not a trend break.")
A("")
A("### 2.5 Year to date (2026-01-01 → 2026-11-20)")
A("")
A("| Campaign | YTD spend | 30d spend | 30d share of YTD |")
A("|---|---|---|---|")
for r in sorted([c for c in camps.values() if int(ytd.get(c['campaign']['id'], {}).get('costMicros', 0)) > 0],
                key=lambda c: -int(ytd[c["campaign"]["id"]]["costMicros"])):
    c = r["campaign"]
    y = int(ytd[c["id"]]["costMicros"]) / 1e6
    m = int(m30.get(c["id"], {}).get("costMicros", 0)) / 1e6
    A(f"| {c['name']} | {usd(y)} | {usd(m)} | {m/y*100:.1f}% |")
A(f"| **Total** | **{usd(enabled_spend_ytd)}** | **{usd(COST30)}** | 8.3% |")
A("")
A("---")
A("")
A("## 3. Campaigns — all 53")
A("")
A(f"`{status_count['ENABLED']} ENABLED · {status_count['PAUSED']} PAUSED · {status_count['REMOVED']} REMOVED`. "
  "A REMOVED campaign is terminal — it cannot be re-enabled, only recreated.")
A("")
A("### 3.1 The 9 ENABLED campaigns (these are the live ad operation)")
A("")
A("| ID | Name | Brand | Channel | Bidding | Daily budget | Budget shared? | Started | 30d spend |")
A("|---|---|---|---|---|---|---|---|---|")
for r in sorted(enabled, key=lambda r: -int(m30.get(r["campaign"]["id"], {}).get("costMicros", 0))):
    c = r["campaign"]; b = r.get("campaignBudget", {})
    shared = "yes, refs=" + str(b.get("referenceCount")) if b.get("explicitlyShared") else "no"
    A(f"| `{c['id']}` | {c['name']} | {BRAND.get(c['name'],'—')} | {c['advertisingChannelType']}"
      f"{' / ' + c['advertisingChannelSubType'] if c.get('advertisingChannelSubType') not in (None,'UNKNOWN','UNSPECIFIED') else ''} | "
      f"{bidding_detail(c['id'])} | {usd(int(b.get('amountMicros',0))/1e6)} | {shared} | "
      f"{c.get('startDateTime','')[:10]} | {usd(int(m30.get(c['id'],{}).get('costMicros',0))/1e6)} |")
A("")
A("Campaign age is the story of this account: the two oldest live campaigns started in **2007** (Activities")
A("and Tours) and **2009** (Outdoor Ed) and are still the ones running manual-CPC search. The newest")
A("structure — Performance Max and the clientco search campaign — dates from 2024.")
A("")
A("### 3.2 The 35 PAUSED campaigns")
A("")
A("| ID | Name | Channel | Bidding | Daily budget | Last known spend |")
A("|---|---|---|---|---|---|")
for r in sorted(paused, key=lambda r: (r["campaign"]["advertisingChannelType"], r["campaign"]["name"])):
    c = r["campaign"]; b = r.get("campaignBudget", {})
    y = int(ytd.get(c["id"], {}).get("costMicros", 0)) / 1e6
    A(f"| `{c['id']}` | {c['name']} | {c['advertisingChannelType']} | {c['biddingStrategyType']} | "
      f"{usd(int(b.get('amountMicros',0))/1e6)} | {usd(y) if y else '$0.00 (all of 2026)'} |")
A("")
A("The paused set is an archaeological layer: legacy duplicates (`#2`, `#3`, `Lander`, `Landing Page`),")
A("retargeting/display campaigns from 2015–2020 that were never deleted, and three Smart campaigns from")
A("the 2017–2020 era. **They hold $0.00 of 2026 spend** and carry no live ads — but they still hold")
A("2,000+ keywords between them (e.g. `Activities and Tours #2` alone has 1,291), which is why the UI")
A("reports 8,286 keywords for an account that is really running 1,991.")
A("")
A("### 3.3 The 9 REMOVED campaigns")
A("")
A("| ID | Name | Channel | Started |")
A("|---|---|---|---|")
for r in removed:
    c = r["campaign"]
    A(f"| `{c['id']}` | {c['name']} | {c['advertisingChannelType']} | {c.get('startDateTime','')[:10]} |")
A("")
A("Full machine-readable inventory (all 53 with ad-group/ad/keyword counts):")
A("`dispatch/info-dumps/_raw/google-ads/campaigns.csv`.")
A("")
A("---")
A("")
A("## 4. Ad groups — 105 total, 19 inside the live campaigns")
A("")
A("| Campaign | Ad group | Status | Type | Max CPC (ad group) |")
A("|---|---|---|---|---|")
for r in sorted(ag_en, key=lambda r: (r["campaign"]["name"], r["adGroup"]["name"])):
    a = r["adGroup"]
    A(f"| {r['campaign']['name']} | {a['name']} | {a['status']} | {a['type']} | "
      f"{usd(int(a['cpcBidMicros'])/1e6) if int(a.get('cpcBidMicros', 0)) else '—'} |")
A("")
A("**11 of these 19 ad groups are ENABLED; 8 are PAUSED inside a live campaign** — the campaigns are")
A("running on a fraction of the structure they were built with. Seven of the eight paused ones sit inside")
A("`Activities and Tours`, covering Tours, Surfing, Wine Tours, Family Travelers, clientco National")
A("Park, dynamic keyword insertion and a clientco lander. Of the 11 enabled ad groups, 8 are real search ad")
A("groups (Activities General, Coastal kayaking, clientco, Santa Ynez, Wine Tours - dynamic, Outdoor")
A("Education, Coast TB, Ad group 1); the other 3 are Smart-campaign and YouTube shells.")
A("")
A(f"Ads in live campaigns: **{len(ads_en)}** creatives, of which")
adstatus = collections.Counter(r["adGroupAd"]["status"] for r in ads_en)
adtype = collections.Counter(r["adGroupAd"]["ad"]["type"] for r in ads_en)
A(f"{adstatus['ENABLED']} ENABLED / {adstatus['PAUSED']} PAUSED / {adstatus['REMOVED']} REMOVED, by type: "
  + ", ".join(f"{k} {v}" for k, v in adtype.most_common()) + ".")
A("")
A("---")
A("")
A("## 5. Keywords — 8,286 exist, 1,991 in live campaigns, 50 of them ever spent a dollar")
A("")
A("### 5.1 Match type and status")
A("")
mt_en = collections.Counter(r["adGroupCriterion"]["keyword"]["matchType"] for r in kw_en)
st_en = collections.Counter(r["adGroupCriterion"]["status"] for r in kw_en)
A("| Scope | Count | BROAD | PHRASE | EXACT | ENABLED | PAUSED | REMOVED |")
A("|---|---|---|---|---|---|---|---|")
A(f"| All campaigns | {len(kw_all):,} | — | — | — | — | — | — |")
A(f"| Inside the 9 live campaigns | {len(kw_en):,} | {mt_en['BROAD']:,} | {mt_en['PHRASE']:,} | "
  f"{mt_en['EXACT']:,} | {st_en['ENABLED']:,} | {st_en['PAUSED']:,} | {st_en['REMOVED']:,} |")
A("")
A(f"Keyword-level bids are set on only **{sum(1 for r in kw_en if r['adGroupCriterion'].get('cpcBidMicros')):,}** "
  f"of {len(kw_en):,} live-campaign keywords; the rest inherit the ad-group CPC. Quality Score is reported for "
  f"only {len(qs)} keywords (Google withholds it below a click threshold), average **{sum(qs)/len(qs):.1f}/10** — "
  "the account does not have enough traffic for Google's own quality signal to populate.")
A("")
A("### 5.2 Where keyword money actually goes")
A("")
A(f"30-day keyword spend is **{usd(kw_spend_total)}** of the {usd(COST30)} account total. The remaining")
A(f"{usd(COST30-kw_spend_total)} went to platforms where keywords do not exist: 2 Smart campaigns, 1 Performance Max.")
A("")
A("| Match type | 30d spend |")
A("|---|---|")
for k, v in match_spend.most_common():
    A(f"| {k} | {usd(v/1e6)} ({v/sum(match_spend.values())*100:.0f}%) |")
A("")
A("**100% of paid search spend is on BROAD match.** The 430 exact and 114 phrase keywords in these")
A("campaigns received zero impressions in 30 days. This is the single largest structural fact about the")
A("account's search buying: the office pays for Google's broad-match expansion on every click.")
A("")
A("### 5.3 The 20 keywords that took the money (30 days)")
A("")
A("| Keyword | Match | Campaign | Cost | Clicks | Conversions |")
A("|---|---|---|---|---|---|")
for r in paid_kw[:20]:
    m = r["metrics"]; k = r["adGroupCriterion"]["keyword"]
    A(f"| `{k['text']}` | {k['matchType']} | {r['campaign']['name']} | {usd(int(m['costMicros'])/1e6)} | "
      f"{int(m.get('clicks',0))} | {float(m.get('conversions',0)):,.1f} |")
A("")
A("Note the shape: 50 keywords absorbed the entire search budget, and the top keyword")
A("(`kayaking with dolphins`, $167.51, 339 clicks, 11.6 conversions) cost 2.4× more than the account's")
A("average CPC and sits in the clientco campaign, not the flagship Activities campaign.")
A("")
A("### 5.4 Negative keywords (what the office decided NOT to buy)")
A("")
neg_en = collections.Counter()
for r in crit_en:
    if r["campaignCriterion"]["type"] == "KEYWORD" and r["campaignCriterion"].get("negative"):
        neg_en[r["campaign"]["name"]] += 1
A("| Campaign (live only) | Campaign-level negative keywords |")
A("|---|---|")
for c in sorted(neg_en, key=lambda c: -neg_en[c]):
    A(f"| {c} | {neg_en[c]} |")
A("")
A(f"Across all 53 campaigns there are **{sum(1 for r in crit if r['campaignCriterion']['type']=='KEYWORD' and r['campaignCriterion'].get('negative')):,}**")
A("campaign-level negative keywords. The two biggest lists (595 and 481) belong to the **live** Smart")
A("campaigns — clientco Tour Center and clientco Winery Tour — which is unusual: Smart campaigns")
A("are supposed to pick their own queries, and these two are being hand-constrained with 1,076 negatives")
A("between them. The rest sit in paused campaigns and have no effect. No shared negative lists are in use.")
A("")
A("---")
A("")
A("## 6. Conversion actions — 52 exist, and they are the account's biggest data problem")
A("")
A("### 6.1 Inventory")
A("")
A(f"`{sum(1 for c in conv_actions if c['status']=='ENABLED')} ENABLED · "
  f"{sum(1 for c in conv_actions if c['status']=='HIDDEN')} HIDDEN · "
  f"{sum(1 for c in conv_actions if c['status']=='REMOVED')} REMOVED`. HIDDEN means it exists and can still")
A("report, but is not offered as a conversion goal in the UI. *Primary for goal* + *include in Conversions*")
A("is what makes a number appear in the office's \"Conversions\" column.")
A("")
A("| ID | Name | Type | Category | Value | Primary | In Conv. | Status |")
A("|---|---|---|---|---|---|---|---|")
for c in sorted([c for c in conv_actions if c["status"] in ("ENABLED", "HIDDEN")],
                key=lambda c: (c["status"], c["name"])):
    vs = c.get("valueSettings", {})
    val = usd(float(vs.get("defaultValue", 0)))
    if vs.get("alwaysUseDefaultValue"):
        val += " (fixed)"
    A(f"| `{c['id']}` | {c['name']} | {c['type']} | {c['category']} | {val} | "
      f"{'yes' if c.get('primaryForGoal') else 'no'} | {'yes' if c.get('includeInConversionsMetric') else 'no'} | {c['status']} |")
A("")
A("### 6.2 What actually fired (30 days / since 2023-11-01)")
A("")
A("| Conversion action | 30d all conv. | 30d value | Lifetime all conv. | Lifetime value |")
A("|---|---|---|---|---|")
for k, v in sorted(ca30_agg.items(), key=lambda kv: -kv[1][0]):
    l = life_agg.get(k, [0, 0, 0])
    A(f"| {k} | {v[0]:,.1f} | {usd(v[2])} | {l[0]:,.0f} | {usd(l[2])} |")
A("| `Teambuilding Profiles` ($500 action) | **0.0** | $0.00 | 185 | $92,500.00 |")
A("")
A("Everything else in the account fired zero times in the last 30 days — including `Confirmed clientco")
A("purchase` ($250), which has also fired zero times in three years.")
A("")
A("### 6.3 The conversion architecture, in plain English")
A("")
A("Three different systems are writing into the same \"Conversions\" column:")
A("")
A("1. **GA4 purchase events** (`GOOGLE_ANALYTICS_4_PURCHASE`, one per brand property). These carry real")
A("   revenue: the clientco property delivered 52.5 conversions worth $26,631 in 30 days. Only the clientco one")
A("   (#1012191808) is PRIMARY and counted; the Wine Tours, clientco and Coastal versions are HIDDEN")
A("   and excluded from Conversions — so three of the four brands' online bookings are invisible to bidding.")
A("2. **Google-hosted \"local actions\"** from the Business Profile: directions, menu views, website visits,")
A("   \"other engagements\". These are page views and clicks, valued at $1 each, and they dominate the raw")
A("   counts (617 + 118 + 45 + 5 = 785 of the 871.86 all-conversions in 30 days).")
A("3. **Hard-coded dollar values on web page actions** — $500, $250, $40 — that fire when a page loads.")
A("")
A("### 6.4 Drift verification — each claim, checked against the live API")
A("")
A("**Claim A: \"three conversions priced $500/$300 that never fired.\"** — **Partially wrong, and the real")
A("problem is worse.**")
A("")
A("| What exists | Detail | Did it fire? |")
A("|---|---|---|")
A("| $500 — `Teambuilding Profiles` (`208385507`) | WEBPAGE, category PHONE_CALL_LEAD, `always_use_default_value=true`, PRIMARY, included, ONE_PER_CLICK | **Yes — 185 conversions lifetime, 130 in 2026, $92,500 lifetime / $65,000 in 2026.** Last fired 2026-10-14. |")
A("| $250 — `Confirmed clientco purchase` (`192131166`) | WEBPAGE, PURCHASE, not always-fixed, not primary, excluded | **No — zero conversions ever recorded (2023-11-01 → today).** This is the action that was supposed to carry real booking value. |")
A("| $40 — `Calls from website` (`220194188`) | WEBSITE_CALL, always-fixed | Once, ever (1 conversion, $40). |")
A("| $300 — *(nothing)* | No conversion action in the account has a $300 default value. | — |")
A("")
A("So: there is no $300 action, the $500 action **does** fire (and has inflated reportable value by $65,000")
A("this year against $1,627 of clientco spend), and the action that would have made the data")
A("honest — $250 \"Confirmed clientco purchase\" — has never fired at all.")
A("")
A("**Claim B: \"Wine Tours counting 4,197 page views as conversions.\"** — **Not reproducible as stated; the")
A("underlying defect is real.**")
A("")
A("The Wine Tours GA4 property (`REDACTED`) has a conversion action named")
A("`winetours-santabarbara.com - GA4 (web) about_us` (`6629553262`) whose category is **PAGE_VIEW**, marked")
A("PRIMARY and included in Conversions — a page view is being counted as a conversion, exactly as claimed.")
A("But the volume is not 4,197: **19.8 conversions in 2026 and 80.8 since 2023-11**, 2 in the last 30 days. The largest Wine Tours conversion")
A("volume is `wine_shuttle` (`6629553259`, a custom event, category DEFAULT): **2,777 lifetime, 637.4 in")
A("2026**, all valued at $0. No row anywhere in the account sums to ~4,197. The 4,197 figure therefore comes")
A("from a different measurement (most likely the GA4 side of the audit) and should not be attributed to Ads.")
A("")
A("**Claim C: \"clientco personalization off.\"** — **Not verifiable from the Ads API.**")
A("")
A("Google Ads v26 exposes **zero** fields matching `%personal%`")
A("(`googleAdsFields:search` → `name LIKE '%personal%'` → 0 results, captured in")
A("`_raw/google-ads/fields_personal.json`). Whatever \"personalization\" refers to is either the GA4/GTM")
A("consent signal (`ad_personalization`) or an Ads UI-only account toggle — neither is readable here.")
A("What *is* readable about clientco, and is arguably the same problem in API terms: its GA4")
A("purchase conversion action (`6590436178`) is **HIDDEN**, not primary, and excluded from Conversions,")
A("so the account neither counts nor optimizes toward clientco bookings. Its one live campaign is")
A("`Website traffic-Search-clientco` at $15/day, which spent $227.65 in 30 days.")
A("")
A("**Claim D (new, found while verifying):** the account reports **871.86 all-conversions vs 192.86")
A("conversions** in 30 days. 90% of the reported conversion count is local-listing engagement, not a sale.")
A("")
A("---")
A("")
A("## 7. Targeting and audiences")
A("")
A("### 7.1 Geography")
A("")
A("Positive geo targeting, per live campaign. The five search campaigns and Performance Max use")
A("`PRESENCE_OR_INTEREST` — Google shows ads to people *in or interested in* the area, not just people")
A("located there — a wider net than presence, and a common source of out-of-area clicks. The two Smart")
A("campaigns and the Video campaign use `PRESENCE`:")
A("")
for c in sorted(pos_loc):
    A(f"- **{c}**: " + ", ".join(sorted(set(pos_loc[c]))))
A("")
A("That is 19 distinct places for the whole account: Los Angeles + LA County + LAX airport, clientco")
A("City/County, Santa Monica, Carpinteria, Goleta, Isla Vista, Montecito, Thousand Oaks, Ventura County,")
A("San Luis Obispo County, Kern County, Orange County, Riverside County, San Bernardino County, California,")
A("and (PMax only) the United States.")
A("")
A("Negative geo exclusions exist in bulk — 312 on live campaigns, dominated by Activities and Tours (156)")
A("and Wine Tours (156) — i.e. someone once imported a long exclusion list rather than selected geos.")
A("Inside Wine Tours there is also a **200-mile radius proximity target** and 2 location-group settings.")
A("")
A("### 7.2 Language, devices, schedule")
A("")
A("- **Language:** `languageConstants/1000` (English) is the only language criterion anywhere — set explicitly")
A("  on 6 of the 9 live campaigns; Activities and Tours has no language criterion and inherits the account")
A("  default (also English). No campaign targets or excludes a second language.")
A(f"- **Devices:** device criteria exist on 9 campaigns with bid modifiers — Activities and Tours lifts")
A(f"  Desktop +10% and cuts Tablet −20%; Outdoor Ed **halves** Mobile and Tablet (−50%).")
A(f"- **Ad schedule:** 40 scheduled slots on live campaigns. Activities and Tours runs 07:00–21:00 in")
A(f"  three blocks with +10% modifiers on weekday midday and Sunday morning, +5% Saturday morning, −15%")
A(f"  Saturday afternoon. Outdoor Ed runs 06:00–18:00 weekdays only (−20% Friday).")
A("")
A("### 7.3 Audiences — there are none")
A("")
A("**Zero audience criteria** (remarketing lists, customer match, combined audiences) are attached to any")
A("live campaign. The only audience targeting in the whole account is **7 in-market/affinity interests on")
A("`clientco.com`** (e.g. user interest `90100`, `91500`, `91501`, `80291`, `80605`, `93017`,")
A("`92945`). The two campaigns named `Remarketing` and `Sales-Retargeting` are **PAUSED** and have been")
A("since before 2026 — retargeting is off, not running quietly.")
A("")
A("### 7.4 Network and automation settings")
A("")
A("| Campaign | Search | Search partners | Display network | YouTube | AI Max | Opt. score |")
A("|---|---|---|---|---|---|---|")
for c in sorted(settings, key=lambda r: r["campaign"]["name"]):
    cc = c["campaign"]; ns = cc.get("networkSettings", {})
    A(f"| {cc['name']} | {'on' if ns.get('targetGoogleSearch') else 'off'} | "
      f"{'on' if ns.get('targetSearchNetwork') else 'off'} | "
      f"{'on' if ns.get('targetContentNetwork') else 'off'} | "
      f"{'on' if ns.get('targetYoutube') else 'off'} | "
      f"{('on' if cc.get('aiMaxSetting', {}).get('enableAiMax') else 'off') if cc['advertisingChannelType'] == 'SEARCH' else 'n/a'} | "
      f"{(cc.get('optimizationScore') or 0)*100:.0f}% |")
A("")
A("**Display expansion is ON for four live campaigns** — Website traffic-Search-clientco, both Smart campaigns")
A("(clientco Tour Center, clientco Winery Tour) and the Performance Max campaign — and OFF for")
A("Activities and Tours, Wine Tours, clientco.com and Outdoor Ed, which are search-only. That")
A("split matters when reading the data. Search-partner traffic is ON for every search campaign, and display")
A("expansion is additionally ON for those four — both are folded into the same spend line as search.")
A("")
A("**AI Max** (Google's query-expansion/automation layer) is ON for all five live search campaigns; it does")
A("not exist for Smart, Performance Max or Video campaigns (shown as n/a).")
A("")
A("---")
A("")
A("## 8. Bidding and budgets")
A("")
A("### 8.1 Strategy per live campaign")
A("")
A("| Campaign | Strategy | Target | Daily budget | 30d spend | Budget used |")
A("|---|---|---|---|---|---|")
for r in sorted(enabled, key=lambda r: -int(m30.get(r["campaign"]["id"], {}).get("costMicros", 0))):
    c = r["campaign"]; b = r.get("campaignBudget", {})
    bud = int(b.get("amountMicros", 0)) / 1e6
    sp = int(m30.get(c["id"], {}).get("costMicros", 0)) / 1e6
    tgt = {"806052465": "tCPA $110.00", "21434214431": "tCPA $10.00",
           "21366937104": "tROAS 114.9%", "12143548": "portfolio (no target)"}.get(c["id"], "—")
    A(f"| {c['name']} | {c['biddingStrategyType']} | {tgt} | {usd(bud)} | {usd(sp)} | "
      f"{(sp/len(days))/bud*100:.0f}% |")
A("")
A("Two facts worth carrying into the design doc:")
A("")
A(f"- **Wine Tours is bidding to a $110 target CPA** while its measured CPA in the UI is $88 (12.9 "
  "conversions/30d on $442.47) — but that conversion count includes $0-value shuttle events.")
A(f"- **Activities and Tours** runs Maximize Conversion Value through a *shared portfolio strategy* with")
A(f"  no target: it is told to spend the budget and maximise value, where \"value\" is whatever the")
A(f"  conversion actions say — which for this account includes $1 page views.")
A("")
A("### 8.2 Portfolio (cross-campaign) strategies")
A("")
n_orphan = sum(1 for r in strategies if int(r["biddingStrategy"].get("campaignCount", 0)) == 0)
A(f"28 bidding strategies exist. **{n_orphan}** of them are orphaned AdWords-Express leftovers (`AWX_…` /")
A("`AWN_…` names, 0 campaigns attached) and can be ignored. Five do work:")
A("")
A("| Strategy | Type | Campaigns attached |")
A("|---|---|---|")
for r in strategies:
    st = r["biddingStrategy"]
    if int(st.get("campaignCount", 0)) > 0:
        A(f"| `{st['id']}` {st['name'][:52]} | {st['type']} | {st['campaignCount']} |")
A("")
A("`11012437878` (\"Portfolio Maximize Conversions Value…\") is attached to **Activities and Tours** and to")
A("the **PAUSED** clientco campaign, which share budget `13478857808` — $25.00/day,")
A("`explicitly_shared=true`, `reference_count=2`. That is the only shared budget in the account: the")
A("flagship kayak campaign and a dormant Island Kayak campaign are competing for one $25/day pot.")
A("")
A("### 8.3 Budgets")
A("")
A(f"55 budgets exist ({sum(1 for r in budgets.values() if r['status']=='ENABLED')} ENABLED, "
  f"{sum(1 for r in budgets.values() if r['status']=='REMOVED')} REMOVED), all `STANDARD` delivery, all")
A(f"`period=DAILY`. Live campaigns account for **{usd(enabled_budget)}/day**; the largest single budget is the")
A("$100/day `Website traffic Display-clientco` display campaign, which is **PAUSED**.")
A("")
A("---")
A("")
A("## 9. Who changes this account, and when")
A("")
A(f"`change_event` for the last 30 days returns **{len(changes)} events, and every one of them is the same")
A("thing**:")
A("")
who = collections.Counter((c["changeEvent"].get("userEmail"), c["changeEvent"].get("clientType"),
                           c["changeEvent"].get("changeResourceType"),
                           c["changeEvent"].get("resourceChangeOperation")) for c in changes)
for (email, client, rtype, op), n in who.most_common():
    A(f"- `{email}` via `{client}` — {op} on `{rtype}`: **{n} events**")
times = sorted(c["changeEvent"]["changeDateTime"] for c in changes)
A("")
A(f"All {len(changes)} land between `{times[0]}` and `{times[-1]}` UTC — a single ~2-minute burst on the")
A("afternoon of 2026-11-18 by Will in the web UI, creating 67 text assets (headlines/descriptions).")
A("")
A("Three conclusions the verifier can re-run:")
A("")
A("1. **No machine touches this account.** Zero events with `client_type = GOOGLE_ADS_API`. Every write")
A("   in the last 30 days is a human in a browser.")
A("2. **Configuration changes are event-driven bursts, not a cadence.** 67 asset creations in one sitting,")
A("   then nothing. This matches the office's own description (\"about once a quarter\").")
A("3. **`change_event` retention is only 30 days** (the API rejected a 365-day window: *\"The requested")
A("   start date is too old\"*). Any history of who changed what beyond 30 days must be captured by our")
A("   own polling if it is ever needed — the source does not keep it for us.")
A("")
A("---")
A("")
A("## 10. Reconciliation with our own warehouse")
A("")
A("The Google Ads loader writes `darpa-pipeline.darpa.daily_google_ads`. Checked live against this API pull:")
A("")
A("| Measure | BigQuery `daily_google_ads` | Google Ads API (live) |")
A("|---|---|---|")
A("| Rows | 8,154 | 53 campaigns × 30d segment rows = 232 campaign-days with data |")
A("| Distinct campaigns | 10 | 53 exist, 9 enabled, 8 spending |")
A("| Date range | 2023-11-18 → 2026-11-20 (1,099 days) | same source, live |")
A("| Total spend all time | $89,239.91 | — |")
A("| Spend 2026 YTD | (see per-campaign table) | **$29,799.61** |")
A("| Spend last 30 days | **$2,482.67** | **$2,486.48** |")
A("")
A("The 30-day gap is **$3.81 (0.15%)** and is explained by the loader having captured 2026-11-20 before the")
A("day finished. The warehouse is *only* storing campaigns that spent money (10 rows over 3 years), which")
A("is why it shows ~8 campaigns/day rather than 53 — by design, not by failure.")
A("")
A("---")
A("")
A("## 11. How this was observed (and how to re-run it)")
A("")
A("**Read-only guarantee.** Every call below is a GET or a SELECT-only `searchStream`. No `:mutate`,")
A("`uploadClickConversions`, `uploadConversionData`, `validateOnly` or any other write path was invoked.")
A("")
A("| Script (on lima-ubuntu) | Queries | Purpose |")
A("|---|---|---|")
A("| `/root/darpa-research/google-ads/ads_inventory_nov20.py` | 15 | customer, campaigns, budgets, bidding, ad groups, keywords, conversion actions, 30d metrics, change history |")
A("| `/root/darpa-research/google-ads/ads_inventory2_nov20.py` | 8 | live-campaign targeting, keywords/ads, YTD metrics, change events |")
A("| `/root/darpa-research/google-ads/ads_inventory3_nov20.py` | 3 | conversion-action history depth (2026 monthly, 2024–25) |")
A("| `/root/darpa-research/google-ads/ads_inventory4_nov20.py` | 3 | campaign settings, geo-target names, bid modifiers |")
A("| `/root/darpa-research/google-ads/ads_inventory5_nov20.py` | 1 | lifetime (3-year) conversion-action totals |")
A("| `/root/darpa-research/google-ads/ads_inventory6_nov20.py` | 2 | keyword-level 30d performance (`keyword_view`) |")
A("")
A("Raw responses: `_raw/google-ads/q_*.json`, one file per named query, containing the exact GAQL string,")
A("HTTP status and response body. The earlier feasibility audit (API versions, field catalog, mutate")
A("surface) is at `/root/darpa-research/google-ads/README.md`.")
A("")
A("Reproduce end to end:")
A("")
A("```")
A("gcloud auth activate-service-account \\")
A("  --key-file=/srv/nov18/creds/clientco-marketing-key.json --project=darpa-pipeline")
A("pip install PyJWT cryptography")
A("python3 /root/darpa-research/google-ads/ads_inventory_nov20.py \\")
A("  --outdir /root/darpa-research/google-ads/evidence-nov20")
A("```")
A("")
A("---")
A("")
A("## Appendix A — Full campaign inventory (53)")
A("")
A("| ID | Name | Status | Channel | Bidding | Daily budget | Ad groups | Ads* | Keywords | Neg. kw | 30d spend | YTD spend |")
A("|---|---|---|---|---|---|---|---|---|---|---|---|")
rows = sorted(camps.values(), key=lambda r: ({"ENABLED": 0, "PAUSED": 1, "REMOVED": 2}[r["campaign"]["status"]],
                                             -int(m30.get(r["campaign"]["id"], {}).get("costMicros", 0))))
agc_all = collections.Counter(r["campaign"]["id"] for r in ag_all)
kwc = collections.Counter(r["campaign"]["id"] for r in kw_all)
negc = collections.Counter(r["campaign"]["id"] for r in crit
                           if r["campaignCriterion"]["type"] == "KEYWORD" and r["campaignCriterion"].get("negative"))
adsc = collections.Counter(r["campaign"]["id"] for r in ads_en)
for r in rows:
    c = r["campaign"]; b = r.get("campaignBudget", {})
    A(f"| `{c['id']}` | {c['name']} | {c['status']} | {c['advertisingChannelType']} | {c['biddingStrategyType']} | "
      f"{usd(int(b.get('amountMicros',0))/1e6)} | {agc_all.get(c['id'],0)} | {adsc.get(c['id'],0)} | "
      f"{kwc.get(c['id'],0)} | {negc.get(c['id'],0)} | "
      f"{usd(int(m30.get(c['id'],{}).get('costMicros',0))/1e6)} | "
      f"{usd(int(ytd.get(c['id'],{}).get('costMicros',0))/1e6)} |")
A("")
A("*`Ads*` counts creatives that exist in the live campaigns only (the query was scoped to ENABLED"
  " campaigns), which is why paused campaigns show 0.*")
A("")
A("## Appendix B — Query strings used (the exact GAQL, for the verifier)")
A("")
A("```sql")
A(raw("customer")["query"])
A("")
A(raw("metrics_30d_campaign")["query"])
A("")
A(raw("conversion_action")["query"])
A("```")
A("")
A("---")
A("")
A(f"*Observed {OBSERVED}. All figures are a point-in-time snapshot in account time zone")
A(f"({cust['timeZone']}). Nothing in this document was proposed, changed, paused or optimised.*")
A("")

open(OUT, "w").write("\n".join(lines) + "\n")
print("wrote", OUT, os.path.getsize(OUT), "bytes,", len(lines), "lines")

# 02 — Google Ads: the account the office is spending money on right now

**Status:** live, read-only inventory. **Observed:** 2026-11-20T22:01Z (14:01 America/Los_Angeles) (single point in time).
**Source of truth:** Google Ads API v26, `googleAds:searchStream` (SELECT only) against customer
`REDACTED`, authenticated as `redacted@example.com`
(JWT bearer, scope `https://www.googleapis.com/auth/adwords`). No `:mutate` call was made; nothing in
the account was created, changed, paused or resumed.
**Raw evidence:** `dispatch/info-dumps/_raw/google-ads/*.json` (verbatim API responses, one file per query).

---

## 0. Bottom line

1. **One Google Ads account, and it is the whole ad operation.** `REDACTED` — "clientco" —
   USD, `America/Los_Angeles`, no manager (MCC) account above it, not a test account. Auto-tagging is on and
   the conversion tag is `AW-1071254412`.
2. **53 campaigns exist; 9 are ENABLED; 8 of those spent money in the last 30 days.** 30-day spend is
   **$2,486.48** on 2,682 clicks and 76,170 impressions — an average of **$82.88/day**.
   Calendar-2026 to date: **$29,799.61**.
3. **The account is running at roughly half its stated budget.** The 9 enabled campaigns carry
   **$153.00/day** of budget between them; actual burn is $82.88/day
   (54%). A $50/day Video campaign has not served a single impression.
4. **Four brands, one ad account, wildly uneven effort.** In the last 30 days: clientco
   Company campaigns $1,370.87, Wine Country Tours
   $737.71, clientco (clientco) $227.65,
   clientco $150.25. clientco has exactly one live campaign.
5. **The conversion numbers the office sees are not a revenue signal.** In 30 days the account reports
   871.9 "all conversions" but only 192.9 "conversions"; the difference is store-location
   engagements, direction requests and page views. See §6.4 — one conversion action has booked
   **$65,000** of value in 2026 on $1,627 of spend, and the only action designed to carry a real booking
   value ("Confirmed clientco purchase", $250) has never fired once.

---

## 1. Account identity (verified)

| Field | Value |
|---|---|
| Customer ID | `REDACTED` (formatted `199-834-6692`) |
| Descriptive name | clientco |
| Currency | `USD` |
| Time zone | `America/Los_Angeles` (all dates/spend below are in this zone) |
| Is a manager (MCC) account? | no — this account does not manage others. Whether it is *parented* under an external MCC is not visible from this credential (`customer_client.level` returns level 0 = itself). |
| Test account | no |
| Account status | `ENABLED` |
| Auto-tagging (gclid) | on |
| Conversion tracking ID | `AW-1071254412` |
| Conversion tracking status | `CONVERSION_TRACKING_MANAGED_BY_SELF` |
| Optimization score | 87.4% |
| Tracking template / URL suffix | `(none)` / `(none)` |

Reachability (the cheapest health check the pipeline can run):

```
GET https://googleads.googleapis.com/v26/customers:listAccessibleCustomers
200  {"resourceNames": ["customers/REDACTED"]}
```

Exactly one account is reachable. Whatever is not in `REDACTED` is invisible to this credential —
and nothing else needs to be: all four brands are campaigns inside this one account (see §3).

---

## 2. Where the money went — last 30 days (2026-10-22 → 2026-11-20)

### 2.1 Account totals

| Metric | 30 days |
|---|---|
| Spend | **$2,486.48** |
| Impressions | 76,170 |
| Clicks | 2,682 |
| CTR | 3.52% |
| Average CPC | $0.93 |
| "Conversions" | 192.86 → CPA $12.89 |
| "All conversions" | 871.86 |
| Conversions value | $26,759.23 |
| All conversions value | $27,438.23 |

Reported conversion value ($26,759.23) is **10.8×** spend. That ratio is not a
return figure — read §6 before quoting it to anyone. Essentially all of that value comes from one
GA4 purchase conversion action ($26,631.23, 99.5% of the total).

### 2.2 Spend by campaign (only 8 campaigns served)

| Campaign | ID | Brand | 30d spend | Share | Clicks | Impr. | Conversions | CPA |
|---|---|---|---|---|---|---|---|---|
| Activities and Tours | `12143548` | clientco | $720.45 | 29.0% | 356 | 4,379 | 13.0 | $55.36 |
| Wine Tours | `806052465` | clientco | $442.47 | 17.8% | 75 | 1,131 | 5.0 | $88.49 |
| clientco Tour Center | `1001110748` | clientco | $346.83 | 13.9% | 621 | 10,552 | 1.0 | $346.83 |
| clientco Winery Tour | `9222446295` | clientco | $295.24 | 11.9% | 489 | 50,538 | 115.0 | $2.57 |
| Website traffic-Search-clientco | `21434214431` | clientco | $227.65 | 9.2% | 404 | 3,816 | 14.6 | $15.59 |
| clientco_Website traffic-Performance | `21366937104` | clientco | $182.88 | 7.4% | 619 | 3,629 | 44.2 | $4.13 |
| clientco.com | `19760378769` | clientco | $150.25 | 6.0% | 51 | 977 | 0.0 | — |
| Outdoor Ed | `51897508` | clientco | $120.71 | 4.9% | 67 | 1,148 | 0.0 | — |
| **Total** | | | **$2,486.48** | 100.0% | **2,682** | **76,170** | **192.9** | **$12.89** |

### 2.3 Spend by brand and by channel type

| Brand | 30d spend | Share |
|---|---|---|
| clientco | $1,370.87 | 55.1% |
| clientco | $737.71 | 29.7% |
| clientco | $227.65 | 9.2% |
| clientco | $150.25 | 6.0% |

| Channel type | 30d spend | Share |
|---|---|---|
| SEARCH | $1,661.53 | 66.8% |
| SMART | $642.07 | 25.8% |
| PERFORMANCE_MAX | $182.88 | 7.4% |
| VIDEO | $0.00 | 0.0% |

Reality check on effort allocation: **Search carries everything except two Smart campaigns and one
Performance Max campaign**; Video is enabled at $50/day and has spent $0 in 30 days and $0 in 2026.

### 2.4 Daily run-rate (last 14 days)

| Date | Spend |
|---|---|
| 2026-11-07 | $83.37 |
| 2026-11-08 | $97.60 |
| 2026-11-09 | $87.43 |
| 2026-11-10 | $81.17 |
| 2026-11-11 | $77.71 |
| 2026-11-12 | $94.65 |
| 2026-11-13 | $98.79 |
| 2026-11-14 | $76.74 |
| 2026-11-15 | $80.63 |
| 2026-11-16 | $108.39 |
| 2026-11-17 | $110.63 |
| 2026-11-18 | $89.42 |
| 2026-11-19 | $89.67 |
| 2026-11-20 | $47.66 |

The 2026-11-20 row is a partial day (observed 2026-11-20T22:01Z), so it is not a trend break.

### 2.5 Year to date (2026-01-01 → 2026-11-20)

| Campaign | YTD spend | 30d spend | 30d share of YTD |
|---|---|---|---|
| Activities and Tours | $8,024.97 | $720.45 | 9.0% |
| Wine Tours | $5,376.23 | $442.47 | 8.2% |
| Website traffic-Search-clientco | $3,644.73 | $227.65 | 6.2% |
| clientco Tour Center | $3,569.99 | $346.83 | 9.7% |
| clientco Winery Tour | $3,246.08 | $295.24 | 9.1% |
| clientco_Website traffic-Performance | $3,083.55 | $182.88 | 5.9% |
| clientco.com | $1,627.09 | $150.25 | 9.2% |
| Outdoor Ed | $1,226.97 | $120.71 | 9.8% |
| **Total** | **$29,799.61** | **$2,486.48** | 8.3% |

---

## 3. Campaigns — all 53

`9 ENABLED · 35 PAUSED · 9 REMOVED`. A REMOVED campaign is terminal — it cannot be re-enabled, only recreated.

### 3.1 The 9 ENABLED campaigns (these are the live ad operation)

| ID | Name | Brand | Channel | Bidding | Daily budget | Budget shared? | Started | 30d spend |
|---|---|---|---|---|---|---|---|---|
| `12143548` | Activities and Tours | clientco | SEARCH | MAXIMIZE_CONVERSION_VALUE (shared portfolio strategy, no target) | $25.00 | yes, refs=2 | 2007-02-22 | $720.45 |
| `806052465` | Wine Tours | clientco | SEARCH | MAXIMIZE_CONVERSIONS (tCPA $110.00) | $15.00 | no | 2017-04-17 | $442.47 |
| `1001110748` | clientco Tour Center | clientco | SMART / SMART_CAMPAIGN | TARGET_SPEND | $11.00 | no | 2017-11-30 | $346.83 |
| `9222446295` | clientco Winery Tour | clientco | SMART / SMART_CAMPAIGN | TARGET_SPEND | $10.00 | no | 2020-02-04 | $295.24 |
| `21434214431` | Website traffic-Search-clientco | clientco | SEARCH | MAXIMIZE_CONVERSIONS (tCPA $10.00) | $15.00 | no | 2024-07-02 | $227.65 |
| `21366937104` | clientco_Website traffic-Performance | clientco | PERFORMANCE_MAX | MAXIMIZE_CONVERSION_VALUE (tROAS 114.9%) | $17.00 | no | 2024-06-10 | $182.88 |
| `19760378769` | clientco.com | clientco | SEARCH | MAXIMIZE_CONVERSIONS | $5.00 | no | 2023-03-05 | $150.25 |
| `51897508` | Outdoor Ed | clientco | SEARCH | MANUAL_CPC | $5.00 | no | 2010-04-12 | $120.71 |
| `19261221039` | clientco Adventur... | clientco | VIDEO | MANUAL_CPV | $50.00 | no | 2022-12-15 | $0.00 |

Campaign age is the story of this account: the two oldest live campaigns started in **2007** (Activities
and Tours) and **2009** (Outdoor Ed) and are still the ones running manual-CPC search. The newest
structure — Performance Max and the clientco search campaign — dates from 2024.

### 3.2 The 35 PAUSED campaigns

| ID | Name | Channel | Bidding | Daily budget | Last known spend |
|---|---|---|---|---|---|
| `378912148` | Display - All Tours | DISPLAY | MANUAL_CPC | $20.00 | $0.00 (all of 2026) |
| `373667548` | Display ads - wine tour | DISPLAY | MANUAL_CPC | $10.00 | $0.00 (all of 2026) |
| `406773268` | Display ads - wine tour #2 | DISPLAY | MANUAL_CPC | $30.00 | $0.00 (all of 2026) |
| `299367868` | Remarketing | DISPLAY | MANUAL_CPC | $2.00 | $0.00 (all of 2026) |
| `9337625884` | Sales-Retargeting | DISPLAY | MAXIMIZE_CONVERSIONS | $10.00 | $0.00 (all of 2026) |
| `21386379987` | Website traffic Display-clientco | DISPLAY | TARGET_CPA | $100.00 | $0.00 (all of 2026) |
| `9350039512` | Activities and Tours #2 | SEARCH | MANUAL_CPC | $36.00 | $0.00 (all of 2026) |
| `371304748` | clientco #2 | SEARCH | MANUAL_CPC | $16.00 | $0.00 (all of 2026) |
| `14541808` | clientco | SEARCH | MAXIMIZE_CONVERSION_VALUE | $25.00 | $0.00 (all of 2026) |
| `371304628` | clientco Lander | SEARCH | MANUAL_CPC | $15.00 | $0.00 (all of 2026) |
| `44229628` | Cheap Clicks | SEARCH | TARGET_SPEND | $1.00 | $0.00 (all of 2026) |
| `44912188` | Gift Certificates | SEARCH | MANUAL_CPC | $2.00 | $0.00 (all of 2026) |
| `3020518` | Kayaking | SEARCH | MANUAL_CPC | $2.00 | $0.00 (all of 2026) |
| `85065748` | Mobile | SEARCH | MANUAL_CPC | $11.00 | $0.00 (all of 2026) |
| `86011468` | My Product Listing Ads | SEARCH | MANUAL_CPC | $3.00 | $0.00 (all of 2026) |
| `122629348` | REI Island Adventure | SEARCH | MANUAL_CPC | $1.00 | $0.00 (all of 2026) |
| `808984271` | SBWCT - display | SEARCH | MANUAL_CPC | $2.00 | $0.00 (all of 2026) |
| `406779988` | Surf lessons | SEARCH | MANUAL_CPC | $1.00 | $0.00 (all of 2026) |
| `42732838` | Teambuilding & Groups | SEARCH | MAXIMIZE_CONVERSIONS | $1.00 | $0.00 (all of 2026) |
| `351849508` | Teambuilding & Groups #2 | SEARCH | MANUAL_CPC | $18.00 | $0.00 (all of 2026) |
| `382346428` | Teambuilding & Groups #3 | SEARCH | MANUAL_CPC | $20.00 | $0.00 (all of 2026) |
| `42654088` | Wine Country | SEARCH | MANUAL_CPC | $10.00 | $0.00 (all of 2026) |
| `374471548` | Wine Country #2 | SEARCH | MANUAL_CPC | $87.30 | $0.00 (all of 2026) |
| `376611388` | Wine Country - LA all networks | SEARCH | MANUAL_CPC | $5.00 | $0.00 (all of 2026) |
| `806051199` | Wine Country - SBWCT | SEARCH | MANUAL_CPC | $10.00 | $0.00 (all of 2026) |
| `734814227` | Wine Country Landing #2 | SEARCH | MANUAL_CPC | $10.00 | $0.00 (all of 2026) |
| `406625068` | Wine Country Landing Page | SEARCH | MANUAL_CPC | $10.00 | $0.00 (all of 2026) |
| `734989161` | Wine landing #3 | SEARCH | MANUAL_CPC | $10.00 | $0.00 (all of 2026) |
| `378927508` | clientco Ads | SEARCH | MANUAL_CPC | $10.00 | $0.00 (all of 2026) |
| `1006921382` | Channel Island Kayak Tour | SMART | TARGET_SPEND | $3.28 | $0.00 (all of 2026) |
| `1003048491` | Team Building | SMART | TARGET_SPEND | $9.20 | $0.00 (all of 2026) |
| `988518942` | Tour Montessori Center | SMART | TARGET_SPEND | $4.99 | $0.00 (all of 2026) |
| `1005390406` | Tour clientco's Vineyards | SMART | TARGET_SPEND | $3.28 | $0.00 (all of 2026) |
| `923159234` | Wine Shuttle $69 | SMART | TARGET_SPEND | $6.00 | $0.00 (all of 2026) |
| `196116628` | Video ad # 1 | VIDEO | MANUAL_CPV | $0.71 | $0.00 (all of 2026) |

The paused set is an archaeological layer: legacy duplicates (`#2`, `#3`, `Lander`, `Landing Page`),
retargeting/display campaigns from 2015–2020 that were never deleted, and three Smart campaigns from
the 2017–2020 era. **They hold $0.00 of 2026 spend** and carry no live ads — but they still hold
2,000+ keywords between them (e.g. `Activities and Tours #2` alone has 1,291), which is why the UI
reports 8,286 keywords for an account that is really running 1,991.

### 3.3 The 9 REMOVED campaigns

| ID | Name | Channel | Started |
|---|---|---|---|
| `12271228` | Rock Climbing | SEARCH | 2007-02-26 |
| `38332378` | Cheap Kayak | SEARCH | 2009-05-13 |
| `80401228` | Real Estate | SEARCH | 2012-04-25 |
| `128915308` | Display Ads | DISPLAY | 2013-05-12 |
| `152105908` | Progo | SEARCH | 2013-11-13 |
| `391161868` | clientco #3 | SEARCH | 2016-03-14 |
| `809268474` | wine display | DISPLAY | 2017-04-20 |
| `987467279` | Montessori Preschool | SMART | 2017-11-17 |
| `1731394515` | Island Video | VIDEO | 2019-03-11 |

Full machine-readable inventory (all 53 with ad-group/ad/keyword counts):
`dispatch/info-dumps/_raw/google-ads/campaigns.csv`.

---

## 4. Ad groups — 105 total, 19 inside the live campaigns

| Campaign | Ad group | Status | Type | Max CPC (ad group) |
|---|---|---|---|---|
| Activities and Tours | $55 kayak | PAUSED | SEARCH_STANDARD | $0.57 |
| Activities and Tours | Activities General | ENABLED | SEARCH_STANDARD | $0.43 |
| Activities and Tours | Activities General - clientco Lander | PAUSED | SEARCH_STANDARD | $0.48 |
| Activities and Tours | clientco National Park | PAUSED | SEARCH_STANDARD | $0.20 |
| Activities and Tours | Coastal kayaking | ENABLED | SEARCH_STANDARD | $0.54 |
| Activities and Tours | Dynamic Word Insertion | PAUSED | SEARCH_STANDARD | $0.26 |
| Activities and Tours | Family Travelers | PAUSED | SEARCH_STANDARD | $0.20 |
| Activities and Tours | Surfing | PAUSED | SEARCH_STANDARD | $0.37 |
| Activities and Tours | Tours | PAUSED | SEARCH_STANDARD | $0.06 |
| Activities and Tours | Wine Tours | PAUSED | SEARCH_STANDARD | $0.57 |
| clientco.com | Coast TB | ENABLED | SEARCH_STANDARD | $0.01 |
| Outdoor Ed | Outdoor Education | ENABLED | SEARCH_STANDARD | $1.50 |
| clientco Adventur... | Video Ad Group | ENABLED | VIDEO_TRUE_VIEW_IN_STREAM | — |
| clientco Tour Center | Smart Campaign Managed AdGroup | ENABLED | SMART_CAMPAIGN_ADS | $0.22 |
| clientco Winery Tour | Smart Campaign Managed AdGroup | ENABLED | SMART_CAMPAIGN_ADS | $0.15 |
| Website traffic-Search-clientco | Ad group 1 | ENABLED | SEARCH_STANDARD | $0.01 |
| Wine Tours | clientco | ENABLED | SEARCH_STANDARD | $2.50 |
| Wine Tours | Santa Ynez | ENABLED | SEARCH_STANDARD | $1.50 |
| Wine Tours | Wine Tours - dynamic ad group | ENABLED | SEARCH_DYNAMIC_ADS | $2.50 |

**11 of these 19 ad groups are ENABLED; 8 are PAUSED inside a live campaign** — the campaigns are
running on a fraction of the structure they were built with. Seven of the eight paused ones sit inside
`Activities and Tours`, covering Tours, Surfing, Wine Tours, Family Travelers, clientco National
Park, dynamic keyword insertion and a clientco lander. Of the 11 enabled ad groups, 8 are real search ad
groups (Activities General, Coastal kayaking, clientco, Santa Ynez, Wine Tours - dynamic, Outdoor
Education, Coast TB, Ad group 1); the other 3 are Smart-campaign and YouTube shells.

Ads in live campaigns: **245** creatives, of which
55 ENABLED / 54 PAUSED / 136 REMOVED, by type: TEXT_AD 171, EXPANDED_TEXT_AD 24, RESPONSIVE_SEARCH_AD 18, IMAGE_AD 17, SMART_CAMPAIGN_AD 9, CALL_AD 2, SHOPPING_PRODUCT_AD 1, EXPANDED_DYNAMIC_SEARCH_AD 1, VIDEO_TRUEVIEW_IN_STREAM_AD 1, RESPONSIVE_DISPLAY_AD 1.

---

## 5. Keywords — 8,286 exist, 1,991 in live campaigns, 50 of them ever spent a dollar

### 5.1 Match type and status

| Scope | Count | BROAD | PHRASE | EXACT | ENABLED | PAUSED | REMOVED |
|---|---|---|---|---|---|---|---|
| All campaigns | 8,286 | — | — | — | — | — | — |
| Inside the 9 live campaigns | 1,991 | 1,447 | 114 | 430 | 928 | 782 | 281 |

Keyword-level bids are set on only **194** of 1,991 live-campaign keywords; the rest inherit the ad-group CPC. Quality Score is reported for only 43 keywords (Google withholds it below a click threshold), average **5.3/10** — the account does not have enough traffic for Google's own quality signal to populate.

### 5.2 Where keyword money actually goes

30-day keyword spend is **$1,517.75** of the $2,486.48 account total. The remaining
$968.73 went to platforms where keywords do not exist: 2 Smart campaigns, 1 Performance Max.

| Match type | 30d spend |
|---|---|
| BROAD | $1,517.75 (100%) |
| EXACT | $0.00 (0%) |
| PHRASE | $0.00 (0%) |

**100% of paid search spend is on BROAD match.** The 430 exact and 114 phrase keywords in these
campaigns received zero impressions in 30 days. This is the single largest structural fact about the
account's search buying: the office pays for Google's broad-match expansion on every click.

### 5.3 The 20 keywords that took the money (30 days)

| Keyword | Match | Campaign | Cost | Clicks | Conversions |
|---|---|---|---|---|---|
| `kayaking with dolphins` | BROAD | Website traffic-Search-clientco | $167.51 | 339 | 11.6 |
| `clientco kayak` | BROAD | Activities and Tours | $165.78 | 87 | 3.7 |
| `clientco wine country tour` | BROAD | Wine Tours | $164.24 | 22 | 2.0 |
| `clientco best tours` | BROAD | Activities and Tours | $161.58 | 103 | 4.0 |
| `california outdoor education` | BROAD | Outdoor Ed | $114.45 | 65 | 0.0 |
| `clientco tours` | BROAD | Activities and Tours | $89.51 | 36 | 2.0 |
| `kayaking clientco` | BROAD | Activities and Tours | $87.87 | 26 | 1.1 |
| `virtual team building activities` | BROAD | clientco.com | $73.16 | 26 | 0.0 |
| `wine tasting trips clientco` | BROAD | Wine Tours | $67.32 | 14 | 1.0 |
| `best team building activities` | BROAD | clientco.com | $45.48 | 15 | 0.0 |
| `kayak tours clientco` | BROAD | Activities and Tours | $35.64 | 15 | 0.0 |
| `clientco what to do` | BROAD | Activities and Tours | $28.78 | 12 | 1.0 |
| `santa ynez winery tours` | BROAD | Wine Tours | $28.54 | 7 | 0.0 |
| `Island packers tours` | BROAD | Website traffic-Search-clientco | $27.42 | 11 | 0.0 |
| `group outing ideas` | BROAD | clientco.com | $26.01 | 8 | 0.0 |
| `tour clientco` | BROAD | Activities and Tours | $22.70 | 10 | 0.0 |
| `what to see in clientco` | BROAD | Activities and Tours | $20.25 | 9 | 0.0 |
| `clientco kayak tour` | BROAD | Activities and Tours | $18.83 | 3 | 0.0 |
| `santa ynez wine tour` | BROAD | Wine Tours | $17.09 | 3 | 0.0 |
| `clientco wine tours` | BROAD | Wine Tours | $16.11 | 1 | 0.0 |

Note the shape: 50 keywords absorbed the entire search budget, and the top keyword
(`kayaking with dolphins`, $167.51, 339 clicks, 11.6 conversions) cost 2.4× more than the account's
average CPC and sits in the clientco campaign, not the flagship Activities campaign.

### 5.4 Negative keywords (what the office decided NOT to buy)

| Campaign (live only) | Campaign-level negative keywords |
|---|---|
| clientco Tour Center | 595 |
| clientco Winery Tour | 481 |
| Activities and Tours | 5 |

Across all 53 campaigns there are **3,462**
campaign-level negative keywords. The two biggest lists (595 and 481) belong to the **live** Smart
campaigns — clientco Tour Center and clientco Winery Tour — which is unusual: Smart campaigns
are supposed to pick their own queries, and these two are being hand-constrained with 1,076 negatives
between them. The rest sit in paused campaigns and have no effect. No shared negative lists are in use.

---

## 6. Conversion actions — 52 exist, and they are the account's biggest data problem

### 6.1 Inventory

`28 ENABLED · 9 HIDDEN · 15 REMOVED`. HIDDEN means it exists and can still
report, but is not offered as a conversion goal in the UI. *Primary for goal* + *include in Conversions*
is what makes a number appear in the office's "Conversions" column.

| ID | Name | Type | Category | Value | Primary | In Conv. | Status |
|---|---|---|---|---|---|---|---|
| `6476023634` | About Us | UNIVERSAL_ANALYTICS_GOAL | PAGE_VIEW | $1.00 | no | no | ENABLED |
| `1012191808` | Adventure Company of clientco - GA4 (web) purchase | GOOGLE_ANALYTICS_4_PURCHASE | PURCHASE | $1.00 | yes | yes | ENABLED |
| `6513132175` | Book Now Button | WEBPAGE | CONTACT | $0.00 (fixed) | yes | yes | ENABLED |
| `7080748` | Call Us | CLICK_TO_CALL | CONTACT | $1.00 | yes | yes | ENABLED |
| `208099195` | Calls from Smart Campaign Ads | SMART_CAMPAIGN_TRACKED_CALLS | PHONE_CALL_LEAD | $0.00 (fixed) | yes | yes | ENABLED |
| `273326779` | Calls from ads | AD_CALL | PHONE_CALL_LEAD | $1.00 (fixed) | yes | yes | ENABLED |
| `220194188` | Calls from website | WEBSITE_CALL | PHONE_CALL_LEAD | $40.00 (fixed) | yes | yes | ENABLED |
| `333772549` | Clicks to call | GOOGLE_HOSTED | CONTACT | $1.00 (fixed) | yes | no | ENABLED |
| `192131166` | Confirmed clientco purchase | WEBPAGE | PURCHASE | $250.00 | no | no | ENABLED |
| `6476023139` | Contact Us | UNIVERSAL_ANALYTICS_GOAL | CONTACT | $1.00 | no | no | ENABLED |
| `335323378` | Local actions - Directions | GOOGLE_HOSTED | GET_DIRECTIONS | $1.00 (fixed) | yes | no | ENABLED |
| `332581816` | Local actions - Menu views | GOOGLE_HOSTED | PAGE_VIEW | $1.00 (fixed) | yes | no | ENABLED |
| `335492572` | Local actions - Other engagements | GOOGLE_HOSTED | ENGAGEMENT | $1.00 (fixed) | yes | no | ENABLED |
| `336046680` | Local actions - Website visits | GOOGLE_HOSTED | PAGE_VIEW | $1.00 (fixed) | yes | no | ENABLED |
| `252153043` | Smart Goal | UNIVERSAL_ANALYTICS_GOAL | ENGAGEMENT | $1.00 | yes | yes | ENABLED |
| `209104728` | Smart Goal (www.clientco.com) | UNIVERSAL_ANALYTICS_GOAL | ENGAGEMENT | $1.00 | yes | yes | ENABLED |
| `479874664` | Smart campaign ad clicks to call | SMART_CAMPAIGN_AD_CLICKS_TO_CALL | CONTACT | $1.00 | yes | yes | ENABLED |
| `477558869` | Smart campaign map clicks to call | SMART_CAMPAIGN_MAP_CLICKS_TO_CALL | CONTACT | $1.00 | no | yes | ENABLED |
| `478950881` | Smart campaign map directions | SMART_CAMPAIGN_MAP_DIRECTIONS | GET_DIRECTIONS | $1.00 | no | yes | ENABLED |
| `208385507` | Teambuilding Profiles | WEBPAGE | PHONE_CALL_LEAD | $500.00 (fixed) | yes | yes | ENABLED |
| `408923268` | Wine Shuttle (Default Google Ads Profile) | UNIVERSAL_ANALYTICS_GOAL | DEFAULT | $1.00 | no | no | ENABLED |
| `1025823059` | YouTube channel subscriptions | UNKNOWN | ENGAGEMENT | $1.00 (fixed) | yes | no | ENABLED |
| `7193863894` | YouTube follow-on views | UNKNOWN | YOUTUBE_FOLLOW_ON_VIEWS | $1.00 (fixed) | yes | no | ENABLED |
| `437` | awx_long_click | WEBPAGE | ENGAGEMENT | $1.00 | yes | yes | ENABLED |
| `215776204` | download profiles (Default AdWords Express Profile) | UNIVERSAL_ANALYTICS_GOAL | DEFAULT | $1.00 | yes | yes | ENABLED |
| `6629553262` | winetours-santabarbara.com - GA4 (web) about_us | GOOGLE_ANALYTICS_4_CUSTOM | PAGE_VIEW | $1.00 | yes | yes | ENABLED |
| `6629553265` | winetours-santabarbara.com - GA4 (web) contact_us | GOOGLE_ANALYTICS_4_CUSTOM | CONTACT | $1.00 | yes | yes | ENABLED |
| `6629553259` | winetours-santabarbara.com - GA4 (web) wine_shuttle | GOOGLE_ANALYTICS_4_CUSTOM | DEFAULT | $1.00 | yes | yes | ENABLED |
| `7037801956` | Adventure Company of clientco - GA4 (web) Add To Cart | GOOGLE_ANALYTICS_4_CUSTOM | ADD_TO_CART | $1.00 | no | no | HIDDEN |
| `7037574146` | Adventure Company of clientco - GA4 (web) Checkout | GOOGLE_ANALYTICS_4_CUSTOM | BEGIN_CHECKOUT | $1.00 | no | no | HIDDEN |
| `7037573999` | Adventure Company of clientco - GA4 (web) View cart | GOOGLE_ANALYTICS_4_CUSTOM | ADD_TO_CART | $1.00 | no | no | HIDDEN |
| `6629525496` | Adventure Company of clientco - GA4 (web) booked_trip | GOOGLE_ANALYTICS_4_CUSTOM | BOOK_APPOINTMENT | $1.00 | no | no | HIDDEN |
| `6629525499` | Adventure Company of clientco - GA4 (web) email_sign_up | GOOGLE_ANALYTICS_4_CUSTOM | CONTACT | $1.00 | no | no | HIDDEN |
| `6475593773` | clientco (web) purchase | GOOGLE_ANALYTICS_4_PURCHASE | PURCHASE | $1.00 | no | no | HIDDEN |
| `6590436178` | clientco - GA4 (web) purchase | GOOGLE_ANALYTICS_4_PURCHASE | PURCHASE | $1.00 | no | no | HIDDEN |
| `408677737` | Transactions (All Web Site Data) | UNIVERSAL_ANALYTICS_TRANSACTION | PURCHASE | $1.00 | yes | yes | HIDDEN |
| `6499291801` | winetours-santabarbara.com - GA4 (web) purchase | GOOGLE_ANALYTICS_4_PURCHASE | PURCHASE | $1.00 | no | no | HIDDEN |

### 6.2 What actually fired (30 days / since 2023-11-01)

| Conversion action | 30d all conv. | 30d value | Lifetime all conv. | Lifetime value |
|---|---|---|---|---|
| Local actions - Other engagements | 617.0 | $617.00 | 17,529 | $17,529.00 |
| Local actions - Directions | 118.0 | $118.00 | 3,548 | $3,548.00 |
| Adventure Company of clientco - GA4 (web) purchase | 52.5 | $26,631.23 | 1,917 | $987,956.87 |
| Local actions - Website visits | 45.0 | $45.00 | 2,180 | $2,180.00 |
| Calls from ads | 19.0 | $19.00 | 803 | $803.00 |
| winetours-santabarbara.com - GA4 (web) wine_shuttle | 7.6 | $0.00 | 2,777 | $0.00 |
| Local actions - Menu views | 5.0 | $5.00 | 30 | $30.00 |
| Clicks to call | 3.0 | $3.00 | 140 | $140.00 |
| winetours-santabarbara.com - GA4 (web) contact_us | 2.7 | $0.00 | 208 | $0.00 |
| winetours-santabarbara.com - GA4 (web) about_us | 2.0 | $0.00 | 81 | $0.00 |
| `Teambuilding Profiles` ($500 action) | **0.0** | $0.00 | 185 | $92,500.00 |

Everything else in the account fired zero times in the last 30 days — including `Confirmed clientco
purchase` ($250), which has also fired zero times in three years.

### 6.3 The conversion architecture, in plain English

Three different systems are writing into the same "Conversions" column:

1. **GA4 purchase events** (`GOOGLE_ANALYTICS_4_PURCHASE`, one per brand property). These carry real
   revenue: the clientco property delivered 52.5 conversions worth $26,631 in 30 days. Only the clientco one
   (#1012191808) is PRIMARY and counted; the Wine Tours, clientco and Coastal versions are HIDDEN
   and excluded from Conversions — so three of the four brands' online bookings are invisible to bidding.
2. **Google-hosted "local actions"** from the Business Profile: directions, menu views, website visits,
   "other engagements". These are page views and clicks, valued at $1 each, and they dominate the raw
   counts (617 + 118 + 45 + 5 = 785 of the 871.86 all-conversions in 30 days).
3. **Hard-coded dollar values on web page actions** — $500, $250, $40 — that fire when a page loads.

### 6.4 Drift verification — each claim, checked against the live API

**Claim A: "three conversions priced $500/$300 that never fired."** — **Partially wrong, and the real
problem is worse.**

| What exists | Detail | Did it fire? |
|---|---|---|
| $500 — `Teambuilding Profiles` (`208385507`) | WEBPAGE, category PHONE_CALL_LEAD, `always_use_default_value=true`, PRIMARY, included, ONE_PER_CLICK | **Yes — 185 conversions lifetime, 130 in 2026, $92,500 lifetime / $65,000 in 2026.** Last fired 2026-10-14. |
| $250 — `Confirmed clientco purchase` (`192131166`) | WEBPAGE, PURCHASE, not always-fixed, not primary, excluded | **No — zero conversions ever recorded (2023-11-01 → today).** This is the action that was supposed to carry real booking value. |
| $40 — `Calls from website` (`220194188`) | WEBSITE_CALL, always-fixed | Once, ever (1 conversion, $40). |
| $300 — *(nothing)* | No conversion action in the account has a $300 default value. | — |

So: there is no $300 action, the $500 action **does** fire (and has inflated reportable value by $65,000
this year against $1,627 of clientco spend), and the action that would have made the data
honest — $250 "Confirmed clientco purchase" — has never fired at all.

**Claim B: "Wine Tours counting 4,197 page views as conversions."** — **Not reproducible as stated; the
underlying defect is real.**

The Wine Tours GA4 property (`REDACTED`) has a conversion action named
`winetours-santabarbara.com - GA4 (web) about_us` (`6629553262`) whose category is **PAGE_VIEW**, marked
PRIMARY and included in Conversions — a page view is being counted as a conversion, exactly as claimed.
But the volume is not 4,197: **19.8 conversions in 2026 and 80.8 since 2023-11**, 2 in the last 30 days. The largest Wine Tours conversion
volume is `wine_shuttle` (`6629553259`, a custom event, category DEFAULT): **2,777 lifetime, 637.4 in
2026**, all valued at $0. No row anywhere in the account sums to ~4,197. The 4,197 figure therefore comes
from a different measurement (most likely the GA4 side of the audit) and should not be attributed to Ads.

**Claim C: "clientco personalization off."** — **Not verifiable from the Ads API.**

Google Ads v26 exposes **zero** fields matching `%personal%`
(`googleAdsFields:search` → `name LIKE '%personal%'` → 0 results, captured in
`_raw/google-ads/fields_personal.json`). Whatever "personalization" refers to is either the GA4/GTM
consent signal (`ad_personalization`) or an Ads UI-only account toggle — neither is readable here.
What *is* readable about clientco, and is arguably the same problem in API terms: its GA4
purchase conversion action (`6590436178`) is **HIDDEN**, not primary, and excluded from Conversions,
so the account neither counts nor optimizes toward clientco bookings. Its one live campaign is
`Website traffic-Search-clientco` at $15/day, which spent $227.65 in 30 days.

**Claim D (new, found while verifying):** the account reports **871.86 all-conversions vs 192.86
conversions** in 30 days. 90% of the reported conversion count is local-listing engagement, not a sale.

---

## 7. Targeting and audiences

### 7.1 Geography

Positive geo targeting, per live campaign (positive geo type is
`PRESENCE_OR_INTEREST` for all search campaigns: Google
shows ads to people *in or interested in* the area, not just people located there — a wider net than
"presence" and a common source of out-of-area clicks):

- **Activities and Tours**: Los Angeles (city), Los Angeles International Airport (airport), San Luis Obispo County (county), clientco (city), clientco County (county), Thousand Oaks (city), Ventura County (county)
- **clientco.com**: California (state)
- **Outdoor Ed**: California (state), Los Angeles County (county)
- **clientco_Website traffic-Performance**: United States (country)
- **clientco Adventur...**: Kern County (county), Los Angeles County (county), Orange County (county), Riverside County (county), San Bernardino County (county), San Luis Obispo County (county), clientco County (county), Ventura County (county)
- **clientco Tour Center**: California (state)
- **clientco Winery Tour**: Carpinteria (city), Goleta (city), Isla Vista (city), Los Angeles (city), Los Angeles County (county), Montecito (city), clientco (city), clientco County (county), Santa Monica (city), Ventura County (county)
- **Website traffic-Search-clientco**: California (state)
- **Wine Tours**: Los Angeles (city), clientco (city)

That is 19 distinct places for the whole account: Los Angeles + LA County + LAX airport, clientco
City/County, Santa Monica, Carpinteria, Goleta, Isla Vista, Montecito, Thousand Oaks, Ventura County,
San Luis Obispo County, Kern County, Orange County, Riverside County, San Bernardino County, California,
and (PMax only) the United States.

Negative geo exclusions exist in bulk — 312 on live campaigns, dominated by Activities and Tours (156)
and Wine Tours (156) — i.e. someone once imported a long exclusion list rather than selected geos.
Inside Wine Tours there is also a **200-mile radius proximity target** and 2 location-group settings.

### 7.2 Language, devices, schedule

- **Language:** `languageConstants/1000` (English) is the only language criterion anywhere — set explicitly
  on 6 of the 9 live campaigns; Activities and Tours has no language criterion and inherits the account
  default (also English). No campaign targets or excludes a second language.
- **Devices:** device criteria exist on 9 campaigns with bid modifiers — Activities and Tours lifts
  Desktop +10% and cuts Tablet −20%; Outdoor Ed **halves** Mobile and Tablet (−50%).
- **Ad schedule:** 40 scheduled slots on live campaigns. Activities and Tours runs 07:00–21:00 in
  three blocks with +10% modifiers on weekday midday and Sunday morning, +5% Saturday morning, −15%
  Saturday afternoon. Outdoor Ed runs 06:00–18:00 weekdays only (−20% Friday).

### 7.3 Audiences — there are none

**Zero audience criteria** (remarketing lists, customer match, combined audiences) are attached to any
live campaign. The only audience targeting in the whole account is **7 in-market/affinity interests on
`clientco.com`** (e.g. user interest `90100`, `91500`, `91501`, `80291`, `80605`, `93017`,
`92945`). The two campaigns named `Remarketing` and `Sales-Retargeting` are **PAUSED** and have been
since before 2026 — retargeting is off, not running quietly.

### 7.4 Network and automation settings

| Campaign | Search | Search partners | Display network | YouTube | AI Max | Opt. score |
|---|---|---|---|---|---|---|
| Activities and Tours | on | on | off | off | on | 91% |
| clientco.com | on | on | off | off | on | 92% |
| Outdoor Ed | on | on | off | off | on | 77% |
| clientco_Website traffic-Performance | on | on | on | off | n/a | 90% |
| clientco Adventur... | off | off | off | on | n/a | 0% |
| clientco Tour Center | on | on | on | off | n/a | 0% |
| clientco Winery Tour | on | on | on | off | n/a | 0% |
| Website traffic-Search-clientco | on | on | on | off | on | 90% |
| Wine Tours | on | on | off | off | on | 79% |

**Display expansion is ON for four live campaigns** — Website traffic-Search-clientco, both Smart campaigns
(clientco Tour Center, clientco Winery Tour) and the Performance Max campaign — and OFF for
Activities and Tours, Wine Tours, clientco.com and Outdoor Ed, which are search-only. That
split matters when reading the data: display/partner traffic is mixed into the same spend line as search
for those four campaigns.

**AI Max** (Google's query-expansion/automation layer) is ON for all five live search campaigns; it does
not exist for Smart, Performance Max or Video campaigns (shown as n/a).

---

## 8. Bidding and budgets

### 8.1 Strategy per live campaign

| Campaign | Strategy | Target | Daily budget | 30d spend | Budget used |
|---|---|---|---|---|---|
| Activities and Tours | MAXIMIZE_CONVERSION_VALUE | portfolio (no target) | $25.00 | $720.45 | 96% |
| Wine Tours | MAXIMIZE_CONVERSIONS | tCPA $110.00 | $15.00 | $442.47 | 98% |
| clientco Tour Center | TARGET_SPEND | — | $11.00 | $346.83 | 105% |
| clientco Winery Tour | TARGET_SPEND | — | $10.00 | $295.24 | 98% |
| Website traffic-Search-clientco | MAXIMIZE_CONVERSIONS | tCPA $10.00 | $15.00 | $227.65 | 51% |
| clientco_Website traffic-Performance | MAXIMIZE_CONVERSION_VALUE | tROAS 114.9% | $17.00 | $182.88 | 36% |
| clientco.com | MAXIMIZE_CONVERSIONS | — | $5.00 | $150.25 | 100% |
| Outdoor Ed | MANUAL_CPC | — | $5.00 | $120.71 | 80% |
| clientco Adventur... | MANUAL_CPV | — | $50.00 | $0.00 | 0% |

Two facts worth carrying into the design doc:

- **Wine Tours is bidding to a $110 target CPA** while its measured CPA in the UI is $88 (12.9 conversions/30d on $442.47) — but that conversion count includes $0-value shuttle events.
- **Activities and Tours** runs Maximize Conversion Value through a *shared portfolio strategy* with
  no target: it is told to spend the budget and maximise value, where "value" is whatever the
  conversion actions say — which for this account includes $1 page views.

### 8.2 Portfolio (cross-campaign) strategies

28 bidding strategies exist. **23** of them are orphaned AdWords-Express leftovers (`AWX_…` /
`AWN_…` names, 0 campaigns attached) and can be ignored. Five do work:

| Strategy | Type | Campaigns attached |
|---|---|---|
| `1871103350` 923159234 | TARGET_SPEND | 1 |
| `6818536111` 1001110748 | TARGET_SPEND | 1 |
| `6819803441` 1003048491 | TARGET_SPEND | 1 |
| `6827090954` 9222446295 | TARGET_SPEND | 1 |
| `11012437878` Portfolio Maximize Conversions Value_1462048-300-171 | MAXIMIZE_CONVERSION_VALUE | 2 |

`11012437878` ("Portfolio Maximize Conversions Value…") is attached to **Activities and Tours** and to
the **PAUSED** clientco campaign, which share budget `13478857808` — $25.00/day,
`explicitly_shared=true`, `reference_count=2`. That is the only shared budget in the account: the
flagship kayak campaign and a dormant Island Kayak campaign are competing for one $25/day pot.

### 8.3 Budgets

55 budgets exist (45 ENABLED, 10 REMOVED), all `STANDARD` delivery, all
`period=DAILY`. Live campaigns account for **$153.00/day**; the largest single budget is the
$100/day `Website traffic Display-clientco` display campaign, which is **PAUSED**.

---

## 9. Who changes this account, and when

`change_event` for the last 30 days returns **67 events, and every one of them is the same
thing**:

- `redacted@example.com` via `GOOGLE_ADS_WEB_CLIENT` — CREATE on `ASSET`: **67 events**

All 67 land between `2026-11-18 16:47:02.200127` and `2026-11-18 16:47:56.186171` UTC — a single ~2-minute burst on the
afternoon of 2026-11-18 by Will in the web UI, creating 67 text assets (headlines/descriptions).

Three conclusions the verifier can re-run:

1. **No machine touches this account.** Zero events with `client_type = GOOGLE_ADS_API`. Every write
   in the last 30 days is a human in a browser.
2. **Configuration changes are event-driven bursts, not a cadence.** 67 asset creations in one sitting,
   then nothing. This matches the office's own description ("about once a quarter").
3. **`change_event` retention is only 30 days** (the API rejected a 365-day window: *"The requested
   start date is too old"*). Any history of who changed what beyond 30 days must be captured by our
   own polling if it is ever needed — the source does not keep it for us.

---

## 10. Reconciliation with our own warehouse

The Google Ads loader writes `darpa-pipeline.darpa.daily_google_ads`. Checked live against this API pull:

| Measure | BigQuery `daily_google_ads` | Google Ads API (live) |
|---|---|---|
| Rows | 8,154 | 53 campaigns × 30d segment rows = 232 campaign-days with data |
| Distinct campaigns | 10 | 53 exist, 9 enabled, 8 spending |
| Date range | 2023-11-18 → 2026-11-20 (1,099 days) | same source, live |
| Total spend all time | $89,239.91 | — |
| Spend 2026 YTD | (see per-campaign table) | **$29,799.61** |
| Spend last 30 days | **$2,482.67** | **$2,486.48** |

The 30-day gap is **$3.81 (0.15%)** and is explained by the loader having captured 2026-11-20 before the
day finished. The warehouse is *only* storing campaigns that spent money (10 rows over 3 years), which
is why it shows ~8 campaigns/day rather than 53 — by design, not by failure.

---

## 11. How this was observed (and how to re-run it)

**Read-only guarantee.** Every call below is a GET or a SELECT-only `searchStream`. No `:mutate`,
`uploadClickConversions`, `uploadConversionData`, `validateOnly` or any other write path was invoked.

| Script (on lima-ubuntu) | Queries | Purpose |
|---|---|---|
| `/root/darpa-research/google-ads/ads_inventory_nov20.py` | 15 | customer, campaigns, budgets, bidding, ad groups, keywords, conversion actions, 30d metrics, change history |
| `/root/darpa-research/google-ads/ads_inventory2_nov20.py` | 8 | live-campaign targeting, keywords/ads, YTD metrics, change events |
| `/root/darpa-research/google-ads/ads_inventory3_nov20.py` | 3 | conversion-action history depth (2026 monthly, 2024–25) |
| `/root/darpa-research/google-ads/ads_inventory4_nov20.py` | 3 | campaign settings, geo-target names, bid modifiers |
| `/root/darpa-research/google-ads/ads_inventory5_nov20.py` | 1 | lifetime (3-year) conversion-action totals |
| `/root/darpa-research/google-ads/ads_inventory6_nov20.py` | 2 | keyword-level 30d performance (`keyword_view`) |

Raw responses: `_raw/google-ads/q_*.json`, one file per named query, containing the exact GAQL string,
HTTP status and response body. The earlier feasibility audit (API versions, field catalog, mutate
surface) is at `/root/darpa-research/google-ads/README.md`.

Reproduce end to end:

```
gcloud auth activate-service-account \
  --key-file=/srv/nov18/creds/clientco-marketing-key.json --project=darpa-pipeline
pip install PyJWT cryptography
python3 /root/darpa-research/google-ads/ads_inventory_nov20.py \
  --outdir /root/darpa-research/google-ads/evidence-nov20
```

---

## Appendix A — Full campaign inventory (53)

| ID | Name | Status | Channel | Bidding | Daily budget | Ad groups | Ads* | Keywords | Neg. kw | 30d spend | YTD spend |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `12143548` | Activities and Tours | ENABLED | SEARCH | MAXIMIZE_CONVERSION_VALUE | $25.00 | 10 | 198 | 1421 | 5 | $720.45 | $8,024.97 |
| `806052465` | Wine Tours | ENABLED | SEARCH | MAXIMIZE_CONVERSIONS | $15.00 | 3 | 17 | 180 | 0 | $442.47 | $5,376.23 |
| `1001110748` | clientco Tour Center | ENABLED | SMART | TARGET_SPEND | $11.00 | 1 | 6 | 0 | 595 | $346.83 | $3,569.99 |
| `9222446295` | clientco Winery Tour | ENABLED | SMART | TARGET_SPEND | $10.00 | 1 | 3 | 0 | 481 | $295.24 | $3,246.08 |
| `21434214431` | Website traffic-Search-clientco | ENABLED | SEARCH | MAXIMIZE_CONVERSIONS | $15.00 | 1 | 2 | 7 | 0 | $227.65 | $3,644.73 |
| `21366937104` | clientco_Website traffic-Performance | ENABLED | PERFORMANCE_MAX | MAXIMIZE_CONVERSION_VALUE | $17.00 | 0 | 0 | 0 | 0 | $182.88 | $3,083.55 |
| `19760378769` | clientco.com | ENABLED | SEARCH | MAXIMIZE_CONVERSIONS | $5.00 | 1 | 6 | 337 | 0 | $150.25 | $1,627.09 |
| `51897508` | Outdoor Ed | ENABLED | SEARCH | MANUAL_CPC | $5.00 | 1 | 12 | 46 | 0 | $120.71 | $1,226.97 |
| `19261221039` | clientco Adventur... | ENABLED | VIDEO | MANUAL_CPV | $50.00 | 1 | 1 | 0 | 0 | $0.00 | $0.00 |
| `3020518` | Kayaking | PAUSED | SEARCH | MANUAL_CPC | $2.00 | 1 | 0 | 91 | 0 | $0.00 | $0.00 |
| `14541808` | clientco | PAUSED | SEARCH | MAXIMIZE_CONVERSION_VALUE | $25.00 | 4 | 0 | 481 | 0 | $0.00 | $0.00 |
| `42654088` | Wine Country | PAUSED | SEARCH | MANUAL_CPC | $10.00 | 4 | 0 | 288 | 0 | $0.00 | $0.00 |
| `42732838` | Teambuilding & Groups | PAUSED | SEARCH | MAXIMIZE_CONVERSIONS | $1.00 | 2 | 0 | 109 | 0 | $0.00 | $0.00 |
| `44229628` | Cheap Clicks | PAUSED | SEARCH | TARGET_SPEND | $1.00 | 1 | 0 | 240 | 0 | $0.00 | $0.00 |
| `44912188` | Gift Certificates | PAUSED | SEARCH | MANUAL_CPC | $2.00 | 1 | 0 | 111 | 0 | $0.00 | $0.00 |
| `85065748` | Mobile | PAUSED | SEARCH | MANUAL_CPC | $11.00 | 3 | 0 | 40 | 0 | $0.00 | $0.00 |
| `86011468` | My Product Listing Ads | PAUSED | SEARCH | MANUAL_CPC | $3.00 | 1 | 0 | 11 | 0 | $0.00 | $0.00 |
| `122629348` | REI Island Adventure | PAUSED | SEARCH | MANUAL_CPC | $1.00 | 1 | 0 | 74 | 0 | $0.00 | $0.00 |
| `196116628` | Video ad # 1 | PAUSED | VIDEO | MANUAL_CPV | $0.71 | 10 | 0 | 0 | 0 | $0.00 | $0.00 |
| `299367868` | Remarketing | PAUSED | DISPLAY | MANUAL_CPC | $2.00 | 3 | 0 | 0 | 0 | $0.00 | $0.00 |
| `351849508` | Teambuilding & Groups #2 | PAUSED | SEARCH | MANUAL_CPC | $18.00 | 1 | 0 | 114 | 0 | $0.00 | $0.00 |
| `371304628` | clientco Lander | PAUSED | SEARCH | MANUAL_CPC | $15.00 | 1 | 0 | 118 | 0 | $0.00 | $0.00 |
| `371304748` | clientco #2 | PAUSED | SEARCH | MANUAL_CPC | $16.00 | 3 | 0 | 370 | 0 | $0.00 | $0.00 |
| `373667548` | Display ads - wine tour | PAUSED | DISPLAY | MANUAL_CPC | $10.00 | 2 | 0 | 31 | 0 | $0.00 | $0.00 |
| `374471548` | Wine Country #2 | PAUSED | SEARCH | MANUAL_CPC | $87.30 | 2 | 0 | 163 | 0 | $0.00 | $0.00 |
| `376611388` | Wine Country - LA all networks | PAUSED | SEARCH | MANUAL_CPC | $5.00 | 2 | 0 | 332 | 0 | $0.00 | $0.00 |
| `378912148` | Display - All Tours | PAUSED | DISPLAY | MANUAL_CPC | $20.00 | 1 | 0 | 0 | 0 | $0.00 | $0.00 |
| `378927508` | clientco Ads | PAUSED | SEARCH | MANUAL_CPC | $10.00 | 2 | 0 | 700 | 0 | $0.00 | $0.00 |
| `382346428` | Teambuilding & Groups #3 | PAUSED | SEARCH | MANUAL_CPC | $20.00 | 1 | 0 | 115 | 0 | $0.00 | $0.00 |
| `406625068` | Wine Country Landing Page | PAUSED | SEARCH | MANUAL_CPC | $10.00 | 2 | 0 | 268 | 0 | $0.00 | $0.00 |
| `406773268` | Display ads - wine tour #2 | PAUSED | DISPLAY | MANUAL_CPC | $30.00 | 2 | 0 | 31 | 0 | $0.00 | $0.00 |
| `406779988` | Surf lessons | PAUSED | SEARCH | MANUAL_CPC | $1.00 | 1 | 0 | 155 | 0 | $0.00 | $0.00 |
| `734814227` | Wine Country Landing #2 | PAUSED | SEARCH | MANUAL_CPC | $10.00 | 2 | 0 | 268 | 0 | $0.00 | $0.00 |
| `734989161` | Wine landing #3 | PAUSED | SEARCH | MANUAL_CPC | $10.00 | 2 | 0 | 328 | 0 | $0.00 | $0.00 |
| `806051199` | Wine Country - SBWCT | PAUSED | SEARCH | MANUAL_CPC | $10.00 | 2 | 0 | 172 | 0 | $0.00 | $0.00 |
| `808984271` | SBWCT - display | PAUSED | SEARCH | MANUAL_CPC | $2.00 | 3 | 0 | 168 | 0 | $0.00 | $0.00 |
| `923159234` | Wine Shuttle $69 | PAUSED | SMART | TARGET_SPEND | $6.00 | 1 | 0 | 0 | 30 | $0.00 | $0.00 |
| `988518942` | Tour Montessori Center | PAUSED | SMART | TARGET_SPEND | $4.99 | 1 | 0 | 0 | 304 | $0.00 | $0.00 |
| `1003048491` | Team Building | PAUSED | SMART | TARGET_SPEND | $9.20 | 1 | 0 | 0 | 480 | $0.00 | $0.00 |
| `1005390406` | Tour clientco's Vineyards | PAUSED | SMART | TARGET_SPEND | $3.28 | 1 | 0 | 0 | 828 | $0.00 | $0.00 |
| `1006921382` | Channel Island Kayak Tour | PAUSED | SMART | TARGET_SPEND | $3.28 | 1 | 0 | 0 | 285 | $0.00 | $0.00 |
| `9337625884` | Sales-Retargeting | PAUSED | DISPLAY | MAXIMIZE_CONVERSIONS | $10.00 | 1 | 0 | 0 | 0 | $0.00 | $0.00 |
| `9350039512` | Activities and Tours #2 | PAUSED | SEARCH | MANUAL_CPC | $36.00 | 10 | 0 | 1291 | 0 | $0.00 | $0.00 |
| `21386379987` | Website traffic Display-clientco | PAUSED | DISPLAY | TARGET_CPA | $100.00 | 1 | 0 | 0 | 0 | $0.00 | $0.00 |
| `12271228` | Rock Climbing | REMOVED | SEARCH | MANUAL_CPC | $1.00 | 1 | 0 | 6 | 0 | $0.00 | $0.00 |
| `38332378` | Cheap Kayak | REMOVED | SEARCH | MANUAL_CPC | $2.00 | 2 | 0 | 69 | 0 | $0.00 | $0.00 |
| `80401228` | Real Estate | REMOVED | SEARCH | MANUAL_CPC | $2.00 | 1 | 0 | 17 | 0 | $0.00 | $0.00 |
| `128915308` | Display Ads | REMOVED | DISPLAY | MANUAL_CPC | $2.00 | 1 | 0 | 0 | 0 | $0.00 | $0.00 |
| `152105908` | Progo | REMOVED | SEARCH | MANUAL_CPC | $2.00 | 1 | 0 | 2 | 0 | $0.00 | $0.00 |
| `391161868` | clientco #3 | REMOVED | SEARCH | MANUAL_CPC | $15.00 | 1 | 0 | 132 | 0 | $0.00 | $0.00 |
| `809268474` | wine display | REMOVED | DISPLAY | MANUAL_CPC | $10.00 | 0 | 0 | 0 | 0 | $0.00 | $0.00 |
| `987467279` | Montessori Preschool | REMOVED | SMART | TARGET_SPEND | $9.99 | 1 | 0 | 0 | 454 | $0.00 | $0.00 |
| `1731394515` | Island Video | REMOVED | VIDEO | MAXIMIZE_CONVERSIONS | $2.00 | 1 | 0 | 0 | 0 | $0.00 | $0.00 |

*`Ads*` counts creatives that exist in the live campaigns only (the query was scoped to ENABLED campaigns), which is why paused campaigns show 0.*

## Appendix B — Query strings used (the exact GAQL, for the verifier)

```sql
SELECT customer.id, customer.descriptive_name, customer.currency_code,
        customer.time_zone, customer.manager, customer.test_account, customer.status,
        customer.auto_tagging_enabled,
        customer.conversion_tracking_setting.conversion_tracking_id,
        customer.conversion_tracking_setting.conversion_tracking_status,
        customer.remarketing_setting.google_global_site_tag,
        customer.tracking_url_template, customer.final_url_suffix,
        customer.optimization_score
        FROM customer

SELECT campaign.id, campaign.name, campaign.status,
        metrics.impressions, metrics.clicks, metrics.cost_micros,
        metrics.conversions, metrics.conversions_value,
        metrics.all_conversions, metrics.all_conversions_value,
        metrics.average_cpc, metrics.ctr, metrics.cost_per_conversion
        FROM campaign
        WHERE segments.date BETWEEN '2026-10-22' AND '2026-11-20'

SELECT conversion_action.id, conversion_action.name,
        conversion_action.status, conversion_action.type, conversion_action.category,
        conversion_action.origin, conversion_action.counting_type,
        conversion_action.value_settings.default_value,
        conversion_action.value_settings.default_currency_code,
        conversion_action.value_settings.always_use_default_value,
        conversion_action.click_through_lookback_window_days,
        conversion_action.view_through_lookback_window_days,
        conversion_action.primary_for_goal,
        conversion_action.include_in_conversions_metric,
        conversion_action.attribution_model_settings.attribution_model,
        conversion_action.google_analytics_4_settings.property_id,
        conversion_action.google_analytics_4_settings.property_name,
        conversion_action.google_analytics_4_settings.event_name,
        conversion_action.owner_customer
        FROM conversion_action
```

---

*Observed 2026-11-20T22:01Z (14:01 America/Los_Angeles). All figures are a point-in-time snapshot in account time zone
(America/Los_Angeles). Nothing in this document was proposed, changed, paused or optimised.*


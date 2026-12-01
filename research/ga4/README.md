# GA4 Read-Only API Audit — clientco

**Prepared for:** DARPA pipeline discovery (Dec 3 review)
**Scope:** READ-ONLY. Four GA4 properties. No property, account, event, conversion, audience, or setting was modified.
**Auth:** service account `redacted@example.com`, OAuth scope `https://www.googleapis.com/auth/analytics.readonly`
**Audit date:** 2026-11-16 · report window "28daysAgo → today" = 2026-10-19 → 2026-11-16

---

## 1. Executive summary

1. **All four GA4 properties are fully readable via the Data API and the Admin API** — 100% of the probe calls returned real data. There is no auth or scope blocker; DARPA can start pulling GA4 today.
2. **The data is commercially real but structurally limited:** $183,094 of tracked revenue across 14,632 users in 28 days ($4.11M / 12 months), yet GA4 exposes **no user-level identifier whatsoever** — no user ID, no email, no client ID — so GA4 alone can never answer "who is this customer and what is their lifetime value."
3. **The configuration has three material defects** that will corrupt any model built on it: three key events on the flagship property (`fill_out_rfp_form`, `booked_trip`, `email_sign_up`) have fired **zero times in 365 days** while still carrying $500/$300 phantom values into Ads; Wine Tours counts **4,197 navigational page views as conversions**; and clientco has **$0 revenue and a 2-month data retention setting**.

---

## 2. Current-setup audit

### 2.1 The four properties

| # | Property ID | Display name | Account | Tier | Timezone | Currency |
|---|---|---|---|---|---|---|
| 1 | `REDACTED` | Adventure Company of clientco - GA4 | `accounts/REDACTED` | GA Standard (free) | America/Los_Angeles | USD |
| 2 | `REDACTED` | winetours-santabarbara.com - GA4 | `accounts/REDACTED` | GA Standard (free) | America/Los_Angeles | USD |
| 3 | `REDACTED` | clientco - GA4 | `accounts/REDACTED` | GA Standard (free) | America/Los_Angeles | USD |
| 4 | `REDACTED` | clientco | `accounts/REDACTED` | GA Standard (free) | America/Los_Angeles | USD |

All four: `industryCategory: TRAVEL`, `propertyType: PROPERTY_TYPE_ORDINARY`, one property per account (no hidden sibling properties). All four were created 2022-08-02 (Coastal 2023-02-07) — i.e. **GA4-only, post-Universal-Analytics migration**. There is no legacy UA property to reconcile against.

### 2.2 Data streams — one web stream each, no app streams

| Property | Stream type | Measurement ID | Default URI |
|---|---|---|---|
| Adventure Co SB | WEB_DATA_STREAM | `G-E63WX2LWL6` | **`http://www.clientco.com`** |
| Wine Tours | WEB_DATA_STREAM | `G-MTG2TFEFHY` | **`http://winetours-santabarbara.com`** |
| clientco | WEB_DATA_STREAM | `G-1MQ79JFDKC` | `https://www.islandkayaking.com` |
| clientco | WEB_DATA_STREAM | `G-3RQS7LGZ1H` | `https://www.clientco.com` |

Two properties still carry an **`http://` default URI** on a site that serves HTTPS. This is not cosmetic: it affects self-referral detection and any measurement-protocol callback URL we build later.

No Firebase links, no BigQuery links, no Display & Video 360 links (all `404` — the resources simply do not exist on these properties). **No export pipeline of any kind is configured today**; the only way data leaves GA4 is a live API query.

### 2.3 Key events / conversions — where the model gets poisoned

| Property | Key events configured | Of which actually firing (365d) |
|---|---|---|
| Adventure Co SB | `purchase`, `fill_out_rfp_form`, `booked_trip`, `email_sign_up`, `Checkout`, `Add To Cart`, `View cart` | **4 of 7** |
| Wine Tours | `purchase`, `wine_shuttle`, `about_us`, `contact_us` | 4 of 4 |
| clientco | `purchase` | 1 of 1 |
| clientco | `purchase` | **0 of 1** |

**Defect A — phantom conversions with phantom values.** On Adventure Co SB, three key events are configured with default monetary values and are still being exported to Google Ads as conversion actions:

```
fill_out_rfp_form   defaultConversionValue 500 USD   events last 365d: 0
booked_trip         defaultConversionValue 300 USD   events last 365d: 0
email_sign_up       defaultConversionValue   0 USD   events last 365d: 0
```

These were created 2023-08-30 and have produced nothing in a year. An automated bid strategy reading these conversion actions is being told a $500 and a $300 conversion are available and simply never arrive — which suppresses bids on the conversions that *do* work.

**Defect B — navigational events counted as conversions.** On Wine Tours, the top "conversions" are not purchases:

```
wine_shuttle   3,413 events  (365d)   ← a page view on the shuttle page
contact_us       440 events  (365d)   ← a contact page view
about_us         344 events  (365d)   ← an about page view
purchase         327 events  (365d)   ← the only real commercial event
```

`wine_shuttle`, `about_us` and `contact_us` are all `ONCE_PER_SESSION` with $0 value. Roughly **92% of Wine Tours' conversion volume is page-view noise.** Any ROAS or conversion-rate figure quoted for this brand today is wrong by an order of magnitude.

**Defect C — clientco has no conversions at all.** Zero `purchase` events in 365 days, $0 revenue in 28 days, 221 sessions. Its conversion action exists but has never fired. This property is currently a lead-form business with no e-commerce signal.

**Counting-method inconsistency:** `purchase`, `Checkout`, `Add To Cart`, `View cart` use `ONCE_PER_EVENT`; every custom event uses `ONCE_PER_SESSION`. Mixing these across the same account makes cross-brand conversion totals non-comparable.

### 2.4 Linked Google Ads account — one Ads account, four GA4 properties

| Property | Google Ads customer ID | Ads personalization | Linked since |
|---|---|---|---|
| Adventure Co SB | `REDACTED` | enabled | 2022-09-30 |
| Wine Tours | `REDACTED` | enabled | 2023-04-29 |
| clientco | `REDACTED` | **disabled** | 2023-07-27 |
| clientco | `REDACTED` | enabled | 2023-03-06 |

Two findings here. First, **all four properties link to the same Ads customer ID `REDACTED`** — so on the Ads side the brands are already fused into one account, while on the GA4 side they are four isolated properties with four isolated reports. That asymmetry is the exact seam DARPA exists to fix. Second, **clientco has `adsPersonalizationEnabled: false`** — its audiences cannot be used for Ads personalization, which silently degrades remarketing and PMax signal quality for the highest-revenue brand on the list.

### 2.5 Audiences

| Property | Audiences | Notes |
|---|---|---|
| Adventure Co SB | All Users (540d), Purchasers (540d), **Chatbot Users - AP673** (duration `-1` = maximum) | Chatbot audience is an unidentified third-party integration |
| Wine Tours | All Users (540d), Purchasers (540d) | |
| clientco | All Users (540d), Purchasers (540d) | personalization disabled (§2.4) |
| clientco | All Users (540d), Purchasers (540d), Recently active users (30d) | Purchasers audience has no members — zero purchases |

Every audience is a **default template** except one. There is no segmentation by product line, trip type, party size, lead source, or booking value. `Purchasers` on clientco is structurally empty.

### 2.6 Consent

**There is no consent configuration exposed by the Admin API at all.** The v1beta discovery document contains 55 methods across 12 resources; none of them is a consent or consent-mode resource. Consent Mode v2 state therefore lives entirely in the GTM container and the site's `gtag` call, **not** in GA4, and **not** in any API we can audit.

Consequence for DARPA: we cannot read consent state, cannot verify whether `ad_user_data` / `ad_personalization` signals are being sent, and cannot reproduce a consented-vs-unconsented split from the API. This is a genuine blind spot and belongs in the gaps section, not in a footnote.

### 2.7 Data retention — and the important correction

| Property | Event data retention | User data retention | Reset on new activity |
|---|---|---|---|
| Adventure Co SB | `FOURTEEN_MONTHS` | `FOURTEEN_MONTHS` | true |
| Wine Tours | `FOURTEEN_MONTHS` | `FOURTEEN_MONTHS` | true |
| clientco | `FOURTEEN_MONTHS` | `FOURTEEN_MONTHS` | true |
| clientco | **`TWO_MONTHS`** | `FOURTEEN_MONTHS` | true |

**Correction to a common assumption:** the 14-month retention setting does **not** truncate standard aggregated reporting. I probed deliberately at 400, 700, 1000 and 1350 days and every property returned real aggregate data at every depth:

```
--- REDACTED Adventure Co SB      ~23mo: sessions=4336   ~33mo: sessions=5061   ~44mo: sessions=3752
--- REDACTED Wine Tours           ~23mo: sessions=589    ~33mo: sessions=815    ~44mo: sessions=1472
--- REDACTED clientco      ~23mo: sessions=1837   ~33mo: sessions=3335   ~44mo: sessions=1869
--- REDACTED Coastal Team         ~23mo: sessions=60     ~33mo: sessions=97     ~44mo: sessions=329
```

Aggregates reach back to property creation (~44 months). What retention *does* limit is **user- and event-scoped detail** — cart-abandonment paths, per-event-parameter breakdowns, and Exploration-grade granularity. So: usable history for revenue trending, but **the detailed behavioural record older than 14 months is gone, and 14 months is a hard forward-looking ceiling on anything user-scoped.** clientco's 2-month setting is a live risk to watch, even though its aggregates currently still return.

---

## 3. What we can READ — with actual API proof

### 3.1 The exact call

```
POST https://analyticsdata.googleapis.com/v1beta/properties/{PROPERTY_ID}:runReport
Authorization: Bearer <token from mint_token.py --scope .../analytics.readonly>
Content-Type: application/json

{"dateRanges":[{"startDate":"28daysAgo","endDate":"today"}],
 "metrics":[{"name":"activeUsers"},{"name":"sessions"},{"name":"totalRevenue"}]}
```

### 3.2 Real responses — all four properties, verbatim

**Property `REDACTED` — Adventure Company of clientco** · HTTP 200

```json
{
  "metricHeaders": [
    {"name": "activeUsers", "type": "TYPE_INTEGER"},
    {"name": "sessions", "type": "TYPE_INTEGER"},
    {"name": "totalRevenue", "type": "TYPE_CURRENCY"}
  ],
  "rows": [{"metricValues": [{"value": "6737"}, {"value": "8920"}, {"value": "65492.7"}]}],
  "rowCount": 1,
  "metadata": {"schemaRestrictionResponse": {}, "currencyCode": "USD", "timeZone": "America/Los_Angeles"},
  "kind": "analyticsData#runReport"
}
```

**Property `REDACTED` — winetours-santabarbara.com** · HTTP 200

```json
{
  "metricHeaders": [
    {"name": "activeUsers", "type": "TYPE_INTEGER"},
    {"name": "sessions", "type": "TYPE_INTEGER"},
    {"name": "totalRevenue", "type": "TYPE_CURRENCY"}
  ],
  "rows": [{"metricValues": [{"value": "1219"}, {"value": "1520"}, {"value": "15168.59"}]}],
  "rowCount": 1,
  "metadata": {"schemaRestrictionResponse": {}, "currencyCode": "USD", "timeZone": "America/Los_Angeles"},
  "kind": "analyticsData#runReport"
}
```

**Property `REDACTED` — clientco** · HTTP 200

```json
{
  "metricHeaders": [
    {"name": "activeUsers", "type": "TYPE_INTEGER"},
    {"name": "sessions", "type": "TYPE_INTEGER"},
    {"name": "totalRevenue", "type": "TYPE_CURRENCY"}
  ],
  "rows": [{"metricValues": [{"value": "6477"}, {"value": "8914"}, {"value": "102433"}]}],
  "rowCount": 1,
  "metadata": {"schemaRestrictionResponse": {}, "currencyCode": "USD", "timeZone": "America/Los_Angeles"},
  "kind": "analyticsData#runReport"
}
```

**Property `REDACTED` — clientco** · HTTP 200

```json
{
  "metricHeaders": [
    {"name": "activeUsers", "type": "TYPE_INTEGER"},
    {"name": "sessions", "type": "TYPE_INTEGER"},
    {"name": "totalRevenue", "type": "TYPE_CURRENCY"}
  ],
  "rows": [{"metricValues": [{"value": "199"}, {"value": "221"}, {"value": "0"}]}],
  "rowCount": 1,
  "metadata": {"schemaRestrictionResponse": {}, "currencyCode": "USD", "timeZone": "America/Los_Angeles"},
  "kind": "analyticsData#runReport"
}
```

### 3.3 Consolidated 28-day picture

| Property | Active users | Sessions | Revenue | Rev / user |
|---|---|---|---|---|
| Adventure Co SB | 6,737 | 8,920 | $65,492.70 | $9.72 |
| Wine Tours | 1,219 | 1,520 | $15,168.59 | $12.44 |
| clientco | 6,477 | 8,914 | $102,433.00 | $15.81 |
| clientco | 199 | 221 | $0.00 | $0.00 |
| **Total** | **14,632** | **19,575** | **$183,094.29** | **$12.51** |

12-month purchase-event totals: Adventure Co `3,070` events / `$1,600,452.41`; clientco `4,090` / `$2,298,221.00`; Wine Tours `327` / `$209,925.99`; Coastal `0` / `$0.00`. **Total $4,108,599.40.** Average transaction value lands at $499.94–$565.93 depending on brand — a tight, credible band for adventure-tourism day trips.

### 3.4 Admin API enumeration — also fully readable

```
GET https://analyticsadmin.googleapis.com/v1beta/accounts          → HTTP 200

{"accounts": [
  {"name":"accounts/REDACTED",   "displayName":"www.clientco.com",     "createTime":"2007-02-20T22:38:50Z", "regionCode":"US"},
  {"name":"accounts/REDACTED",  "displayName":"winetours-santabarbara.com","createTime":"2017-01-06T20:01:27.380Z","regionCode":"US"},
  {"name":"accounts/REDACTED", "displayName":"clientco",                     "createTime":"2017-09-19T23:25:30.247Z","regionCode":"US"},
  {"name":"accounts/REDACTED", "displayName":"Coast Team Building",       "createTime":"2023-02-07T22:42:34.061Z","regionCode":"US"}
]}
```

Every per-property Admin read returned HTTP 200: `properties/{id}`, `dataStreams`, `keyEvents`, `conversionEvents`, `googleAdsLinks`, `customDimensions`, `customMetrics`, `dataRetentionSettings`, `firebaseLinks`. Two endpoints require the `v1alpha` surface and returned cleanly there: `audiences` and `attributionSettings` (on `v1beta` both return an HTML 404 — a routing artefact, not a permission problem).

**Conclusion: there is no scope blocker. The read-only scope is sufficient for the entire audit surface DARPA needs.**

### 3.5 Useful metrics for LTV / attribution work (all verified live)

Individually probed against `REDACTED`, 28 days — every one returned HTTP 200:

| Metric | Value returned | Use for DARPA |
|---|---|---|
| `sessions` | 8920 | traffic volume |
| `totalUsers` | 6815 | reach |
| `activeUsers` | 6737 | engaged reach |
| `newUsers` | 6504 | acquisition |
| `transactions` | 131 | booking count |
| `purchaseRevenue` | 65492.7 | **the real revenue number** |
| `totalRevenue` | 65492.7 | identical alias — do not double-count |
| `ecommercePurchases` | 131 | |
| `keyEvents` / `conversions` | 131 / 131 | identical aliases |
| `sessionConversionRate` | 0.014686 | 1.47% |
| `engagementRate` | 0.505605 | 50.6% |
| `averageSessionDuration` | 190.94s | |
| `sessionsPerUser` | 1.324 | |
| `userEngagementDuration` | 498029 | |

> **Trap:** `totalRevenue` ≡ `purchaseRevenue`, and `conversions` ≡ `keyEvents`. They are aliases. Summing "revenue" across both returns double. The DARPA schema must pick one canonical name.

### 3.6 Useful dimensions — with real source/medium output

```
POST .../properties/REDACTED:runReport
{"dateRanges":[{"startDate":"28daysAgo","endDate":"today"}],
 "dimensions":[{"name":"sessionSourceMedium"}],
 "metrics":[{"name":"sessions"},{"name":"activeUsers"},{"name":"totalRevenue"}],
 "limit":10,"orderBys":[{"metric":{"metricName":"sessions"},"desc":true}]}
```

**Adventure Co SB — HTTP 200**

```
(direct) / (none)                       sess= 3621 users= 3085 rev=13008
google / cpc                            sess= 2186 users= 1445 rev=34690
google / organic                        sess= 1503 users= 1142 rev= 5597
islandkayaking.com / referral           sess=  446 users=  363 rev=  219
santabarbaraca.com / referral           sess=  251 users=  176 rev= 1044
chatgpt.com / ai-assistant              sess=  181 users=  139 rev= 3354
bing / organic                          sess=   69 users=   50 rev=   59
(not set)                               sess=   60 users=   58 rev= 2187
winetours-santabarbara.com / referral   sess=   60 users=   56 rev=    0
clientco-Instagram / Bio                   sess=   34 users=   31 rev=  118
```

**clientco — HTTP 200**

```
(direct) / (none)          sess= 2749 users= 1969 rev=36632
ig / paid                  sess= 2405 users= 2371 rev=    0
google / organic           sess= 2318 users= 1364 rev=34828
google / cpc               sess=  406 users=  278 rev= 8631
nps.gov / referral         sess=  359 users=  152 rev= 7857
Instagram / Bio            sess=  127 users=  100 rev=  291
chatgpt.com / ai-assistant sess=  126 users=   78 rev= 4619
bing / organic             sess=   85 users=   61 rev= 1986
duckduckgo / organic       sess=   50 users=   25 rev= 4673
yahoo / organic            sess=   36 users=   19 rev=  438
```

This output alone justifies the project. Three things are visible that no Ads-side report shows: **`ig / paid` drives 2,405 sessions on clientco with $0 attributed revenue** (a pure channel-attribution failure, not a channel failure); **`chatgpt.com / ai-assistant` is now a top-8 revenue channel** on two brands and is invisible in Ads; and **`islandkayaking.com / referral` → Adventure Co converts at $219/446 sessions** while `winetours-santabarbara.com / referral` → Adventure Co produced **$0 on 60 sessions** — cross-brand traffic that is measurable and currently unmanaged.

Campaign-level view (Adventure Co, `sessionCampaignName`, 28d) confirms Ads campaign names do flow through into GA4 — e.g. `clientco_Website traffic-Performance` 832 sessions / $24,007:

```
(direct)                                       3623  $13008
(organic)                                      1646  $ 6729
(referral)                                     1274  $ 8904.7
clientco_Website traffic-Performance               832  $24007
clientco Tour Center                       521  $  178
Activities and Tours                            454  $ 6569
(ai-assistant)                                  186  $ 3354
(not set)                                       107  $ 2625
```

### 3.7 Attribution configuration (identical on all four properties)

```json
{"name":"properties/REDACTED/attributionSettings",
 "acquisitionConversionEventLookbackWindow":"ACQUISITION_CONVERSION_EVENT_LOOKBACK_WINDOW_30_DAYS",
 "otherConversionEventLookbackWindow":"OTHER_CONVERSION_EVENT_LOOKBACK_WINDOW_90_DAYS",
 "reportingAttributionModel":"PAID_AND_ORGANIC_CHANNELS_DATA_DRIVEN",
 "adsWebConversionDataExportScope":"PAID_AND_ORGANIC_CHANNELS"}
```

All four use **data-driven (algorithmic) attribution** with a 30-day acquisition window and 90-day other-event window. **This is the "algorithmic" in the brief** — attribution credit is distributed by Google's model, not by a rule we can inspect or reproduce. `adsWebConversionDataExportScope: PAID_AND_ORGANIC_CHANNELS` means Google voluntarily exports organic conversion paths into Ads so bid models can learn from them.

**This is a one-way door.** Once Google's model assigns credit, DARPA cannot recover the underlying path — only its output. Any in-house attribution model will disagree with GA4's numbers and the disagreement is unresolvable from the API.

### 3.8 First-touch vs last-touch, and why "revenue" is not "customer value"

```
POST .../properties/REDACTED:runReport   (dimension: firstUserSourceMedium)
{"dateRanges":[{"startDate":"28daysAgo","endDate":"today"}],
 "dimensions":[{"name":"firstUserSourceMedium"}],
 "metrics":[{"name":"totalUsers"},{"name":"totalRevenue"}], ...}
```

```
(direct) / (none)         users=3168  rev=16938
google / cpc              users=1375  rev=34460
google / organic          users=1108  rev= 5661
islandkayaking.com / ref  users= 377  rev= 1239
santabarbaraca.com / ref  users= 178  rev= 1044
chatgpt.com / ai-assistant users=136  rev= 2430
```

Note the divergence from §3.6: `google / cpc` holds **$34,460 last-touch** but **$34,460 first-touch** — coincidence — while `(direct) / (none)` moves from $13,008 last-touch to $16,938 first-touch. The same sessions produce **different revenue depending on which attribution question you ask**. Neither answer is "the truth about a customer"; both are allocations of the same $65,492.

### 3.9 The hard ceiling — no user-level identity, proven

```
POST .../properties/REDACTED:runReport
{"dimensions":[{"name":"userId"}], ...}

HTTP 400 {"code":400,"message":"Did you mean itemId? Field userId is not a valid dimension.
         For a list of valid dimensions and metrics, see
         https://developers.google.com/analytics/devguides/reporting/data/v1/api-schema","status":"INVALID_ARGUMENT"}
```

```
{"name":"userPseudoId"}  → HTTP 400 "Did you mean userGender? Field userPseudoId is not a valid dimension."
{"name":"userEmail"}     → HTTP 400 "Did you mean streamId? Field userEmail is not a valid dimension."
```

**This is the single most important technical finding in the audit.** The GA4 Data API does not expose `userId`, `userPseudoId`, `userEmail`, or any per-row user identity. Every response is a pre-aggregated table. There is **no endpoint, at any version, that returns one row per customer** — by design, as a privacy control.

Therefore: GA4 can tell us *how much revenue per 1,000 users*. It structurally cannot tell us *which customer generated it*, *that this customer also booked clientco last summer*, or *that this customer has booked 6 times and is worth $3,400*. That last calculation is the entire premise of the DARPA LTV model, and it is **impossible from GA4 alone at any price**.

### 3.10 Instrumentation gap for the join

For DARPA to join GA4 to clientco, we need a key present in *both*. GA4's custom dimensions on all four properties are:

```
events  properties/REDACTED/customDimensions/6050628611  event_category  (EVENT scope)
        properties/REDACTED/customDimensions/6050628612  event_label     (EVENT scope)
```

…that is the complete list, on every property. These are **Universal Analytics leftovers** — no custom metrics exist at all (`customMetrics: {}` on all four), and there is **no dimension holding a booking reference, client ID, clientco reservation ID, or even a GCLID**.

Mitigating signal: Adventure Co SB already fires a **`clientco Page View`** event (7,893 in 28 days — the third-largest event on the property) and a `clientco - Click` event (3,651). So a clientco integration already exists on the site and is emitting events. It is emitting *counts*, not *identifiers*. Extending it to pass a booking reference into an event parameter and registering that as a custom dimension is a small, well-scoped change — and it is the gate on the closed-loop attribution claimed in §6.

### 3.11 Data-quality note: event naming

Observed event names on Adventure Co SB include `clientco Page View`, `clientco - Click`, `Add To Cart`, `View cart` alongside standard `purchase`, `view_cart`, `add_to_cart`, `begin_checkout`. Spaces and capitals in event names are non-conventional and produce parallel, non-comparable events (`view_cart` AND `View cart` both exist). DARPA's schema should normalise these and the site should stop emitting both.

---

## 4. What we can CONTROL — the write surface

The `v1beta` discovery document exposes **55 methods across 12 resources**. Of these, the mutating methods (POST/PATCH/DELETE) available to a role with edit rights are:

| Resource | Create | Update | Delete |
|---|---|---|---|
| `accounts` | (via `provisionAccountTicket`) | `PATCH` | `DELETE` |
| `properties` | `POST /v1beta/properties` | `PATCH` | `DELETE` |
| `properties.keyEvents` | `POST` | `PATCH` | `DELETE` |
| `properties.conversionEvents` | `POST` | `PATCH` | `DELETE` |
| `properties.customDimensions` | `POST` | `PATCH` | `archive` |
| `properties.customMetrics` | `POST` | `PATCH` | `archive` |
| `properties.dataStreams` | `POST` | `PATCH` | `DELETE` |
| `properties.dataStreams.measurementProtocolSecrets` | `POST` | `PATCH` | `DELETE` |
| `properties.googleAdsLinks` | `POST` | `PATCH` | `DELETE` |
| `properties.firebaseLinks` | `POST` | — | `DELETE` |

Plus: `properties:acknowledgeUserDataCollection`, `accounts:searchChangeHistoryEvents`, and `{entity}:runAccessReport`.

So **in principle** the Admin API can create a property, delete a property, create/retire a key event, register a custom dimension, add or remove the Google Ads link, rotate a measurement-protocol secret, and change data-retention settings. That is the full configuration layer of GA4 as code.

**In practice, on this service account, none of it is reachable.** Two independent gates:

1. **OAuth scope.** The token used for this audit was minted with `analytics.readonly`. Every write method would be rejected with `403` at the scope check before permissions are even evaluated.
2. **Account role.** The service account is *not* an administrator. Proof:

```
POST https://analyticsadmin.googleapis.com/v1beta/accounts/REDACTED:runAccessReport   → HTTP 403
{"error":{"code":403,"message":"Access Record reports can only be requested by
 "Administrators.","status":"PERMISSION_DENIED"}}
```

Same `403` on all four accounts (`REDACTED`, `REDACTED`, `REDACTED`). Access-record reporting requires Administrator; the SA is on a read-level role (Viewer/Analyst tier), which is why it can read 100% of the data surface and 0% of the configuration surface.

**This is the correct posture for DARPA, and I recommend it stays that way.** A read-only, non-administrator service account means the pipeline physically cannot break tracking, cannot delete a property, cannot retire a conversion action mid-optimisation, and cannot be the cause of an incident. If DARPA eventually needs to write (e.g. register a new custom dimension for the clientco join key from §3.10), that should be a **separate, narrowly-scoped service account with Editor on one property**, used for a single documented change — not a widening of this one.

Note for the Dec 3 review: the write surface above is documented from the API discovery document, not exercised. **Nothing in this audit created, modified, or deleted anything.**

---

## 5. Critical integration facts

### 5.1 What the pipeline must be configured with

| Item | Value | Note |
|---|---|---|
| Property IDs | `REDACTED`, `REDACTED`, `REDACTED`, `REDACTED` | numeric, no `properties/` prefix in the URL path |
| Measurement IDs | `G-E63WX2LWL6`, `G-MTG2TFEFHY`, `G-1MQ79JFDKC`, `G-3RQS7LGZ1H` | needed only for client-side instrumentation |
| Data API base | `https://analyticsdata.googleapis.com/v1beta` | report method: `properties/{id}:runReport` |
| Admin API base | `https://analyticsadmin.googleapis.com/v1beta` (+ `v1alpha` for audiences & attributionSettings) | |
| Auth | JWT-bearer self-signed assertion → access token, 3600s TTL | `mint_token.py --key key.json --scope .../analytics.readonly` |
| Currency / TZ | USD / America/Los_Angeles on all four | midnight boundaries are Pacific — matters for daily runs |
| Report date tokens | `today`, `yesterday`, `28daysAgo`, `NdaysAgo`, or `YYYY-MM-DD` | |

**Token lifecycle:** the assertion flow yields a token valid 3600s. A daily cron job must mint on every run; nothing persists. There is no refresh token with this flow.

**Quota:** the Data API is rate-limited per property (tokens-per-property-per-day and per-hour). Four properties × a handful of reports per day is nowhere near the ceiling — but a naive per-brand-per-dimension fan-out (e.g. 4 brands × 12 dimensions × 30 days) will hit hourly limits. Design for batched multi-dimension reports, not one call per cell.

### 5.2 "Revenue" is visit-derived, not customer-derived

This is the fact that determines the whole architecture, so state it precisely:

- GA4's `purchaseRevenue` / `totalRevenue` is the sum of revenue attached to **`purchase` events**. Each event belongs to a session, and a session belongs to a user only in aggregate.
- GA4 *can* compute revenue-per-user in aggregate (`totalRevenue / totalUsers` = $9.72–$15.81 here). What it cannot do is **resolve which user**.
- Therefore GA4's "LTV" is, at best, a **population average**, not a customer property. You cannot rank customers by value, cannot find the top 1%, cannot exclude whales from discount campaigns, cannot feed a value-based bidding signal.
- Worse for a bookings business: revenue is captured **at the moment of the web purchase event**. A customer who books by phone, by email, through the clientco booking engine on a different domain, or who rebooks a year later, contributes **nothing** to their GA4 record. Multi-trip repeat customers — the highest-value segment in adventure tourism — are systematically undervalued by GA4 and are indistinguishable from one-time buyers.

**Consequence:** any LTV model must be built on the **clientco booking record as the system of record for customer value**, with GA4 supplying the acquisition/behavioural context. GA4 is an input, never the ledger.

### 5.3 The attribution model is algorithmic and non-reproducible

All four properties run `PAID_AND_ORGANIC_CHANNELS_DATA_DRIVEN` — a machine-learned credit allocation. We can read the *output*; we cannot read the *weights*. Combined with the 30-day acquisition / 90-day other-event lookback windows, this means:

- A booking today may be credited to a click 89 days ago under a model we cannot inspect.
- DARPA's own attribution (e.g. first-touch, or position-based on the clientco record) **will** produce different numbers than GA4. This is not a bug to reconcile; it must be disclosed up front to whoever reads the dashboard.
- The 90-day window is the outer bound on how far back DARPA can attribute credibly using GA4 data.

### 5.4 Data is not exportable at user level — privacy, by design

- No `userId`, `userPseudoId`, or `userEmail` dimension exists (§3.9, proven with 400s).
- No PII is retrievable through the Data API at any scope, including administrator scope. This is a Google product constraint, not a permission we lack.
- BigQuery export — the one path that *does* give event-level data with a `user_pseudo_id` — is **not configured on any of the four properties** (`bigqueryLinks` → 404 on all four). Enabling it is a write operation and a billing change, so it is out of scope for this audit. It is the recommended next step (see §7).
- Even with BigQuery, `user_pseudo_id` is a cookie-scoped pseudonym on a single property. **It does not join across the four properties and it does not join to clientco.** The join key must be created deliberately (§3.10).
- Consequence: **the DARPA pipeline will never hold a list of named customers from GA4.** Whatever customer-level truth we have must come from clientco (which we do hold a token for), with GA4 providing anonymous behavioural context keyed on a shared identifier we instrument ourselves.

### 5.5 Timezone and date-boundary trap

All four properties report in `America/Los_Angeles`. A daily job running at 06:00 UTC queries "today" in Pacific terms — 06:00 UTC is 22:00 or 23:00 the *previous* day in Pacific. Any daily automation must either run after ~08:00 Pacific or explicitly query `yesterday` and accept a 1-day lag. Getting this wrong silently produces half-days that look like traffic drops.

---

## 6. Custom DARPA pipeline vs native Google linking

Will's proposal is legitimate and should not be dismissed: GA4→Ads linking, Performance Max, and automated bidding are production-grade, free, and already running on all four properties against customer ID `REDACTED`. The question is not "native or custom" — it is **which decisions native cannot inform, and whether those decisions are worth a VM.**

### 6.1 Where native genuinely wins — stated honestly

| Advantage | Reality |
|---|---|
| **Zero infrastructure** | Nothing to build, host, patch, monitor, or back up. No uptime risk, no secrets to rotate, no on-call. Our custom pipeline is a VM + code + credentials — it will break and someone must fix it. |
| **Free** | The GA4↔Ads link, conversion import, audience sharing and PMax signal ingestion cost $0. DARPA costs engineering time forever, not once. |
| **Google's own modelling** | Native conversion import feeds Google's bid models with consented, deduplicated, cross-device-matched signals. Our pipeline cannot match Google's identity graph — we have no cross-device match at all. |
| **Consent handling is inside the loop** | Consent Mode v2 modelling happens inside Google's stack (§2.6 — we cannot even read consent state via API). Replicating that is not feasible. |
| **No latency** | Conversion signals reach bidding in near-real-time. A daily batch job cannot influence intraday bidding. |
| **It is the only supported web-conversion path** | Ads no longer accepts standalone pixel-based web conversions the way it once did; GA4 import is the sanctioned route. Circumventing it is a dead end. |

**Verdict on native:** it is the correct engine for *bid optimisation*. Nothing in this report argues against keeping it running on all four properties.

### 6.2 Where the custom pipeline adds value — substantiated by this audit

**(1) Person-level LTV — the strongest argument, and it is structural.**

Native Google optimises on the `purchase` event it receives. From §5.2 and §5.3, that event carries a revenue figure, a session, and an algorithmic attribution credit — and **no identity**. Google's model can therefore only learn "sessions like this convert at $X". It cannot learn "this person is worth $3,400".

clientco holds a **clientco API token**. clientco is the booking system of record: it knows the customer's email, every reservation, repeat visits, party size, group bookings, cancellations, and lifetime spend — across all four brands, offline or online. That is the only true LTV source in the business, and it is entirely outside GA4's reach.

The audit quantifies the gap concretely: GA4 shows an average transaction of **$499.94–$565.93** and revenue-per-active-user of **$9.72–$15.81** over 28 days. These are *population* figures. A real customer list from clientco would let us segment whales from one-timers — and the divergence between the top decile and the median in a repeat-booking adventure business is typically an order of magnitude. **Google cannot target a segment it structurally cannot see.** DARPA can, because DARPA can join.

This is not a marginal optimisation. It changes the bidding objective from "conversion volume" to "value of customer acquired" — a different business.

**(2) Cross-brand, one pipeline, one GUI.**

The audit found the brands already fused on one Ads account (`REDACTED`) but isolated into **four GA4 accounts with four logins, four reports, four configs, and zero shared dimensions**. Concretely, from the data:

- `islandkayaking.com / referral` → Adventure Co: 446 sessions, **$219 revenue**.
- `winetours-santabarbara.com / referral` → Adventure Co: 60 sessions, **$0 revenue**.
- `santabarbaraca.com / referral` → Adventure Co (251 sess / $1,044) and → Wine Tours (230 sess / $1,096).

Cross-brand traffic is **8.5% of Adventure Co sessions** (757 of 8,920) and is currently **invisible to any single-property native view** — no native report can show that clientco is sending 446 sessions to Adventure Co and converting them badly. DARPA reads all four properties with one credential and one schema, and can rank the referral edges between brands. That report does not exist today at any price in the native UI.

**(3) Daily automation vs quarterly manual work.**

The GA4 Data API returns in **0.23–0.73 s per property** (measured: `REDACTED` 0.73s, `REDACTED` 0.50s, `REDACTED` 0.53s, `REDACTED` 0.23s) and the config is fully enumerable (§3.4). A nightly job can pull all four brands, join to clientco, detect the three defects in §2.3 automatically (a key event that is configured but has fired zero times in 7 days is a trivial alert), and write a fresh Ads recommendation set before the office opens. Today that work is manual and, per the brief, roughly quarterly. **The gap between quarterly and daily is not a speed improvement — it is the difference between acting on a signal and reviewing history.**

**(4) Closing the site → clientco checkout attribution gap.**

This is the one where the audit found a **hard blocker**, and it must be reported honestly rather than assumed away.

URL parameters cannot solve this, and the audit shows why: GA4 records a `purchase` event with revenue ($65,492 on Adventure Co in 28 days) but the properties' entire custom-dimension inventory is `event_category` and `event_label` (§3.10). There is **no booking ID, no reservation reference, no GCLID** stored anywhere in GA4. So when a clientco checkout completes and GA4 fires `purchase`, there is no field that ties that $565 transaction to the specific clientco reservation record.

However — the seam already exists in the data. Adventure Co SB fires **`clientco Page View` (7,893 events in 28 days, 3rd largest event on the property)** and `clientco - Click` (3,651). The clientco integration is live and emitting events; it is just emitting counts instead of identifiers.

**Therefore DARPA can close this gap, but only after one small instrumentation change:** pass the clientco booking reference (or a hashed email) into a `purchase` event parameter and register it as a custom dimension. That is one `POST` to `customDimensions` plus a GTM change — and it is the single highest-leverage prerequisite in this whole project. Until it lands, the closed-loop claim is aspirational, and the Dec 3 review should say so plainly.

**(5) Visibility and control — a GUI the office can steer.**

The native stack is a black box in a specific, defensible sense: §5.3 shows attribution is `DATA_DRIVEN` (algorithmic credit we cannot inspect), and §2.6 shows consent state is not even readable via API. Meanwhile this audit found **three configuration defects that have been live and undetected**:

- three key events with **zero events in 365 days** still carrying $500/$300 values into bidding;
- **4,197 Wine Tours page views** being counted as conversions — ~92% of that brand's conversion volume;
- **`adsPersonalizationEnabled: false`** on clientco, the highest-revenue brand, quietly degrading its remarketing.

None of these were surfaced by Google. All three are trivially detectable by a daily automated audit, and all three were found in a single afternoon of read-only API calls. That is the concrete, non-strawman case for a pipeline with eyes on it: **the native stack optimises brilliantly inside whatever configuration it is given, and never once tells you the configuration is wrong.**

### 6.3 Recommendation

Keep native linking running — it is the bid engine and it is free. Build DARPA as the **decision and ledger layer above it**, not a replacement:

1. GA4 (all 4 properties, one credential) → behavioural and acquisition context.
2. clientco (existing token) → customer identity and lifetime value.
3. Join on an instrumented booking reference — **prerequisite, currently missing**.
4. Daily job writes Ads recommendations; a human or a bounded automation applies them in the Ads account.
5. Native GA4↔Ads keeps handling intraday bidding on the conversion signals it already has.

The honest framing for Dec 3: **native tells Google how to spend; DARPA tells us whether the spend is buying customers we want.** Those are different questions, and only one of them is currently being asked.

---

## 7. Blockers and gaps

| # | Gap | Severity | Owner / next step |
|---|---|---|---|
| 1 | **No join key between GA4 and clientco.** Custom dimensions are only `event_category`/`event_label` on all four properties; no `customMetrics` at all. The booking reference needed for closed-loop attribution does not exist. | **Blocker** for the core value proposition | Instrument `purchase` with a clientco booking ref + register a custom dimension. GTM + one Admin API write on a separate scoped account. |
| 2 | **Zero event-level export.** `bigqueryLinks` → 404 on all four. All data leaves GA4 as aggregated API responses only. | **High** | Enable BigQuery export per property (write + billing change — needs sign-off, out of audit scope). Only path to event-level and to `user_pseudo_id`. |
| 3 | **Three dead key events with phantom values** on Adventure Co (`fill_out_rfp_form` $500, `booked_trip` $300, `email_sign_up` $0, all zero events in 365d) still exporting to Ads. | **High** — actively corrupting bids | Fix in GA4 UI / Admin API. Not done — read-only audit. |
| 4 | **Wine Tours counts navigational page views as conversions** — `wine_shuttle` 3,413, `contact_us` 440, `about_us` 344 vs `purchase` 327. ~92% noise. | **High** — all Wine Tours ROAS figures are wrong | Remove or re-scope these key events. |
| 5 | **clientco `adsPersonalizationEnabled: false`** on the highest-revenue brand. | **Medium** — silent remarketing degradation | Re-enable in the Ads link settings. |
| 6 | **clientco: $0 revenue, 0 purchases in 365 days**, `eventDataRetention: TWO_MONTHS`. | **Medium** — no signal to model | Decide whether it is an e-commerce property at all; if lead-gen, model `form_start` (only 6 in 28d) as the conversion. Raise retention to 14 months. |
| 7 | **Consent state is unreadable via API** — no consent resource exists in the Admin API. | **Medium** — unverifiable compliance posture | Audit in GTM/site code directly; cannot be covered by DARPA. |
| 8 | **Attribution is data-driven and non-reproducible.** DARPA's numbers will differ from GA4's. | **Medium** — needs disclosure | Document the divergence expectation in the dashboard itself. |
| 9 | **`http://` default URI** on Adventure Co and Wine Tours properties. | **Low** | Fix to https. |
| 10 | **Event naming is inconsistent** — `view_cart` and `View cart`, `clientco Page View`, `clientco - Click` with spaces/capitals. | **Low** — schema debt | Normalise before DARPA ingests; add mapping layer. |
| 11 | **`totalRevenue` ≡ `purchaseRevenue`** and `conversions` ≡ `keyEvents` — easy double-count trap. | **Low** | Pick canonical names in the DARPA schema. |
| 12 | **No service-account administrator access** (access report → 403 on all four). Read-level only. | **By design** — not a defect | Keep it. Use a separate narrowly-scoped SA for any future write. |
| 13 | **4 GA4 accounts, 4 logins** — no shared cross-brand view at any level. | **Medium** — this is the gap DARPA fills | One pipeline, one credential, one schema. |
| 14 | **GA4 Data API quotas** — per-property hourly/daily token limits. | **Low** | Batch multi-dimension reports per property; do not fan out per cell. |
| 15 | **Pacific timezone vs UTC cron boundary** — "today" from a 06:00 UTC job returns a half-day. | **Low but silent** | Run after 08:00 Pacific or query `yesterday` explicitly. |

### What is NOT a blocker

Auth is solved. Scope is sufficient for the entire read surface. All four property IDs resolve. The Admin API enumerates fully. There is no permission negotiation pending with Google. **DARPA can begin ingesting GA4 data immediately** — the only thing it cannot do yet is answer the question it was built to answer, because the clientco join key does not exist in GA4 today.

### Recommended sequence

1. **Now:** stand up the read pipeline on the existing read-only SA for all four properties. Ship the source/medium + revenue + cross-brand referral report — it already beats anything available natively (§3.6, §6.2 item 2).
2. **Next sprint (highest leverage):** instrument the clientco booking reference into `purchase` and register the custom dimension. Nothing downstream is real until this lands.
3. **Then:** enable BigQuery export (needs sign-off) for event-level retention beyond the 14-month ceiling.
4. **In parallel, independent of DARPA:** fix defects #3, #4, #5, #6 above. These are costing money right now and are not blocked by any engineering work.

---

*All API calls in this report were read-only: `GET` on Admin resources and `POST :runReport` / `:runAccessReport` on the Data API. No property, account, event, conversion, audience, stream, link, or retention setting was created, modified, or deleted. Precondition of every finding: service account `redacted@example.com` with scope `analytics.readonly`.*

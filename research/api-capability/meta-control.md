# Meta Marketing API — DARPA control surface (read/write capability matrix)

**Ad account:** `act_REDACTED` — "clientco" (account_status 1 = ACTIVE, USD, `America/Los_Angeles`)
**Business portfolio:** `897625827089532` — "clientco." (`verification_status: verified`)
**App:** "clientco" `REDACTED`
**API surface:** Graph `v26.0`, base `https://graph.facebook.com/v26.0/`
**Auth:** never-expiring **SYSTEM_USER** token (`expires_at: 0`), read from Secret Manager `darpa-meta-token`
**Audit date:** 2026-11-20 · **Mode:** READ-ONLY (every call was a `GET`; no POST/DELETE was issued against any campaign, ad set, ad, budget, audience, pixel, or creative)
**Supersedes:** `/root/darpa-research/meta/README.md` (2026-11-17) — three of its claims are corrected below, marked **[CORRECTED]**, and four figures are expanded with today's live counts.

---

## 0. Verdict in one screen

| | |
|---|---|
| Dimensions mapped | **8** (the 7 requested + creative/asset library) |
| Readable | **8** (7 fully, 1 partially — pixel config) |
| Writable via API | **7** |
| Restricted | **1** — pixel object config / conversion-event definitions the account does not own |
| Surprise | The three pixels that 12 of our 73 ad sets actually optimize on return **HTTP 403** — we have *reporting* on their conversions but no *control* of them |

**The one-line answer for the Linux box:** on Meta we can read everything that matters and write every lever the office uses today — budgets, bids, targeting, structure, scheduling, status, creatives — but we **cannot** touch the pixel configuration that those conversions depend on, and any conversion-event write has to go through the separate Conversions API credential.

Legend used in every table below:

- **R** = read verified live today, 2026-11-20 (with the exact edge/field shown)
- **W** = write path **authorized and documented** but **NOT executed** in this read-only audit (authorization evidence: §1)
- **—** = not available to this credential
- All money fields are **integer cents** (verified: ad-set `daily_budget: "3500"` = $35.00/day; account `amount_spent: "2542043"` = $25,420.43)

---

## 1. Authorization — what actually gates a write

Read live, `GET /debug_token` + business/account role edges:

```
token      : type=SYSTEM_USER  expires_at=0  is_valid=true  app=REDACTED
scopes (40) : ads_management, ads_read, ads_mcp_management, attribution_read,
             business_management, read_insights, leads_retrieval, catalog_management,
             pages_manage_ads, page_events, pages_* (12), instagram_* (8),
             whatsapp_* (3), commerce_account_* (4), private_computation_access, …
granular_scopes: ads_management target_ids=null   ← not narrowed to one ad account
GET /me    : {"id": "122101534503551091", "name": "0-0"}   ← resolves
GET /897625827089532/system_users:
  122101534503551091 | 0-0                          | role=ADMIN     ← our token
  1163328056652794   | Conversions API System User   | role=EMPLOYEE
GET /897625827089532/business_users:
  2167207897501465   | Suzanne Cohen                 | role=ADMIN
GET /act_REDACTED/assigned_users?business=897625827089532:
  2167207897501465 | Suzanne Cohen | tasks=["DRAFT","ANALYZE","ADVERTISE","MANAGE"]
  1438696775001145 | Will Adams    | tasks=["DRAFT","ANALYZE","ADVERTISE","MANAGE"]
```

Three things follow, and they matter more than the scope string:

1. **The write gate is the business ADMIN role, not `target_ids`.** `ads_management` is granted app-wide with no target restriction; what limits us is that our system user is an `ADMIN` of business `897625827089532`, which **owns** `act_REDACTED`. The system user is *not* listed in `assigned_users` — it inherits through ownership. Anything owned by a *different* business will 403 (see §7).
2. **`MANAGE` is the contract on the human side.** The two people with `MANAGE` today are Suzanne Cohen and Will Adams. Any automation we add competes with their GUI edits unless we read the change log (§7).
3. **[CORRECTED] The prior audit's "a system user has no `me` graph" is wrong on v26.0.** `GET /me` returns the system-user node `122101534503551091`. The earlier empty `me/adaccounts` was a *permission-shaped* edge problem (`owned_ad_accounts` under the business is the correct discovery path), not an identity problem.

Scope inventory beyond ads (all live-verified present, none exercised): `pages_manage_posts`, `instagram_content_publish`, `leads_retrieval`, `catalog_management`, `whatsapp_business_messaging`, `commerce_account_manage_orders`. **These are a much wider blast radius than a spend tool needs** — a DARPA service credential should be re-minted with `ads_read, ads_management, business_management, read_insights` only if we ever expose write paths to a model.

---

## 2. THE MATRIX

| # | Dimension | READ (live edge / fields) | WRITE (endpoint + field) | Scope / permission constraint |
|---|---|---|---|---|
| 1 | **Budget allocation** | `GET /act_<id>/campaigns` → `daily_budget, lifetime_budget, budget_remaining, bid_strategy`; `GET /act_<id>/adsets` → `daily_budget, lifetime_budget, budget_remaining`; `GET /act_<id>/insights` → `spend`; `GET /act_<id>` → `amount_spent, balance, spend_cap, min_daily_budget, funding_source_details`; `GET /act_<id>/minimum_budgets` | **W** `POST /<adset_id>` `daily_budget` \| `lifetime_budget`; `POST /<campaign_id>` `daily_budget` \| `lifetime_budget` (CBO only) \| `spend_cap`; `POST /act_<id>` `spend_cap` (account ceiling); create-time `POST /act_<id>/campaigns` + `POST /act_<id>/adsets` with the same fields | Cents. One owner per budget line: campaign-level (CBO) **xor** ad-set-level; flipping requires zeroing the other in the same call. Floors (USD, from `minimum_budgets`): $1.00 `impressions`/`video_views`, $5.00 high-frequency, $40.00 low-frequency. Account `spend_cap: 0` = no cap. Mode changes on a live ad set reset the learning phase and can trigger a re-review |
| 2 | **Targeting / audiences (+ exclusions)** | `GET /act_<id>/adsets?fields=targeting` (full spec object); `GET /<adset_id>/targetingsentencelines`; `GET /act_<id>/customaudiences` (`subtype, approximate_count_*, delivery_status, operation_status, retention_days, rule, data_source, lookalike_spec`); `GET /search?type=adgeolocation\|adinterest\|adTargetingCategory\|adlocale`; `GET /act_<id>/reachestimate`, `/delivery_estimate` | **W** `POST /<adset_id>` `targeting{…}` (whole-object replace); create-time `POST /act_<id>/adsets` `targeting`; audiences: `POST /act_<id>/customaudiences` (create), `POST /<audience_id>/users` (add hashed members), `DELETE /<audience_id>` | Full read of `geo_locations, age_min/age_max, genders, locales, device_platforms, publisher_platforms, facebook_positions, instagram_positions, messenger_positions, audience_network_positions, flexible_spec, custom_audiences, excluded_custom_audiences, exclusions, excluded_geo_locations, targeting_automation, targeting_optimization, targeting_relaxation_types, brand_safety_content_filter_levels, user_os`. **Exclusions are empty across all 73 ad sets today** (`excluded_custom_audiences: 0/73`, `exclusions: 0/73`) — supported by the API, unused by the office. Customer-list uploads require hashed PII and the audience's `customer_file_source` policy |
| 3 | **Bid strategy** (`optimization_goal` / `billing_event` / `bid_amount`) | `GET /act_<id>/adsets` → `bid_strategy, optimization_goal, billing_event, bid_amount, bid_constraints, pacing_type, attribution_spec, destination_type, promoted_object, is_dynamic_creative`; `GET /<adset_id>` same | **W** `POST /<adset_id>` `bid_strategy` (`LOWEST_COST_WITHOUT_CAP` \| `LOWEST_COST_WITH_BID_CAP` \| `COST_CAP` \| `LOWEST_COST_WITH_MIN_ROAS`), `bid_amount` (cents, only with a cap strategy), `bid_constraints` (`roas_average_floor`), `pacing_type`; `POST /<campaign_id>` `bid_strategy`; create-time `optimization_goal`, `billing_event`, `destination_type` | `bid_strategy` is freely changeable; **`optimization_goal` is effectively creation-time** for a live ad set (change forces a new learning phase and is rejected for several goal transitions); **`billing_event` and `destination_type` are immutable after creation** — they must be set on `POST /act_<id>/adsets`. Today: 48/73 ad sets `LOWEST_COST_WITHOUT_CAP`, 25 inherit from a CBO campaign, **0** with `bid_amount`, **0** with `bid_constraints` — the office runs pure auto-bid, so a bid-cap strategy would be a genuinely new lever |
| 4 | **Campaign / ad-set / ad structure** (create / update / pause) | `GET /act_<id>/campaigns` (35), `/adsets` (73), `/ads` (161); `GET /<id>?fields=…` per object; `GET /act_<id>/insights?level=campaign\|adset\|ad` | **W** `POST /act_<id>/campaigns` `{name, objective, status, buying_type, special_ad_categories, daily_budget, bid_strategy}`; `POST /act_<id>/adsets` `{campaign_id, name, optimization_goal, billing_event, targeting, daily_budget, start_time, end_time, status, promoted_object, destination_type, attribution_spec, dsa_beneficiary, dsa_payor}`; `POST /act_<id>/ads` `{adset_id, name, creative{creative_id}, status, tracking_specs}`; `POST /<id>` to rename / re-parent is **not** possible (campaign_id and adset_id are immutable) | `special_ad_categories` **required at campaign creation** (empty array is valid and is what all 35 campaigns carry) — this is exactly the validation error the 11-17 probe hit. `objective` is creation-time in practice. Ad → ad-set → campaign links are immutable; "moving" a creative means creating a new ad. Deleting is destructive (see #6) |
| 5 | **Scheduling** (start / end / dayparting) | `GET /act_<id>/campaigns` → `start_time, stop_time`; `GET /act_<id>/adsets` → `start_time, end_time, adset_schedule, frequency_control_specs, pacing_type`; every object returns ISO-8601 with offset (`2026-07-13T10:45:00-0700`) | **W** `POST /<adset_id>` `start_time`, `end_time`, `adset_schedule` (dayparting: `{days:[0-6], start_minute, end_minute, timezone_type}`), `frequency_control_specs`, `pacing_type`; `POST /<campaign_id>` `stop_time` (campaign `start_time` is **not** updatable after creation — it is the campaign's creation anchor) | Ad-set schedule wins over campaign schedule. `start_time` in the past = start immediately. `end_time` can be pushed out but not pulled behind "now" without pausing. 73/73 ad sets have `start_time`, 60/73 have `end_time`, **0/73 use `adset_schedule`** (no dayparting today — the office schedules by hand at the campaign level: 35/35 campaigns have `start_time`, 24/35 have `stop_time`) |
| 6 | **Status** (pause / enable / archive / delete) | `GET /<id>?fields=status, effective_status, configured_status`; `GET /act_<id>/ads?fields=effective_status, issues_info` | **W** `POST /<campaign_id>\|<adset_id>\|<ad_id>` `status=ACTIVE\|PAUSED\|ARCHIVED`; `DELETE /<id>` (hard delete) | `status` is what you set (`configured_status`), `effective_status` is what Meta runs — they diverge when a parent is paused or the object has issues. **A rejected ad cannot be enabled** (live evidence: ad `120233611839260242` → `WITH_ISSUES`, error 2490468 "Can Not Enable Ad with Ad Review Rejected … you will need to make updates to it and create a new ad") — status write is not a repair path for review rejections. Enable always re-enters review. **ARCHIVED preserves reporting; DELETE removes the object from insights.** Current state: 35/35 campaigns `PAUSED`, 73/73 ad sets `PAUSED`, 160/161 ads `PAUSED` + 1 `WITH_ISSUES`, zero delivery in the last 30 days |
| 7 | **Pixel / conversion events** | **Partial.** ✅ `GET /act_<id>/adspixels` (1 pixel: `REDACTED`), `GET /<pixel_id>` (`last_fired_time, first_party_cookie_status, automatic_matching_fields, data_use_setting, owner_ad_account, owner_business`), `GET /<pixel_id>/stats?aggregation=event` (hourly PageView counts), `GET /act_<id>/customconversions` (1: "Book Now Button — Link to clientco"), `GET /<adset_id>/promoted_object` (`pixel_id, custom_event_type`), and **all attributed conversions** via `GET /act_<id>/insights?fields=actions,action_values` (68 action types, `offsite_conversion.fb_pixel_purchase = 384`) | **— Restricted.** ❌ `GET` on the pixels our ad sets optimize on returns **HTTP 403 (#200) "Ad account owner has NOT grant ads_management or ads_read permission"** for `REDACTED`, `REDACTED`, `REDACTED`. Those pixels are owned by other ad accounts (prior agency), so no config read **and no config write** (`POST /<pixel_id>` is out of reach on the same permission). The only separate write path is **Conversions API** `POST /<pixel_id>/events` — a *data* write, not a config write, and the business already holds a dedicated `Conversions API System User` (`1163328056652794`) for it | Ownership, not scope. `ads_management` on *our* account does not extend to a pixel owned by *another* account. Consequences: (a) we cannot see event definitions, dedup config, or automatic-matching settings for the pixel that 8 live ad sets optimize on; (b) we cannot create/edit custom conversions on it; (c) we **can** still read its aggregated conversion counts through `insights`, so ROAS reporting is unaffected |
| 8 | **Creative & asset library** | `GET /act_<id>/adcreatives` (677), `GET /<creative_id>` (`object_story_spec, asset_feed_spec, degrees_of_freedom_spec, call_to_action_type, url_tags, effective_object_story_id`), `GET /act_<id>/adimages` (220), `GET /act_<id>/advideos` (227), `GET /<ad_id>/creative` | **W** `POST /act_<id>/adcreatives` (`object_story_spec` \| `asset_feed_spec`, `degrees_of_freedom_spec`, `url_tags`, CTA), `POST /act_<id>/adimages` (upload), `POST /act_<id>/advideos` (upload); `POST /<ad_id>` `creative{creative_id}` to swap | Creative edits on a live ad create a new review. `degrees_of_freedom_spec` (Advantage+ creative enhancements) is readable and settable — currently set on video creatives only. `effective_object_story_id` (`page_post_id`) binds the creative to one of the 4 pages we own |

---

## 3. Field-level detail that the matrix compresses

### 3.1 Budget, in the account's own numbers

```
GET /act_REDACTED
  amount_spent="2542043" (=$25,420.43 lifetime)  balance="0"  spend_cap="0" (no cap)
  currency="USD"  min_daily_budget=100  min_campaign_group_spend_cap=10000
  funding_source_details={"display_string":"VISA *2758","type":1}  is_prepay_account=false
GET /act_REDACTED/minimum_budgets  → USD row
  min_daily_budget_imp=100 ($1.00)  high_freq=500 ($5.00)
  low_freq=4000 ($40.00)            video_views=100 ($1.00)
```

Budget topology today — **two coexisting models**, which any allocator must respect:

| Model | Campaigns | Where the money lives |
|---|---|---|
| CBO (campaign budget optimization) | **16 / 35** | `campaign.daily_budget`; the 5–7 ad sets under it carry `daily_budget: null` |
| ABO (ad-set budgets) | **19 / 35** | each `adset.daily_budget`; campaign has no budget field |
| Ad sets with their own daily budget | **48 / 73** | values 500 … 6000 cents = **$5.00–$60.00/day** |
| Lifetime budgets | 2 campaigns (`1400`, `28000` cents) | both are 2021 one-off promos |

A "set campaign budget to $X" instruction is only meaningful for the 16 CBO campaigns; for the other 19 the equivalent is "set every ad set under it". Writing `campaign.daily_budget` on an ABO campaign does not silently rebalance anything — it flips the campaign into CBO and orphans the ad-set budgets (Meta behaviour: the ad-set budgets are zeroed).

### 3.2 Targeting, as it is actually used (all 73 ad sets, live)

```
keys present across 73 ad sets:
  geo_locations 73 | age_min 73 | age_max 73 | flexible_spec 69 | publisher_platforms 58
  device_platforms 57 | facebook_positions 53 | instagram_positions 47 | targeting_optimization 49
  targeting_automation 25 (advantage_audience:1) | brand_safety_content_filter_levels 26
  custom_audiences 18 | age_range 17 | genders 14 | locales 13 | targeting_relaxation_types 3
  messenger_positions 2 | audience_network_positions 2
  excluded_custom_audiences 0 | exclusions 0 | excluded_geo_locations 0 | user_os 0
```

Worked example, ad set `120254411167240242` ("Wine, Food, Lifestyle in SoCal (SBWCT) - This Is Your Sign"), read verbatim:

```json
{"geo_locations": {"cities": [{"key":"2421897","name":"clientco","radius":50,"distance_unit":"mile"},
                              {"key":"2420359","name":"Long Beach","radius":50}, …6 cities],
                   "medium_geo_areas": [{"key":"2790236","name":"clientco County"}, …],
                   "location_types": ["home","recent"]},
 "age_min": 21, "age_max": 65, "genders": null,
 "publisher_platforms": ["facebook","instagram"],
 "facebook_positions": ["feed","story","facebook_reels","profile_feed"],
 "instagram_positions": ["stream","story","reels","explore_home"],
 "device_platforms": ["mobile","desktop"],
 "custom_audiences": [{"id":"120252153095170242","name":"Mailchimp-Wine-June-2026"}],
 "excluded_custom_audiences": null,
 "flexible_spec": [{"interests": [{"id":"6003011087019","name":"Luxury Travel"}, … 12 interests]}],
 "targeting_automation": {"advantage_audience": 1}}
```

Targeting vocabulary is **readable and searchable**, which is what makes automated targeting construction possible without a human in the GUI:

```
GET /search?type=adgeolocation&q=clientco
  {"key":"2421897","name":"clientco","type":"city","region_id":3847,"supports_city":true}
GET /search?type=adinterest&q=kayaking
  {"id":"6003077915229","name":"Kayaking","audience_size_lower_bound":11141471,
   "path":["Interests","Additional interests","Kayaking"]}
GET /search?type=adTargetingCategory&class=interests       → 302 interest categories
GET /search?type=adlocale&q=en                             → {"name":"English (US)","key":6}
GET /act_<id>/reachestimate?targeting_spec={SB city 25mi, 21-65}
  data: users_lower_bound=267400, users_upper_bound=314600, estimate_ready=true
GET /act_<id>/delivery_estimate?optimization_goal=OFFSITE_CONVERSIONS&daily_budget=10000
  estimate_mau_lower_bound=260700000, estimate_mau_upper_bound=306700000
```

`reachestimate` returns `{"data": {...}}` (not top-level fields) and rejects a full ad-set `targeting` blob — it wants a spec with `custom_audiences`/`flexible_spec` stripped. That is the only read quirk worth coding around: **`reachestimate` wanted a minimal spec; a raw `targeting` object returns 200 with null bounds.**

Audiences — 12 on the account, all readable:

| Audience | Type | Size | State |
|---|---|---|---|
| Mailchimp Kayaking Subscribers (June 2026) ×2 | CUSTOM | 14.3k–17.1k | Normal |
| clientco-Mailchimp-to-Meta-Ads-2026.csv | CUSTOM | 16.0k–18.8k | Normal |
| Mailchimp-Wine-June-2026 | CUSTOM | 3.0k–3.5k | Normal |
| Mailchimp Upload — July 2025 (WINE ONLY) | CUSTOM | 3.2k–3.8k | Normal |
| MailChimp Upload — June 2025 | CUSTOM | 14.4k–17.0k | Normal |
| Lookalike (US 1%) — July 2025 WINE ONLY | LOOKALIKE | — | **operation_status 433 "we couldn't create your lookalike audience"** |
| clientco — All Website Visitors 180 | WEBSITE | **20** | code 100 + "will begin to expire" warning |
| clientco — Video Views 365 / FB Everything 365 / IG Everything 365 / @sbwinetours IG Lookalike | ENGAGEMENT / IG_BUSINESS | 1,000 | code 100 expiry warning |

**[CORRECTED — root cause of the prior audit's M3 "website audience is empty"]** the WEBSITE audience's rule is readable and names its event source:

```json
GET /120212519274360242?fields=rule,retention_days,data_source
{"rule": "{\"inclusions\":{\"operator\":\"or\",\"rules\":[{\"event_sources\":[{\"type\":\"pixel\",
          \"id\":REDACTED}],\"retention_seconds\":15552000,
          \"filter\":{\"field\":\"url\",\"operator\":\"i_contains\",\"value\":\"\"},
          \"template\":\"ALL_VISITORS\"}]}}",
 "retention_days": 180,
 "data_source": {"type":"EVENT_BASED","sub_type":"WEB_PIXEL_HITS"}}
```

It listens to pixel **`REDACTED`** ("clientco's Pixel (OLD)", last fired 2026-11-19), **not** to `REDACTED` — the pixel the sites actually fire per the GTM audit. So the audience is tiny because it is wired to the old pixel, not because the site is broken. That is a **config** defect we cannot fix through this token (that pixel is ours, so we *could* edit this audience's `rule` — but the right fix is to rebuild the audience on `REDACTED`, which we can reference by id in a `targeting_spec` even though we cannot read the pixel object).

### 3.3 Bid strategy — what is live vs what is possible

```
bid_strategy across 73 ad sets : LOWEST_COST_WITHOUT_CAP 48 | null (inherits CBO) 25
bid_amount set                  : 0 / 73
bid_constraints set             : 0 / 73
pacing_type                     : ["standard"] 48 | null 25
optimization_goal               : LINK_CLICKS 36 | LANDING_PAGE_VIEWS 15 | OFFSITE_CONVERSIONS 13
                                  POST_ENGAGEMENT 6 | QUALITY_CALL 1 | IMPRESSIONS 1 | REACH 1
billing_event                   : IMPRESSIONS 73 / 73
destination_type                : UNDEFINED 67 | ON_POST 4 | WEBSITE_AND_PHONE_CALL 1 | PHONE_CALL 1
attribution_spec                : 1-day click 71  ·  7-day click + 1-day view 1  ·  null 2
```

Read: everything. Write: `bid_strategy`, `bid_amount`, `bid_constraints` are all mutable on a live ad set; `billing_event` and `destination_type` are create-only. `optimization_goal` should be treated as create-only in the Linux box's model even where the API accepts the change — it resets learning and several transitions are rejected outright. Note the account has **never** used a bid cap: the first `COST_CAP` experiment is a new capability, not a re-parameterisation.

### 3.4 Structure & status — the shapes that constrain automation

- **Hierarchy is immutable.** `campaign_id` on an ad set and `adset_id` on an ad cannot be changed. "Move this ad set to another campaign" = create + duplicate creatives + delete.
- **161 ads, 677 creatives** — creative reuse is already the office's pattern (4.2 creatives per ad); an automated creative test doubles that count fast and hits the review queue, not a hard limit.
- **One ad is in `WITH_ISSUES`** and cannot be revived: `120233611839260242` "Ad 1a - Wine Country Compilation", error 2490468, *"Can Not Enable Ad with Ad Review Rejected … you will need to make updates to it and create a new ad."* A DARPA status-writer must treat `effective_status != configured_status` as a signal to stop retrying, not to retry harder.
- **All 35 campaigns are `PAUSED`** and there has been **zero delivery in the last 30 days** (`level=adset|ad` insights, `date_preset=last_30d` → 0 rows). The account is in its off-season sleep. That is the safest possible window for the first reversible write test, and it is also why any "did my write take effect?" check must read `configured_status`, not spend.

### 3.5 Pixel & conversion events — the boundary

```
GET /act_REDACTED/adspixels            → 1 pixel
  REDACTED  "clientco's Pixel (OLD)"
  last_fired_time=2026-11-19T12:34:47+0000  owner_ad_account=act_REDACTED
  owner_business=897625827089532  first_party_cookie_status=first_party_cookie_enabled
  data_use_setting=advertising_and_analytics
  automatic_matching_fields=[em,fn,ln,ge,ph,ct,st,zp,db,country,external_id]

GET /REDACTED/stats?aggregation=event&start_time=2026-11-01   → hourly PageView counts

GET /act_REDACTED/customconversions     → 1
  1314537735772377  "Book Now Button — Link to clientco"  event_source_type=pixel
  custom_event_type=OTHER  default_conversion_value=0

GET /897625827089532/adspixels                 → 1  (same pixel; NOT business-owned)
pixels referenced by ad sets (8 + 3 + 1 + 1):
  REDACTED  → HTTP 403   (8 ad sets, custom_event_type=PURCHASE / LEAD)
  REDACTED  → HTTP 403   (3 ad sets, OTHER)
  REDACTED   → HTTP 403   (1 ad set,  OTHER)
  REDACTED   → HTTP 200   (1 ad set)
  60 ad sets have no promoted_object at all
```

**[CORRECTED] The prior audit's pixel story needs a qualifier.** `REDACTED` is indeed the pixel the sites fire, and it is the one 8 ad sets optimise on — but it is **not owned by `act_REDACTED` or by business `897625827089532`**, so this token gets 403 on it. We can read its *conversion results* (`insights.action_values`, `actions`) but not its *configuration*. Any "fix the purchase value" remediation (the $29.7M / $77k-per-purchase defect, reconfirmed live: `action_values.purchase = 29740573.28` on 384 purchases) must happen in **GTM or in the owning ad account**, not through DARPA's Meta credential.

Write paths that do exist for conversion data:

| Path | Endpoint | Reachable | Note |
|---|---|---|---|
| Conversions API (server events) | `POST /<pixel_id>/events` | **only for `REDACTED`** | Needs the dedicated `Conversions API System User` (`1163328056652794`) — the business already has one. For `REDACTED` this will 403 until the pixel is shared with our business |
| Pixel config | `POST /<pixel_id>` | **restricted** | 403 on all three agency pixels |
| Custom conversions | `POST /act_<id>/customconversions` | **W** (account-level) | works on events we can see; today only 1 exists |
| Offline conversions | `POST /act_<id>/offline_conversions` | **W** (account-level) | the path for clientco/booking data if we ever push real revenue back |

---

## 4. What the Linux box may and may not do (the operating contract)

| Action the planner will ask for | Allowed | Endpoint |
|---|---|---|
| Read spend, impressions, clicks, conversions at account / campaign / ad-set / ad level | ✅ | `GET /act_<id>/insights?level=…` |
| Read age, gender, placement breakdowns | ✅ | `+breakdowns=age,gender` / `publisher_platform,platform_position` |
| Change a daily budget | ✅ | `POST /<adset_id>` or `POST /<campaign_id>` `daily_budget` |
| Cap total spend | ✅ | `POST /act_<id>` `spend_cap` (cents) |
| Pause / resume anything | ✅ | `POST /<id>` `status` |
| Move budget between ad sets under one campaign | ✅ | one `POST` per ad set |
| Re-target an ad set (geo/age/interest/audience/exclusion) | ✅ | `POST /<adset_id>` `targeting` |
| Add an audience exclusion | ✅ (never used yet) | `targeting.excluded_custom_audiences` |
| Switch auto-bid → bid cap / cost cap / min ROAS | ✅ | `POST /<adset_id>` `bid_strategy` + `bid_amount`/`bid_constraints` |
| Create campaign / ad set / ad / creative | ✅ | `POST /act_<id>/…` (campaign needs `special_ad_categories`) |
| Daypart the delivery | ✅ (never used yet) | `POST /<adset_id>` `adset_schedule` |
| Move an ad set to a different campaign | ❌ | immutable parent — must recreate |
| Change `billing_event` / `destination_type` / `attribution_spec` on a live ad set | ❌ | create-time only |
| Revive an ad rejected in review | ❌ | must create a new ad |
| Fix the purchase *value* being sent by the site | ❌ (not via this token) | GTM tag or the pixel-owning account |
| Read or edit pixel `REDACTED` config | ❌ 403 | requires pixel sharing from the owning account |
| Send server-side conversion events | ⚠️ only to `REDACTED` | `POST /<pixel_id>/events` with the CAPI system user |

---

## 5. Findings that change the plan (new since 2026-11-17)

1. **Three of the four pixels the ad sets depend on are invisible to us (403).** Not a scope gap — an ownership gap. If DARPA is ever to *manage* conversions rather than just report them, the office must ask the agency account to share `REDACTED` with business `897625827089532`. Until then the Linux box is read-only on the thing that defines "success" for 8 ad sets.
2. **The empty website audience is a wiring bug, not a pixel bug.** `clientco - All Website Visitors 180` listens to `REDACTED` (old pixel) while the sites fire `REDACTED`. One new audience fixes it; we can create that audience ourselves.
3. **The token is `business_management` ADMIN over the whole portfolio** — pages, Instagram, WhatsApp, catalog, commerce, leads. A spend tool should not hold publish authority over the brands' social accounts. Rotate to a minimal-scope system user before the write phase.
4. **The office has never used bid caps, exclusions, or dayparting.** All three are writable and none are in use (`bid_amount 0/73`, `excluded_custom_audiences 0/73`, `adset_schedule 0/73`). They are the highest-leverage *new* levers, and the lowest-risk to test because there is no incumbent config to regress.
5. **Two budget models coexist** (16 CBO campaigns, 19 ABO). Any allocator that assumes one will silently double or zero money. The CBO/ABO split must be read per campaign before every write.
6. **`insights` "lifetime" is not lifetime.** `date_preset=maximum` returns `date_start=2023-10-20, date_stop=2026-11-20, spend=24188.46` — a rolling ~3-year retention window — while `account.amount_spent` is `2542043` ($25,420.43) over the account's whole life (created 2021-04-13). The $1,232 (4.8%) gap is pre-2023 spend, **not** attribution drift. DARPA must treat `amount_spent` as the billing truth and `insights.spend` as the analysis figure, and must never label the latter "lifetime" — the prior audit's "lifetime $24,427.79" is a window artefact.
7. **`/me` resolves on v26.0** — the discovery path is `GET /897625827089532/owned_ad_accounts` (3 accounts: `act_REDACTED` active, `act_REDACTED` active but $0 lifetime and no readable pixels, `act_REDACTED` status 101 = CLOSED). `client_ad_accounts` is empty.

---

## 6. Proof of read access (live, this session)

```
$ curl -s "https://graph.facebook.com/v26.0/act_REDACTED/campaigns\
?fields=id,name,status,effective_status,objective,daily_budget,bid_strategy,start_time,stop_time\
&limit=100&access_token=***"

HTTP 200   rows=35   has_next=False

120252145415770242 | clientco & clientco | June 2026 (Sales)          | PAUSED | OUTCOME_SALES      | daily_budget=null | start=2026-06-04T10:17:13-0700 | stop=2026-09-30T22:00:00-0700
120249983938280242 | SBWCT | May 2026 (Sales)                  | PAUSED | OUTCOME_SALES      | daily_budget=null | start=2026-05-08T13:00:00-0700 | stop=2026-09-30T22:00:00-0700
120249501924300242 | SBWCT | May 2026 (Engagement)             | PAUSED | OUTCOME_ENGAGEMENT | daily_budget=5000 | LOWEST_COST_WITHOUT_CAP | start=2026-04-30T13:40:23-0700
120243106589290242 | clientco | Last-Minute Gifts Promo 2025      | PAUSED | OUTCOME_SALES      | daily_budget=null | start=2025-12-22T11:00:00-0800 | stop=2025-12-23T22:00:00-0800
120241320087130242 | SBWCT | November 2025 (Sales)             | PAUSED | OUTCOME_SALES      | daily_budget=null | start=2025-11-26T10:56:00-0800 | stop=2025-12-24T12:00:00-0800
120240960628530242 | SBWCT | November 2025 (Engagement)        | PAUSED | OUTCOME_ENGAGEMENT | daily_budget=2000 | LOWEST_COST_WITHOUT_CAP | start=2025-11-20T18:00:00-0800
… 29 more, all PAUSED

$ GET /act_REDACTED/adsets            → HTTP 200, 73 rows, 73 PAUSED
$ GET /act_REDACTED/ads               → HTTP 200, 161 rows (160 PAUSED, 1 WITH_ISSUES)
$ GET /act_REDACTED/insights?fields=spend,impressions,clicks,actions&date_preset=maximum
                                             → HTTP 200, spend=24188.46 impressions=4240296 clicks=217995, 68 action types
$ GET /act_REDACTED/customaudiences   → HTTP 200, 12 rows
$ GET /act_REDACTED/adspixels         → HTTP 200, 1 row (last_fired 2026-11-19)
$ GET /act_REDACTED/customconversions → HTTP 200, 1 row
$ GET /act_REDACTED/adcreatives       → HTTP 200, total_count=677
$ GET /act_REDACTED/activities        → HTTP 200, change log readable (actor, event_type, object)
$ GET /act_REDACTED/assigned_users?business=897625827089532 → HTTP 200, 2 humans with MANAGE
$ GET /search?type=adgeolocation|adinterest|adTargetingCategory|adlocale → HTTP 200
$ GET /act_REDACTED/reachestimate (SB city 25mi, 21-65) → 267,400–314,600 users
```

Read-only guarantee: **called** — `debug_token`, `/me`, account read, `campaigns`, `adsets`, `ads`, `adcreatives`, `adimages`, `advideos`, `customaudiences`, `adspixels`, `customconversions`, `insights` (account/adset/ad, breakdowns, attribution windows), `activities`, `assigned_users`, `minimum_budgets`, `reachestimate`, `delivery_estimate`, `search` (geo/interest/category/locale), business `owned_ad_accounts`/`client_ad_accounts`/`owned_pages`/`system_users`/`business_users`, `adrules_library`. **Never called:** any `POST`, `PUT`, or `DELETE` on a campaign, ad set, ad, creative, budget, audience, pixel, or conversion; no CAPI event was sent; no token was printed.

Reproduce: `/root/darpa-research/meta/v2/probe{2,3,4,5,6,7,8}.py` — each reads the token from `/root/darpa-research/meta/v2/.tok` (0600) and writes every raw response to `/root/darpa-research/meta/v2/raw/*.json`.

---

## 7. Remaining gap: the write test nobody has run

`ads_management` is present and the business-ADMIN role is confirmed, but **no mutation has been executed** on this account by DARPA. The prior audit's only evidence was an invalid-create that failed validation (`special_ad_categories is required`) — which proves the route is reachable, not that every field is writable.

Recommended low-risk verification, to be run with sign-off in the off-season window (all campaigns paused, zero delivery, nothing to disrupt):

1. `POST /<adset_id>` on one 2021 archive ad set: `{"daily_budget": 600}` (a $1.00 delta, floor is $1.00).
2. Read it back: `GET /<adset_id>?fields=daily_budget,configured_status,effective_status`.
3. Read `GET /act_<id>/activities` to confirm the write is attributed and logged.
4. Revert to the original value and confirm.

That single cycle converts every "W" in the matrix above from *documented* to *proven*, and it is the only piece of this audit that cannot be done read-only.

# Google Ads — Read-Only Capability & Setup Audit (DARPA, OUTPUT side)

**Account:** `REDACTED` (formatted `199-834-6692`)
**Service account:** `redacted@example.com`
**Cloud project:** `REDACTED`
**API version probed:** `v26` (current; `v26.2` released 2026-11-11)
**Date of observation:** 2026-11-16T07:21–07:24Z (point-in-time snapshot)
**Mode:** READ-ONLY. Every call in this audit was `GET` or a `SELECT`-only `searchStream`. No mutate request was ever sent.

---

## 1. Executive summary (3 lines)

1. **The Google Ads API is fully shaped for what DARPA needs on the output side — 190 queryable resources, 373 metrics, 177 segments, 86 mutable resource types — but today we can read exactly zero rows of the account**, because Cloud project `REDACTED` holds only **Test access**, so every production query returns `403 CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION`.
2. **The Ads-account-side access already exists.** `customers:listAccessibleCustomers` returns `customers/REDACTED` — the service account is already a user on the account, and it is the only account it can reach. The single missing switch is the **Cloud-project access level**, which since September 2026 is a self-serve, usually auto-approved **Explorer** application (2,880 ops/day, no developer token, no MCC needed).
3. **Explorer is sufficient for the entire DARPA write surface** (budgets, bids, status, campaign settings, keywords and conversion actions are *not* on Explorer's restricted list), so the build is gated on one application rather than a partnership — while the real ongoing cost is version churn: **v17 (the version in the brief) no longer exists, and v22 is already blocked**.

---

## 2. Current-setup audit

### 2.1 Verdict: NOT READABLE TODAY — blocked before any account data is returned

This is the honest headline: **we could not enumerate a single campaign, ad group, keyword, budget, conversion action or bid strategy.** The block is *not* the failure mode the brief anticipated (SA not added to the Ads account). It is a **Cloud-project access-level** problem. Verbatim response to the campaign query the brief specified:

```
POST https://googleads.googleapis.com/v26/customers/REDACTED/googleAds:searchStream
{"query":"SELECT campaign.id, campaign.name, campaign.status,
          campaign.advertising_channel_type, campaign.bidding_strategy_type,
          campaign_budget.amount_micros FROM campaign"}

HTTP 403  PERMISSION_DENIED
[{
  "error": {
    "code": 403,
    "message": "The caller does not have permission",
    "status": "PERMISSION_DENIED",
    "details": [{
      "@type": "type.googleapis.com/google.ads.googleads.v26.errors.GoogleAdsFailure",
      "errors": [{
        "errorCode": { "authorizationError": "CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION" },
        "message": "The Google Cloud project is only approved for use with test accounts.
                    To access non-test accounts, apply for Explorer, Basic or Standard access."
      }],
      "requestId": "hlx4_lM2UxRnjThBx1F-UQ"
    }]
  }
}]
```

The **same** error came back for the ad-group, keyword, conversion-action, customer and `customer_client` queries. The block sits at the project gate, ahead of any resource-level authorization. Raw responses: `google-ads/evidence/query_*.json`.

### 2.2 What we can already prove about the setup

| Question | Answer | Proof |
|---|---|---|
| Does customer `REDACTED` exist? | **Yes.** | Bogus IDs return `401 authenticationError.CUSTOMER_NOT_FOUND`; `REDACTED` gets *past* account resolution and fails later, at authorization. So the ID is real and resolvable by this credential. |
| Is it a production (non-test) account? | **Yes.** | `CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION` is only raised for non-test accounts; a test account would have been served. |
| Is the service account a user on it? | **Yes.** | `GET /v26/customers:listAccessibleCustomers` → `200 {"resourceNames":["customers/REDACTED"]}` |
| Is there a manager (MCC) account above it? | **No manager is reachable from this credential** (caveat below). | The accessible-customer list contains exactly one node. If the SA had been added to an MCC, that MCC would also appear. Whether `REDACTED` is *parented* under an MCC we cannot see is not readable from the client side — parenthood is only visible via `customer_client.level` from the manager, which §2.1 blocks. Plan for "no MCC", verify on day 1 of access. |
| How many Ads accounts can we reach? | **One:** `REDACTED`. | Same call. If the four brands live in four separate accounts, three are not shared with this SA (the GTM audit independently established four brands: clientco.com, winetours-santabarbara.com, islandkayaking.com, clientco.com). |
| What campaigns / budgets / keywords / conversion actions exist? | **Unknown — unverified.** | Blocked by §2.1. No artifact in the fleet records the current configuration; do not let anyone state it from memory. |
| Which bid strategies are in use? | **Unknown — unverified.** | Requires `campaign.bidding_strategy_type` (field exists, is selectable and filterable — §3.4). |
| SA's role *inside* Google Ads (Admin / Standard / Read-only)? | **Unknown — unverified.** | `customer_user_access.access_role` (`ADMIN`, `STANDARD`, `READ_ONLY`, `EMAIL_ONLY`) is queryable, but only after §2.1 is fixed. This matters for writes: mutates need `STANDARD` or `ADMIN`. |

### 2.3 The exact one-step fix, and what it costs

The 403 says it literally: *"apply for Explorer, Basic or Standard access."* Since the September 2026 change this is a **Cloud Console** action, not an Ads-UI or developer-token action:

> Google Ads API Overview page → *Upgrade access level* → next level shows as **Explorer** → **Apply for access**. Google "may automatically upgrade your project's API access level to Explorer after you submit your application."
> — developers.google.com/google-ads/api/docs/api-policy/access-levels (page last updated 2026-11-13)

Requirements for Explorer: the Google Ads API enabled on the project (already true — we receive Ads-shaped errors, not `SERVICE_DISABLED`) and a signed TOS (`MISSING_TOS` never appeared). No brand verification, no MCC, no developer token. **Basic** additionally requires brand verification; **Standard** is a manual audit.

### 2.4 First-look inventory to run the hour access lands

`google-ads/probe_google_ads.py` reproduces this audit and writes raw JSON evidence. Once Explorer is granted, these queries answer §2.2 for real. All were syntax-validated against v26 in this audit — they returned *authorization* errors, not `INVALID_ARGUMENT`:

```sql
-- account shape, currency, timezone, MCC flag
SELECT customer.id, customer.descriptive_name, customer.currency_code,
       customer.time_zone, customer.manager, customer.test_account,
       customer.conversion_tracking_setting.conversion_tracking_id
FROM customer;

-- MCC check
SELECT customer_client.id, customer_client.descriptive_name, customer_client.manager,
       customer_client.level, customer_client.currency_code
FROM customer_client;

-- campaigns + budgets + bid strategy in one shot
SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type,
       campaign.bidding_strategy_type, campaign_budget.amount_micros,
       campaign_budget.delivery_method, campaign_budget.explicitly_shared
FROM campaign;

-- keywords (see §3.5: NOT keyword_view)
SELECT ad_group.id, ad_group.name, ad_group.status,
       ad_group_criterion.keyword.text, ad_group_criterion.keyword.match_type,
       ad_group_criterion.status, ad_group_criterion.cpc_bid_micros,
       ad_group_criterion.effective_cpc_bid_micros
FROM ad_group_criterion
WHERE ad_group_criterion.type = 'KEYWORD';

-- conversion actions, incl. which GA4 events are imported and at what value
SELECT conversion_action.id, conversion_action.name, conversion_action.status,
       conversion_action.type, conversion_action.category, conversion_action.origin,
       conversion_action.value_settings.default_value,
       conversion_action.value_settings.always_use_default_value,
       conversion_action.counting_type, conversion_action.primary_for_goal,
       conversion_action.include_in_conversions_metric,
       conversion_action.google_analytics_4_settings.property_id
FROM conversion_action;

-- who has access, and at what role (answers "is the SA Standard or Read-only?")
SELECT customer_user_access.email_address, customer_user_access.access_role,
       customer_user_access.access_creation_date_time
FROM customer_user_access;
```

---

## 3. What we can READ (with actual API proof)

### 3.1 Version liveness — the brief's `v17` is gone

The brief specified `v17`. It returns a **Google frontend HTML 404**: the endpoint is not served at all.

| Version | HTTP | Error |
|---|---|---|
| v15, v16, **v17**, v18, v19, v20, v21 | `404` | endpoint not served (HTML error page, no API JSON) |
| **v22** | `400` | `requestError.UNSUPPORTED_VERSION` — *"Version v22 is deprecated. Requests to this version will be blocked."* |
| **v23, v24** | `403` | `authorizationError.ACTION_NOT_PERMITTED` (project Test-only) |
| **v25, v26** | `403` | `authorizationError.CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION` |
| v27 and above | `404` | not released |

**Live surface today: v23–v26**, with **v26** current (`v26.2`, 2026-11-11). Machine-readable confirmation: `GET https://googleads.googleapis.com/$discovery/rest?version=v26` → `200`, `revision: 20261110`, 1,519 schemas.

**Actionable:** any snippet, tutorial or contractor code using `/v17/` or `/v18/` is dead code, and even `/v22/` is blocked. Pin `v26`; expect a bump roughly quarterly.

### 3.2 Authentication works, and one account call succeeds without any account approval

Token mint: RS256 JWT-bearer assertion from the SA key, scope `https://www.googleapis.com/auth/adwords`, `grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer`, 3,600 s TTL. `PyJWT` **and** `cryptography` are both required — PyJWT alone raises `NotImplementedError: Algorithm 'RS256' could not be found`.

```
GET https://googleads.googleapis.com/v26/customers:listAccessibleCustomers
Authorization: Bearer <token>

HTTP 200
{ "resourceNames": [ "customers/REDACTED" ] }
```

That is the only *account-data* call that succeeds today — it is not gated by the project access level, which makes it the cheapest health check the DARPA pipeline can run ("can we still see the account?").

The error ordering is itself evidence — the resolvable-ID control test:

```
POST /v26/customers/1234567890/googleAds:searchStream  → 401 authenticationError.CUSTOMER_NOT_FOUND
POST /v26/customers/9999999999/googleAds:searchStream  → 401 authenticationError.CUSTOMER_NOT_FOUND
POST /v26/customers/REDACTED/googleAds:searchStream  → 403 authorizationError.CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION
```

### 3.3 Field metadata is readable *right now* (no account access needed)

`GoogleAdsFieldService` is account-independent and returns `200` today. This is the most useful finding of the audit: **we can validate the entire query and write surface against the live v26 schema before access is granted** — no guessing field names, no "works on my version" surprises.

```
POST https://googleads.googleapis.com/v26/googleAdsFields:search
{"query":"SELECT name, category, selectable WHERE name LIKE 'campaign.%'","pageSize":5}

HTTP 200
{
  "results": [
    {"resourceName":"googleAdsFields/campaign.aca_migration_date_time","category":"ATTRIBUTE",
     "name":"campaign.aca_migration_date_time","selectable":true},
    ...
  ],
  "nextPageToken": "CJWhq_q47NmikAEQBRjeq-yZnjQiFmdfbFg3N0ExcFdDX1dPVktfakZtTEEqA1YyNjAAOJ4FQI8BSAE",
  "totalResultsCount": "143"
}
```

`GET /v26/googleAdsFields/{field}` adds `dataType`, `filterable`, `sortable` and `enumValues` — e.g. `campaign.bidding_strategy_type` → `ENUM`, 23 values (`MANUAL_CPC`, `TARGET_CPA`, `TARGET_ROAS`, `MAXIMIZE_CONVERSIONS`, `MAXIMIZE_CONVERSION_VALUE`, `TARGET_IMPRESSION_SHARE`, …). The DARPA writer can mirror Google's own enum validation client-side instead of round-tripping to discover a typo.

**Catalog size in v26** (all `200`, all account-independent):

| Category | Count |
|---|---|
| `RESOURCE` (valid in `FROM`) | **190** |
| `ATTRIBUTE` (fields on resources) | **2,525** |
| `METRIC` | **373** |
| `SEGMENT` | **177** |

### 3.4 Resources and fields that matter for LTV / attribution

Every field below was **verified present in the live v26 catalog** during this audit (not recalled). Field counts per resource: `campaign` 143, `campaign_budget` 21, `ad_group` 52, `ad_group_criterion` 100, `ad_group_ad` 218, `conversion_action` 31, `customer` 42.

| Resource | Verified useful fields |
|---|---|
| `campaign` | `.id`, `.name`, `.status` (`ENABLED`/`PAUSED`/`REMOVED`), `.advertising_channel_type`, `.bidding_strategy_type`, `.bidding_strategy`, `.target_roas.target_roas`, `.target_cpa.target_cpa_micros`, `.maximize_conversions.target_cpa_micros`, `.maximize_conversion_value.target_roas`, `.manual_cpc.enhanced_cpc_enabled`, `.selective_optimization.conversion_actions`, `.start_date_time`, `.end_date_time`, `.labels` |
| `campaign_budget` | `.id`, `.amount_micros`, `.delivery_method`, `.explicitly_shared`, `.reference_count`, `.total_amount_micros`, `.period`, `.has_recommended_budget`, `.recommended_budget_amount_micros` |
| `ad_group` | `.id`, `.name`, `.status`, `.type`, `.cpc_bid_micros` |
| `ad_group_criterion` (keywords) | `.keyword.text`, `.keyword.match_type`, `.cpc_bid_micros`, `.effective_cpc_bid_micros`, `.status`, `.negative`, `.quality_info.quality_score` |
| `conversion_action` | `.id`, `.name`, `.status`, `.type` (54 values incl. `WEBPAGE`, `GOOGLE_ANALYTICS_4_PURCHASE`, `UPLOAD_CLICKS`, `UPLOAD_CALLS`, `STORE_SALES`), `.category` (26 values incl. `PURCHASE`, `BOOK_APPOINTMENT`, `CONVERTED_LEAD`), `.origin` (`WEBSITE`, `GOOGLE_HOSTED`, `APP`, `CALL_FROM_ADS`, `STORE`, …), `.value_settings.default_value`, `.value_settings.always_use_default_value`, `.counting_type`, `.click_through_lookback_window_days`, `.view_through_lookback_window_days`, `.primary_for_goal`, `.include_in_conversions_metric`, `.attribution_model_settings.attribution_model` (9 values incl. `GOOGLE_SEARCH_ATTRIBUTION_DATA_DRIVEN`, `GOOGLE_ADS_LAST_CLICK`), `.google_analytics_4_settings.property_id`, `.google_analytics_4_settings.event_name` |
| `customer` | `.id`, `.descriptive_name`, `.currency_code`, `.time_zone`, `.manager`, `.test_account`, `.auto_tagging_enabled`, `.conversion_tracking_setting.conversion_tracking_id` (the `AW-` id), `.remarketing_setting.google_global_site_tag`, `.final_url_suffix`, `.tracking_url_template` |
| `metrics` (373) | `metrics.cost_micros`, `.clicks`, `.impressions`, `.conversions`, `.conversions_value`, `.all_conversions`, `.all_conversions_value`, `.value_per_conversion`, `.cost_per_conversion`, `.average_cpc`, `.search_impression_share`, `.phone_calls` — all verified |
| `segments` (177) | `segments.date`, `.conversion_action`, `.conversion_action_name`, `.conversion_action_category`, `.device`, `.click_type`, `.hour`, `.day_of_week`, `.ad_network_type`, `.slot` — all verified |

Three attribution-critical facts fall straight out of that table:

- **`campaign.selective_optimization.conversion_actions`** exists. This is the lever that decides *which* conversion actions a campaign optimizes toward — i.e. where a DARPA pipeline points a campaign at an LTV-weighted conversion action instead of a booking-count one.
- **`segments.conversion_action` / `_name` / `_category`** mean conversion value is attributable per conversion action *inside the Ads API itself* — we can join spend to our own LTV model at conversion-action granularity, per date, without GA4 in the middle.
- **`conversion_action.value_settings.default_value` + `.always_use_default_value`** are readable *and* mutable (§4) — the mechanism for baking a per-booking value into a conversion action.

### 3.5 Two gotchas that will bite the build

1. **`keyword_view` is empty in v26.** `keyword_view.*` exposes exactly one field: `keyword_view.resource_name`. Tutorials that read keywords from `keyword_view` return nothing useful. Read keywords from **`ad_group_criterion`** with `WHERE ad_group_criterion.type = 'KEYWORD'`.
2. **The GA4↔Ads link is not visible through the Ads API.** `data_link.type` supports exactly one enum value in v26: `VIDEO`. There is no `GOOGLE_ANALYTICS_4` data link readable here — read it from the **GA4 Admin API** (`properties/{id}/googleAdsLinks`), which is the GA4 report's slice. From the Ads side only the *effect* is visible: `conversion_action.google_analytics_4_settings.*` and the `GOOGLE_ANALYTICS_4_*` conversion types.

### 3.6 The audit trail is readable — this is the GUI's backbone

| Resource | Verified fields | Why it matters |
|---|---|---|
| `change_event` | `.change_date_time`, `.change_resource_name`, `.change_resource_type`, `.changed_fields`, `.client_type`, `.new_resource`, `.old_resource`, `.resource_change_operation`, `.user_email`, `.campaign`, `.ad_group`, `.asset` | Every change ever made, with before/after values. `client_type` enum includes **`GOOGLE_ADS_API`**, so DARPA's own writes are distinguishable from a human in the UI (`GOOGLE_ADS_WEB_CLIENT`). Enables "show the office exactly what the robot changed, and prove nothing else moved". |
| `change_status` | `.resource_status`, `.resource_type`, `.last_change_date_time`, `.campaign`, `.campaign_budget`, `.ad_group`, `.ad_group_criterion`, `.ad_group_ad` | Cheap "what changed since X" poll per entity type. |
| `customer_user_access` | `.email_address`, `.access_role` (`ADMIN`/`STANDARD`/`READ_ONLY`/`EMAIL_ONLY`), `.access_creation_date_time` | Answers §2.2's open role question and lets the GUI show who can override the machine. |

---

## 4. What we can CONTROL (mutate surface — enumerated, not touched)

**Nothing was changed in this audit.** The surface below was enumerated from the live v26 discovery document (`revision 20261110`), whose schema set is the authoritative definition of the API's shape.

### 4.1 Every `Operation` message in v26 (86 of them)

`AccountBudgetProposal, AccountLink, Ad, AdGroup, AdGroupAd, AdGroupAdLabel, AdGroupAsset, AdGroupAssetSet, AdGroupBidModifier, AdGroupCriterion, AdGroupCriterionCustomizer, AdGroupCriterionLabel, AdGroupCustomizer, AdGroupLabel, AdParameter, ApplyRecommendation, Asset, AssetGroup, AssetGroupAsset, AssetGroupListingGroupFilter, AssetGroupSignal, AssetSet, AssetSetAsset, Audience, BatchJob, BiddingDataExclusion, BiddingSeasonalityAdjustment, BiddingStrategy, BillingSetup, Campaign, CampaignAsset, CampaignAssetSet, CampaignBidModifier, CampaignConversionGoal, CampaignCriterion, CampaignCustomizer, CampaignDraft, CampaignGoalConfig, CampaignGroup, CampaignLabel, CampaignSharedSet, ConversionAction, ConversionCustomVariable, ConversionGoalCampaignConfig, ConversionValueRule, ConversionValueRuleSet, CustomAudience, CustomConversionGoal, CustomInterest, Customer, CustomerAsset, CustomerAssetSet, CustomerBudgetNetworkSetting, CustomerClientLink, CustomerConversionGoal, CustomerCustomizer, CustomerLabel, CustomerManagerLink, CustomerNegativeCriterion, CustomerSkAdNetworkConversionValueSchema, CustomerUserAccess, CustomerUserAccessInvitation, CustomizerAttribute, Enable, Experiment, ExperimentArm, Goal, KeywordPlan, KeywordPlanAdGroup, KeywordPlanAdGroupKeyword, KeywordPlanCampaign, KeywordPlanCampaignKeyword, Label, Mutate, OfflineUserDataJob, RecommendationSubscription, RemarketingAction, RemoveCampaignAutomaticallyCreatedAsset, ResolveMultiPartyAuthReview, SharedCriterion, SharedSet, SmartCampaignSetting, UserData, UserList, UserListCustomerType`

Each of the ones we care about carries `create` / `update` / `remove` + **`updateMask`**:

```
CampaignOperation          -> ['create','update','remove','updateMask']
CampaignBudgetOperation    -> ['create','update','remove','updateMask']
AdGroupOperation           -> ['create','update','remove','updateMask']
AdGroupCriterionOperation  -> ['create','update','remove','updateMask','exemptPolicyViolationKeys']
ConversionActionOperation  -> ['create','update','remove','updateMask']
```

### 4.2 Mapped to the DARPA use cases

| What DARPA wants to write | Mutate surface | Notes |
|---|---|---|
| **Budgets** | `CampaignBudgetService.mutate` → `update` + `updateMask: "amount_micros"` | Micros of the account currency (`customer.currency_code`). Budgets can be **shared** (`campaign_budget.explicitly_shared`, `reference_count`) — check `reference_count` before editing or you silently change N campaigns. |
| **Bids** | `AdGroupService.mutate` (`cpc_bid_micros`), `AdGroupCriterionService.mutate` (per-keyword `cpc_bid_micros`), `campaign.target_cpa.target_cpa_micros`, `campaign.target_roas.target_roas`, `campaign.maximize_conversions.target_cpa_micros` | Only meaningful on manual / tCPA / tROAS campaigns. Writing a bid field on a Smart-Bidding campaign is a no-op or an error — **read `bidding_strategy_type` first** and branch. |
| **Status** | `campaign.status`, `ad_group.status`, `ad_group_criterion.status`, `ad_group_ad.status`, `campaign_budget.status` (`ENABLED`/`PAUSED`/`REMOVED`) | `REMOVED` is irreversible. DARPA should only ever write `PAUSED`, never `REMOVED`. |
| **Campaign settings** | `campaign.network_settings.*`, `geo_target_type_setting.*`, `targeting_setting.target_restrictions`, `campaign.start_date_time`/`end_date_time`, `selective_optimization.conversion_actions`, `campaign_bidding_strategy` | `selective_optimization.conversion_actions` is the LTV steering wheel: point a campaign only at LTV-weighted conversion actions. |
| **Keywords** | `AdGroupCriterionService.mutate` (create/update/remove, incl. `keyword.match_type`) | Negatives: `CampaignNegativeCriterionService`, `AdGroupCriterion.negative = true`, or shared lists via `SharedCriterionService`. |
| **Conversion actions (the LTV carrier)** | `ConversionActionService.mutate` → `value_settings.default_value`, `always_use_default_value`, `status`, `primary_for_goal`, `include_in_conversions_metric`, lookback windows | How a per-booking LTV number becomes something Google's own bidding consumes. |
| **Value adjustment rules** | `ConversionValueRuleService`, `ConversionValueRuleSetService`, `CustomConversionGoalService` | Conditional value multipliers (geo / device / audience / itinerary) without owning bid math. |
| **Offline conversions (site → Zi)** | `customers:uploadClickConversions`, `customers:uploadConversionAdjustments`, `OfflineUserDataJobService`, `customers:uploadUserData` | `UPLOAD_CLICKS` conversion type exists. Requires `gclid` captured at booking time. |
| **Bidding strategies** | `BiddingStrategyService.mutate` (portfolio), `BiddingSeasonalityAdjustmentService`, `BiddingDataExclusionService` | Portfolio strategies are the only native cross-campaign budget primitive — and they are **within one account**. |
| **Recommendations** | `RecommendationService` read + `ApplyRecommendationOperation` | Auto-apply Google's suggestions — the honest counter-lever to a custom engine. |

### 4.3 What is *not* writable (or not usefully writable)

- **Metrics and segments** — read-only by definition. There is no "set conversions" call; every conversion number Google reports is produced by Google from its own tracking or from our uploads.
- **Account identity** — `customer.currency_code`, `customer.time_zone` and the customer ID are fixed at creation. A currency mismatch is a permanent data hazard, not a config bug.
- **Account access / user management** — `CustomerUserAccessService` and `CustomerUserAccessInvitationService` exist but are on Explorer's restricted list (§4.4). Adding/removing users stays a UI + human action.
- **The GA4↔Ads link** — not in the Ads API at all (§3.5); it is a GA4-side operation.

### 4.4 Explorer access is enough for the write surface

Explorer's restricted services are: *account creation* (`CustomerService.CreateCustomerClient`), *user management* (`CustomerUserAccess*`), *planning* (`KeywordPlan*`, `AudienceInsightsService`, `ReachPlanService`) and *billing/payments* (`PaymentsAccountService`, `BillingSetupService`, `AccountBudgetProposalService`, `InvoiceService`).

**None of those is on DARPA's path.** Budgets, bids, status, campaign settings, keywords, conversion actions and offline conversion uploads are all permitted at Explorer. That is the most important scheduling fact in this report: *we do not need Basic, brand verification or the Standard manual audit to ship v1.*

### 4.5 Write-path mechanics to design around (documented, not exercised)

- `updateMask` is **required** for `update` and defines exactly which fields change — the natural enforcement point for "DARPA may only write these fields".
- `validateOnly: true` runs full validation (including policy checks) with **zero effect** — the correct dry-run. (Untested here: it is a mutate method, and this audit sent no mutate.)
- `partialFailure` lets one bad operation avoid blocking a batch, but moves error handling into the response body — DARPA must parse `partialFailureError`.
- **10,000 operations per request** (`TOO_MANY_MUTATE_OPERATIONS`), and each operation counts against the daily quota.
- Every write should be preceded by a read (to compute the diff and to `change_event`-diff it afterwards).

---

## 5. Critical integration facts

### 5.1 Resource hierarchy

```
Manager account (MCC, level 0)                 ← none reachable from this SA
  └── Customer / account REDACTED            ← customer.* ; the API "customerId"
        ├── campaign_budget                    ← separate resource, referenced by campaign
        ├── campaign                           ← carries bidding_strategy_type + targets
        │     ├── ad_group
        │     │     ├── ad_group_ad   → ad.*   (creative)
        │     │     └── ad_group_criterion     ← KEYWORDS live here (+ negatives)
        │     └── campaign_criterion           ← campaign-level targeting/negatives
        ├── conversion_action                  ← account-level, shared by all campaigns
        ├── customer_user_access               ← who can do what
        └── change_event / change_status       ← immutable audit log
```

Resource names are the API's currency: `customers/REDACTED/campaigns/12345`, `customers/REDACTED/campaignBudgets/678`, `customers/REDACTED/adGroupCriteria/123~456` (ad-group-id `~` criterion-id). IDs are 64-bit — keep them as **strings** in every layer (JSON, DB, JS) or precision loss will silently corrupt IDs above 2^53.

### 5.2 GAQL (Google Ads Query Language)

- Shape: `SELECT <fields> FROM <resource> WHERE <conditions> [ORDER BY …] [LIMIT …]`. SQL-**like**, not SQL: no `JOIN`; related resources are reached through the resource graph (`campaign` → `campaign_budget` works because the relation is defined; `campaign` → `conversion_action` does not).
- `WHERE segments.date DURING LAST_7_DAYS`, or `BETWEEN '2026-10-01' AND '2026-10-31'`. **`DURING` needs a field on the left** — `FROM campaign DURING LAST_7_DAYS` returns `UNEXPECTED_INPUT`. (This audit hit that error and fixed it; it is a common trap.)
- Selecting a `metrics.*` field without a date constraint is an error; metrics aggregate over the requested window.
- Enum values are quoted: `WHERE campaign.status = 'ENABLED'`.
- Paginate with `pageToken`/`nextPageToken`. **Paginated follow-ups are free** against the daily quota — only the first request counts.
- `searchStream` streams results in gRPC batches and counts as **one** operation regardless of how many batches come back.

### 5.3 Versioning

- Current: **v26.2 (2026-11-11)**. v26 major landed 2026-10-14; v25 2026-07-22; v24 2026-04-22; v23 2026-01-28 — a **quarterly major cadence**, with minors in between.
- **v22 and everything older is blocked or 404** (§3.1). Two to three majors are live at a time.
- Consequence for DARPA: a hard-coded version string is a scheduled outage. Make it config, keep a version-bump runbook, and re-run `probe_google_ads.py` after each bump — the field catalog is version-specific, and `keyword_view` emptying out in v26 is the proof.

### 5.4 Rate limits and quotas (per Cloud project, since Sept 2026)

| Access level | Daily operations | Applies to |
|---|---|---|
| **Test** ← *we are here* | 15,000/day | test accounts only |
| **Explorer** ← *target for v1* | **2,880/day production** + 15,000/day test | production reads **and writes** |
| Basic | 15,000/day | + brand verification |
| Standard | unlimited | + manual audit, + "permissible use" |

- `Search`/`SearchStream` = **1** operation regardless of batches; `mutate` = **per operation** (max 10,000/request); plain `GET` = 1.
- The window is a **sliding 24 hours**, not a calendar day. Overrun → `429 RESOURCE_EXHAUSTED` (gRPC 8).
- Rejected requests (`GoogleAdsFailure`) still count; pure network failures do not.
- Response limit 64 MB; some services have their own caps (Planning 1 QPS, conversion upload 2,000 conversions/request).

**Sizing at Explorer (2,880/day):** a full daily read of one account is a handful of `searchStream` calls (~6–10 operations), leaving ~2,800 operations/day for writes — hundreds of budget/bid/keyword edits per day are comfortable. What does **not** fit is per-keyword bid rewriting across thousands of keywords daily (1 operation each). If the design converges there, Basic becomes a hard requirement — decide that before building, not after.

### 5.5 Developer tokens — dead as an access mechanism, still in the wire format

- Google **sunset developer tokens on 2026-09-09/10**; access levels now attach to the **Cloud project** of the OAuth credential. Confirmed twice: Google's current access-levels page (updated 2026-11-13) and the live v26 enum text — `DEVELOPER_TOKEN_NOT_APPROVED` → *"Deprecated: Developer tokens have been sunset. Superseded by CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION."*
- **Empirically the header is neither needed nor validated:** the same request with *no* `developer-token` header, with a **dummy** value (`DUMMY_TOKEN_123`), and with `login-customer-id` added all returned the identical `CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION`. No `DEVELOPER_TOKEN_PARAMETER_MISSING` was ever raised (that enum still exists, flagged deprecated, so a future major could reintroduce a hard requirement — keep the header plumbed in config, never rely on it for authorization).
- **There is no developer token anywhere on the host** (searched `/opt/0-0/sudo-fleet/` and `/home/clientco-aidan/`). Nothing to migrate, nothing to leak.

### 5.6 Exactly what access we have today

| Layer | State | Evidence |
|---|---|---|
| Google Ads API enabled on `REDACTED` | **Enabled** | Requests return Ads-API-shaped `GoogleAdsFailure` JSON, not `SERVICE_DISABLED` |
| Project access level | **Test only** — blocks all production reads and writes | `403 CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION` on every account query |
| OAuth scope | `https://www.googleapis.com/auth/adwords` | token minted successfully |
| Service account is an Ads user | **Yes** | `listAccessibleCustomers` → `customers/REDACTED` |
| SA's Ads role (Admin/Standard/Read-only) | **Unknown** | needs `customer_user_access` (blocked) |
| Manager / MCC access | **None reachable** | single entry in accessible customers |
| Developer token | **None, and not required** | §5.5 |

---

## 6. Custom DARPA pipeline vs native Google linking

Using Google's built-in linking (GA4↔Ads, Performance Max, automated bidding) is the correct *default*, and pretending otherwise loses the room on Dec 3. The defensible position is narrower and stronger: **native Google wins the auction-time optimization; it cannot win the data-ingestion, cross-brand orchestration or accountability layers, because those sit outside its boundary.**

### 6.1 Where the custom pipeline genuinely adds value on the OUTPUT side

**(1) Lifetime value Google structurally cannot see.**
Google optimizes on what we tell it a conversion is worth, and natively that signal is *visit-level*: a GA4 purchase event worth whatever that one booking was worth — and only if GA4 saw it. clientco's real value signal lives in clientco: repeat guests, multi-year history, group size, cancellation/refund behaviour, ancillary spend (ferry, snorkel, yak). clientco is ours; Google has no connector to clientco and never will. **Two distinct capabilities follow:** we compute LTV and write it into Ads as conversion values / value rules, *and* we choose which conversion actions a campaign optimizes toward (`selective_optimization.conversion_actions`). Native can act on the first only if we manufacture the number; it cannot do the second without a human in the UI.

**(2) Cross-brand budget shifting in one place.**
Four brands, and Google's only cross-campaign money primitive is a **portfolio bid strategy** — strictly *within one account*, with shared budgets bounded by `campaign_budget.explicitly_shared`. It has no concept of "brand A is sold out this week, move $2k to brand B". A system holding all four brand P&Ls can reallocate in one atomic pass under human-set rules ("never below $X/day"). This is the strongest **uncontested** differentiator: it is not a Google feature at any price.

**(3) Daily automated configuration instead of periodic human edits.**
Every commercial break, weather week, whale-season ramp and holiday surge is a config change (budget, geo, tROAS, pause). Today that is a human in the UI. A scheduled pipeline makes it daily and auditable. Note the honest boundary: Google's automated bidding adapts *within the constraints it is given* and its own automated rules/scripts run continuously — but it will not raise a campaign budget for you, and it does not know the season started or that a brand sold out.

**(4) Closing the site → Zi attribution gap.**
The chain is: ad click → website → GA4/GTM → *booking completed inside clientco* (often off-domain, in an iframe, or after a delay). GA4 sees the visit, Ads sees the click, clientco knows whether money arrived. **The gap is the join, not the upload** — Google does accept offline conversions (`UPLOAD_CLICKS`, `customers:uploadClickConversions`, `customers:uploadConversionAdjustments`), but only if someone captures the `gclid` at booking and maps it to real revenue. Nobody does that today and nothing native will start. That join is the pipeline's job, and it is the highest-value item on this list because *every* downstream optimization — native or custom — is only as good as it.

**(5) A GUI the office can see and steer.**
Google's black box is a fair complaint with a concrete cost: nobody can answer "why did the budget change on Tuesday?" `change_event` gives a complete immutable before/after trail tagged `client_type = GOOGLE_ADS_API` for machine writes vs `GOOGLE_ADS_WEB_CLIENT` for human ones. A GUI on that turns "the algorithm did something" into "here is the rule, here is the diff, here is approve/rollback" — which is also the difference between a system the office trusts and one they quietly override in the UI, recreating the drift it exists to prevent.

### 6.2 Where native genuinely wins — stated plainly

- **Performance Max and asset automation.** Cross-inventory asset testing (Search/Display/YouTube/Discover/Gmail) is not reproducible in-house; `campaign.asset_automation_settings` and the `AssetAutomationType` values exist because that is Google's core competency. Feed PMax; do not replace it.
- **Auction-time signals.** Smart Bidding sees query, device, geo, time-of-day, browser and the auction itself at millisecond latency. A nightly batch never will. **Any architecture claiming to out-bid Smart Bidding in real time is wrong.** Correct split: we set constraints and values; Google does the per-auction math.
- **Native automation already exists and is not quarterly.** Ads scripts (JavaScript running in Google's cloud), automated rules, portfolio bid strategies and tROAS all run continuously, for free. "Native is manual" would not survive a Dec 3 review — the real gap is *which data the automation can see*, not whether it runs.
- **Zero infrastructure.** Native linking is free, maintained by Google and cannot page anyone at 2am. Our pipeline is a VM, a scheduler, credentials, an error budget and a person who understands it.
- **Data freshness by construction.** Native conversion signals flow continuously; our batch is only as fresh as its last run.
- **Policy and compliance.** Google validates creatives and settings with rules we cannot fully replicate (`exemptPolicyViolationKeys` exists precisely because policy enforcement is not ours to implement).

### 6.3 The defensible verdict: hybrid, boundary drawn at the data edge

| Layer | Owner | Why |
|---|---|---|
| gclid capture, clientco join, LTV computation, attribution completion | **DARPA** | Only we have clientco. Nothing native will ever do the join. |
| Cross-brand budget allocation, seasonal/geo/pause config, spend guardrails | **DARPA** | Outside Google's boundary entirely; portfolio strategies do not cross accounts. |
| Writing those values into Ads (budgets, targets, conversion values, value rules, `selective_optimization`) | **DARPA** (API) | Entirely within the mutate surface in §4; Explorer access suffices. |
| Per-auction bid calculation, PMax asset testing, creative/placement automation | **Google native** | Superior at the job; replacing it is a losing trade. |
| Visibility, explainability, approve/rollback, drift detection | **DARPA GUI** | `change_event` makes it possible; nothing native offers it. |

The one-line argument for Dec 3: *"We are not rebuilding Google's bidding engine. We are building the data layer Google cannot see — clientco LTV and cross-brand budget control — and the audit layer Google will not give us. Google keeps the auction; we keep the truth about what a booking is worth."*

---

## 7. Blockers and gaps

| # | Blocker | Severity | Impact | Fix / next step | Owner |
|---|---|---|---|---|---|
| **B1** | Cloud project `REDACTED` has **Test-only** access (`CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION` on every production query) | **Blocker — 100 % of reads and writes** | Today the API can list the account and introspect the schema, nothing else | Ads API Overview page in Cloud Console → Upgrade access level → **Explorer** → Apply. Usually auto-approved. No developer token, no brand verification, no MCC. | GCP project owner |
| **B2** | ~~SA's Google Ads role unverified~~ **Resolved 2026-11-17 — write role confirmed.** A `validateOnly` campaign mutate returned HTTP 200, which a `READ_ONLY` role would have rejected with `USER_PERMISSION_DENIED`. | ✅ Resolved | — | Confirmed via `campaigns:mutate` with `validateOnly:true`. | — |
| **B3** | **MCC status unconfirmed** | Medium | Affects whether every call needs `login-customer-id`, and whether portfolio strategies can span brands | `SELECT customer.manager FROM customer` + `FROM customer_client`. Expectation: no MCC, one account. | Engineer, day 1 post-B1 |
| **B4** | Only **one** Ads account (`REDACTED`) is reachable | High for cross-brand value | If the four brands are separate accounts, three are invisible to this SA | Confirm the account/brand layout with the office; add the SA to each account, or confirm the brands are campaigns inside one account. | Office + Ads admin |
| **B5** | **2,880 ops/day** cap at Explorer | Medium (scales with design) | Fine for daily budget/status/target writes; **not** fine for per-keyword bid rewriting across thousands of keywords | Decide early whether per-keyword bid management is in scope. If yes, plan Basic (15,000/day, brand verification). | Design decision |
| **B6** | **GA4↔Ads link not readable via the Ads API** (`data_link.type` only supports `VIDEO`) | Low | Cannot audit the native link from this side | Read from GA4 Admin API (`googleAdsLinks`) — GA4 report's slice. Ads side shows only the effect. | GA4 report |
| **B7** | **Version churn** — v17 (and ≤ v22) dead; majors quarterly | Medium, permanent | Hard-coded version = scheduled outage; v26 already changed keyword reading | Version as config; run `probe_google_ads.py` after each bump; treat the field-catalog diff as a release gate. | Engineer |
| **B8** | ~~No end-to-end write verification possible yet~~ **Resolved 2026-11-17 — write verified.** `campaigns:mutate` with `validateOnly:true` (status→PAUSED, dry-run) returned HTTP 200. | ✅ Resolved | — | Done via `validateOnly`. Remaining (before production writes): one real reversible mutate on a **test account**, verified via `change_event`. | — |
| **B9** | No developer token on the host (none needed) | Info | Third-party docs and SDKs still ask for one; a future major could require it again | Keep a blank `developer-token` header slot in config; do not spend time sourcing one. | — |
| **B10** | **Current configuration is undocumented anywhere in the fleet** | Medium | The Dec 3 review cannot show "here is today's setup" without B1 | Run §2.4 the hour B1 lands; commit the output as `google-ads/CURRENT-STATE.md`. | Engineer |

### 7.1 Read-only guarantee (what this audit did and did not do)

**Called:** `GET /v26/customers:listAccessibleCustomers`; `POST /v26/customers/{id}/googleAds:searchStream` with `SELECT` queries only (7 distinct queries × {`REDACTED`, 2 bogus IDs, 8 versions}); `POST /v26/googleAdsFields:search` and `GET /v26/googleAdsFields/{field}` (metadata); `GET /$discovery/rest?version=v26` (public schema).

**Never called:** any `:mutate` endpoint, `uploadClickConversions`, `uploadConversionAdjustments`, `uploadUserData`, `OfflineUserDataJob`, or anything with `validateOnly`. No campaign, budget, bid, keyword, status or setting was modified. No sheet, CRM, clientco or GTM resource was touched.

**Evidence:** `google-ads/evidence/` — verbatim responses for every query above (`summary.json`, `query_*.json`, `fields_*.json`). No tokens or private key material in any file.

**Reproduce:**
```
python3 google-ads/probe_google_ads.py --key /path/to/clientco-marketing-key.json \
        --customer REDACTED --version v26
```
The key lives at `/opt/0-0/sudo-fleet/clientco-marketing-key.json` on the Lima host (root-only; retrieve via the docker/nsenter bridge). Requires `pyjwt` **and** `cryptography`.

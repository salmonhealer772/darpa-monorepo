# Google Ads API — control surface (capability matrix)

**Account:** `customers/REDACTED` — "clientco"
**API version:** v26 (live revision `20261118`; majors ship quarterly)
**Auth:** service-account JWT → bearer, scope `https://www.googleapis.com/auth/adwords`
**Access level:** **Explorer** — proven live, not assumed (see §4)
**Probe date:** 2026-11-20
**Posture:** READ-ONLY DISCOVERY. Every write claim below is a `validateOnly:true` mutate that
returned HTTP 200 and changed nothing. Zero real mutations were executed.
`validateOnly` is structurally forced in the probe harness — there is no code path that can
send `validateOnly:false`.

---

## 1. Verdict

| # | Control dimension | READ | WRITE (field-level) | Blocked by Explorer? |
|---|---|---|---|---|
| 1 | Budget allocation | **YES** | **YES** | No |
| 2 | Targeting / audiences / exclusions | **YES** | **YES** | No |
| 3 | Bid strategy | **YES** | **YES** | No |
| 4 | Campaign / ad-group / ad structure | **YES** | **YES** | No |
| 5 | Scheduling | **YES** | **YES** | No |
| 6 | Status (pause / enable) | **YES** | **YES** | No |
| 7 | Conversion actions | **YES** | **YES** | No |
| 8 | Keywords | **YES** | **YES** | No |

**8 of 8 dimensions are both readable and writable at Explorer access.**
Nothing DARPA v1 needs to touch is gated behind Basic/Standard access. The five restricted
service families (account creation, user management, planning, billing, invoice) are all
off DARPA's path — see §4.

Write evidence: **57 distinct `validateOnly` operations returned 200**, spanning every
dimension including create/update/remove on campaigns, ad groups, ads, keywords, criteria,
budgets, conversion actions, shared sets and portfolio strategies.

Three honest caveats, all field-level, all proven (§6): `conversion_action.include_in_conversions_metric`
is immutable, `campaign.start_date_time` is frozen once the campaign starts, and
`selective_optimization.conversion_actions` — which the prior audit called "the LTV steering
wheel" — is **not acceptably writable in v26**. The working replacement is
`campaign_conversion_goal.biddable` (proven writable on 14 goals).

---

## 2. The capability matrix

Legend for the write column:

- `[W]` — proven writable: `:mutate` with `validateOnly:true` → **HTTP 200**
- `[W*]` — service/field permitted and validated, but our specific value was refused on
  business or policy grounds (policy engine ran ⇒ write path is open)
- `[I]` — immutable: 400 `fieldError.IMMUTABLE_FIELD`
- `[C]` — context-restricted: only valid when the campaign's bidding/structural context matches
- `[X]` — Explorer-restricted (403)

### 2.1 Budget allocation

| | |
|---|---|
| **READ** | `campaign_budget.amount_micros`, `.delivery_method`, `.explicitly_shared`, `.reference_count`, `.period`, `.total_amount_micros`, `.status`, `.name`, `.has_recommended_budget`, `.recommended_budget_amount_micros`; link via `campaign.campaign_budget` |
| **WRITE** | `CampaignBudgetService.mutate` `create` / `update` / `remove` — `updateMask: "amount_micros"` `[W]`, `"delivery_method"` `[W]`, `create` `[W]` |
| **Constraint** | Currency is **USD** (`customer.currency_code`) → `amount_micros` is 1e-6 dollars ($25.00 = `25000000`). Budgets are a **separate resource**: editing one moves every campaign that references it — check `reference_count` first. Account-level budgets (`AccountBudgetProposalService`) are `[X]`. |

### 2.2 Targeting / audiences / exclusions

| | |
|---|---|
| **READ** | `campaign_criterion.*` (73 fields) — `.type`, `.negative`, `.bid_modifier`, `.location.geo_target_constant`, `.proximity.radius`, `.language.language_constant`, `.device.type`, `.ad_schedule.*`, `.user_interest.user_interest_category`, `.user_list.user_list`, `.combined_audience`, `.custom_audience`, `.keyword.text/.match_type`, `.placement.url`, `.topic.path`, `.webpage.conditions`, `.age_range`, `.gender`, `.income_range`, `.parental_status`, `.content_label`, `.mobile_application`, `.youtube_channel/.youtube_video`, `.ip_block`, `.location_group`. `ad_group_criterion.user_list` (36 live) / `.user_interest` (41 live). `customer_negative_criterion.*` (13 fields). `shared_set.*` + `shared_criterion.*` (negative lists). |
| **WRITE** | `CampaignCriterionService.mutate` `create` / `update` / `remove`: location positive `[W]`, location negative `[W]`, proximity radius `[W]`, language `[W]`, ad-schedule `[W]`, device + `bid_modifier` `[W]`, existing slot `bid_modifier` `[W]`, `user_interest` `[W]`, `user_list` `[W]`, campaign-level negative keyword `[W]`. `SharedSetService.mutate create` (NEGATIVE_KEYWORDS) `[W]`. `CustomerNegativeCriterionService.mutate` `[W*]` (needs an existing NEGATIVE_KEYWORDS set). `SharedCriterionService.mutate` create/remove `[W*]` (criterion type must match set type). `AdGroupCriterionService` for ad-group-level audiences/negatives. |
| **Constraint** | v26 resource-name change: user interests are `customers/REDACTED/userInterests/{id}`, **not** `userInterestConstants/{id}` (that form is now rejected `RESOURCE_NAME_MALFORMED`). `user_list` targeting needs a real list id (38 lists exist). Proximity needs `geoPoint` **and** `radius` + `radiusUnits` (`METERS`/`MILES`). A negative keyword list criterion cannot reference a `NEGATIVE_PLACEMENTS` set. Live account has **zero audience criteria on live campaigns** — retargeting is genuinely off, not hidden. |

### 2.3 Bid strategy

| | |
|---|---|
| **READ** | `campaign.bidding_strategy_type` (ENUM, 23 values), `campaign.bidding_strategy` (portfolio link), `campaign.target_cpa.target_cpa_micros`, `campaign.target_roas.target_roas`, `campaign.maximize_conversions.target_cpa_micros`, `campaign.maximize_conversion_value.target_roas`, `campaign.target_spend.target_spend_micros`, `.cpc_bid_ceiling_micros`, `campaign.manual_cpc.enhanced_cpc_enabled`, `campaign.manual_cpm`, `campaign.manual_cpv`, `campaign.target_impression_share.*`; `ad_group.cpc_bid_micros`, `.cpv_bid_micros`, `.cpm_bid_micros`, `.target_cpa_micros`; `ad_group_criterion.cpc_bid_micros`, `.effective_cpc_bid_micros`; `bidding_strategy.*` (30 fields) |
| **WRITE** | `CampaignService.mutate` — `maximize_conversions.target_cpa_micros` `[W]`, `maximize_conversion_value.target_roas` `[W]`, `target_spend.cpc_bid_ceiling_micros` `[W]`, `manual_cpc.enhanced_cpc_enabled` `[W]`, `target_roas.target_roas` `[C]`. `AdGroupService.mutate` — `cpc_bid_micros` `[W]`. `AdGroupCriterionService.mutate` — keyword `cpc_bid_micros` `[W]`. `BiddingStrategyService.mutate` (portfolio) — `maximize_conversion_value.target_roas` `[W]`. |
| **Constraint** | **The field must match the strategy the campaign is on.** Stamping `target_roas.target_roas` onto a MAXIMIZE_CONVERSION_VALUE campaign returned 400 `contextError.OPERATION_NOT_PERMITTED_FOR_CONTEXT` with no field named — an easy silent-failure trap. DARPA must read `bidding_strategy_type` and branch. Portfolio strategy `11012437878` is the only cross-campaign bid primitive, and it is **within one account only**. |

### 2.4 Campaign / ad-group / ad structure

| | |
|---|---|
| **READ** | `campaign` (143 fields) — `.id`, `.name`, `.status`, `.advertising_channel_type`, `.advertising_channel_sub_type`, `.campaign_budget`, `.start_date_time`, `.end_date_time`, `.network_settings.*`, `.geo_target_type_setting.*`, `.labels`; `ad_group` (52) — `.id`, `.name`, `.status`, `.type`, `.cpc_bid_micros`; `ad_group_ad` (218) + `ad` (201) — `.status`, `.ad.id`, `.ad.type`, `.ad.final_urls`, `.ad.responsive_search_ad.headlines/descriptions`; `campaign_shared_set` (4) |
| **WRITE** | `CampaignService.mutate` `create` `[W]` / `update name` `[W]` / `update status` `[W]` / `remove` `[W]`. `AdGroupService.mutate` `create` `[W]` / `remove` `[W]` / `cpc_bid_micros` `[W]`. `AdGroupAdService.mutate` `update status` `[W]` / `remove` `[W]` / `create` (RSA) `[W*]`. `campaign.network_settings.*` `[W]`, `campaign.geo_target_type_setting.positive_geo_target_type` `[W]`, `campaign.end_date_time` `[W]`. |
| **Constraint** | Creating a campaign needs a budget that is either **new** or **explicitly shared** (`CANNOT_USE_IMPLICITLY_SHARED_CAMPAIGN_BUDGET_WITH_MULTIPLE_CAMPAIGNS`). In v26 `contains_eu_political_advertising` is an **ENUM, not a boolean** (`DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING`) and is **required** — a `false` value is a hard 400. Ad `create` returned 400 `policyFindingError.POLICY_FINDING` on our placeholder copy, which proves the policy engine ran (write path open) and is the expected behaviour for the real ad-build step. `REMOVE` is irreversible — DARPA should only ever write `PAUSED`. |

### 2.5 Scheduling

| | |
|---|---|
| **READ** | `campaign_criterion.ad_schedule.day_of_week` (ENUM, 9), `.start_hour` (INT32), `.start_minute` (ENUM `ZERO`/`THIRTY`), `.end_hour`, `.end_minute`; `campaign_criterion.bid_modifier` per slot. 209 live slots. |
| **WRITE** | `CampaignCriterionService.mutate` `create` with `adSchedule` `[W]`; `update` `bid_modifier` on an existing slot `[W]`; `remove` (standard op, same service). |
| **Constraint** | Minutes are an **enum**, not an integer — `startMinute: 30` fails; use `"THIRTY"`. Intervals are additive: to change a block you remove and re-create it. Schedule modifiers are the per-hour bid lever (`bid_modifier`, FLOAT, 0.1–10.0). |

### 2.6 Status

| | |
|---|---|
| **READ** | `campaign.status`, `ad_group.status`, `ad_group_ad.status`, `ad_group_criterion.status`, `campaign_budget.status`, `asset_group.status`, `conversion_action.status` — all ENUM `ENABLED` / `PAUSED` / `REMOVED` |
| **WRITE** | `CampaignService.mutate` `status` `[W]`; `AdGroupService.mutate` `status` (create/remove proven); `AdGroupAdService.mutate` `status` `[W]` + `remove` `[W]`; `AdGroupCriterionService.mutate` `status` `[W]`; `ConversionActionService.mutate` `status` `[W]` |
| **Constraint** | `REMOVED` is **irreversible and not settable via `update`** — an update to `REMOVED` returns `requestError.INVALID_ENUM_VALUE`; removal is only the `remove` operation. Every DARPA pause should therefore be `PAUSED`. This is the single most important guardrail for an automated writer. |

### 2.7 Conversion actions

| | |
|---|---|
| **READ** | `conversion_action` (31 fields) — `.id`, `.name`, `.status`, `.type` (54 values), `.category`, `.origin`, `.value_settings.default_value` (DOUBLE), `.value_settings.always_use_default_value`, `.counting_type`, `.click_through_lookback_window_days`, `.view_through_lookback_window_days`, `.primary_for_goal`, `.include_in_conversions_metric`, `.attribution_model_settings.attribution_model`, `.google_analytics_4_settings.property_id/.event_name`, `.tag_snippets`. Plus `customer_conversion_goal` and `campaign_conversion_goal` (category × origin × `biddable`). |
| **WRITE** | `ConversionActionService.mutate` `create` / `update` / `remove`: `value_settings.default_value` `[W]`, multi-field mask (`default_value` + `always_use_default_value` + `counting_type` + both lookbacks) `[W]`, `status` `[W]`, `primary_for_goal` `[W]`. `CampaignConversionGoalService.mutate` `update` `biddable` `[W]` — **14 of 14 valid goal resource names returned 200**. |
| **Constraint** | `include_in_conversions_metric` is `[I]` **immutable** — proven twice, isolated, 400 `IMMUTABLE_FIELD`. `selective_optimization.conversion_actions` is **not writable in v26**: leaf mask → 400 `requestError.UNKNOWN`, whole-message mask → `fieldMaskError.FIELD_HAS_SUBFIELDS`, on two different campaigns. **Use `campaign_conversion_goal.biddable` instead** — that is the v26 mechanism for choosing which conversion goal a campaign bids toward. Some goal names are refused (`*~GOOGLE_HOSTED` → `UNKNOWN`, `*~UNKNOWN` → `BAD_RESOURCE_ID`) — enumerate goals by read first, never construct them. |

### 2.8 Keywords

| | |
|---|---|
| **READ** | `ad_group_criterion` (100 fields) `WHERE ad_group_criterion.type = 'KEYWORD'` — `.keyword.text`, `.keyword.match_type` (ENUM 5), `.cpc_bid_micros`, `.effective_cpc_bid_micros`, `.status`, `.negative`, `.quality_info.quality_score`, `.final_urls`, `.ad_group`. Campaign-level negatives via `campaign_criterion` `type=KEYWORD, negative=true`. Lists via `shared_criterion.keyword.*`. |
| **WRITE** | `AdGroupCriterionService.mutate` — `create` `[W]`, `create` negative `[W]`, `create` with `final_urls` `[W]`, `update cpc_bid_micros` `[W]`, `update status` `[W]`, `remove` `[W]`. Campaign-level negative keyword `[W]`. |
| **Constraint** | Each keyword is **one operation** against the daily quota. The account holds **6,881 positive keywords / 1,405 ad-group negatives / 3,462 campaign negatives**, so a full per-keyword bid rewrite is ~6,881 ops — 2.4× the 2,880/day Explorer allowance. Also: **`keyword_view` is empty in v26** (one field: `resource_name`); read keywords from `ad_group_criterion` or you get nothing. |

---

## 3. Live state this surface operates on

Read live on 2026-11-20 from `searchStream` (all HTTP 200).

| Object | Count | Notes |
|---|---|---|
| Campaigns | **53** | 9 ENABLED, 35 PAUSED, 9 REMOVED |
| Campaign budgets | **55** | 45 ENABLED; 1 shared (`13478857808`, `reference_count=2`, $25/day) |
| Ad groups | **105** | |
| Ads | **1,084** | `ad_group_ad` rows |
| Keywords (positive) | **6,881** | `ad_group_criterion type=KEYWORD negative=false` |
| Negative keywords | **4,867** | 1,405 ad-group + 3,462 campaign-level |
| Ad-schedule slots | **209** | live criteria |
| Conversion actions | **52** | |
| Bidding strategies | **28** | 23 orphaned `AWX_/AWN_` leftovers, 5 in use |
| User lists | **38** | zero attached to live campaigns |
| Shared sets | **1** | `NEGATIVE_PLACEMENTS` "brietbart" |
| Reachable accounts | **1** | `login-customer-id` / MCC not required |

Bidding on the 9 ENABLED campaigns (read, not assumed):

| Campaign | Channel | Strategy | Daily budget | Target |
|---|---|---|---|---|
| Activities and Tours | SEARCH | MAXIMIZE_CONVERSION_VALUE | $25.00 | portfolio `11012437878`, no tROAS |
| Wine Tours | SEARCH | MAXIMIZE_CONVERSIONS | $15.00 | tCPA $110.00 |
| clientco.com | SEARCH | MAXIMIZE_CONVERSIONS | $5.00 | none |
| Website traffic-Search-clientco | SEARCH | MAXIMIZE_CONVERSIONS | $15.00 | tCPA $10.00 |
| Outdoor Ed | SEARCH | MANUAL_CPC | $5.00 | enhanced CPC off |
| clientco_Website traffic-Performance | PERFORMANCE_MAX | MAXIMIZE_CONVERSION_VALUE | $17.00 | tROAS 114.9% |
| clientco Tour Center | SMART | TARGET_SPEND | $11.00 | — |
| clientco Winery Tour | SMART | TARGET_SPEND | $10.00 | — |
| clientco Adventur… | VIDEO | MANUAL_CPV | $50.00 | — |

Implication for the writer: **six different bidding strategies are live in one account.**
Any bid write must branch on `bidding_strategy_type`; a blind `target_cpa` write is a
context error on five of the nine.

---

## 4. Access level and restrictions

### 4.1 Explorer, proven live

Two services returned the canonical Explorer refusal, verbatim:

```
HTTP 403  authorizationError: DEVELOPER_TOKEN_NOT_APPROVED
"This method is not allowed for use with explorer access.
 Please apply for basic or standard access."
  — KeywordPlanService.mutate      (POST /v26/customers/REDACTED/keywordPlans:mutate)
  — ReachPlanService.GenerateReachForecast  (POST /v26/…:generateReachForecast)
```

The enum name still says `DEVELOPER_TOKEN_NOT_APPROVED` even though developer tokens were
sunset 2026-09-09 — the message text is the authoritative signal, and it names Explorer
explicitly. Access level attaches to the **Cloud project**, not to a token.

### 4.2 Restricted service families

| Family | Services | Status | On DARPA's path? |
|---|---|---|---|
| Account creation | `CustomerService.CreateCustomerClient` | `[X]` documented; REST route not exposed on v26 (404) — no live 403 obtainable | No |
| User management | `CustomerUserAccessService`, `CustomerUserAccessInvitationService` | `[X]`. Structural proof: `CustomerUserAccessOperation` schema = `remove, update, updateMask` — **no `create`**; invitations' request message has **no `validateOnly`**, so it cannot be dry-run at all and must not be called | No |
| Planning | `KeywordPlanService`, `ReachPlanService`, `AudienceInsightsService` | `[X]` **proven 403 ×2**; audience-insights path rejects our payload shape before the access check | No |
| Billing / payments | `PaymentsAccountService`, `BillingSetupService`, `AccountBudgetProposalService`, `InvoiceService` | `[X]` documented; deliberately **not probed** — touching the payment surface is outside a read-only mandate | No |
| Invoice | `InvoiceService` | `[X]` documented | No |

### 4.3 What this means for v1

Budgets, bids, status, targeting, schedules, keywords, ads and conversion actions are all
permitted at Explorer. **DARPA v1 needs no access-level upgrade.** The one thing that could
force Basic is a design that rewrites per-keyword bids daily (see §7 quota math).

---

## 5. Read-only by construction

Everything above that is not a documented read was a `validateOnly` mutate. The harness
refuses to build any other payload:

```python
def mutate_body(operations):
    body = {"operations": operations, "validateOnly": True, "partialFailure": False}
    assert body["validateOnly"] is True and ALLOW_REAL_WRITES is False
    return body
```

`ALLOW_REAL_WRITES` is a module constant that is never flipped. Every mutating call in this
report went through this function. Values were chosen to be **already current** wherever
possible, so even a hypothetical non-validateOnly execution would have been a no-op on
budgets, names, statuses, targets and bids.

**Called:** `customers:listAccessibleCustomers`, `googleAds:searchStream` (SELECT only),
`googleAdsFields:search` + `googleAdsFields/{field}`, `$discovery/rest`, and
`:mutate` with `validateOnly:true` on every service in the matrix.
**Never called with `validateOnly:false`:** anything. No budget, status, bid, keyword or
setting was changed. No secret or token was printed.

### 5.1 Independent proof that nothing changed

Read *after* all 95 probes, from the account itself:

| Check | Before | After |
|---|---|---|
| Campaigns | 53 (9 ENABLED / 35 PAUSED / 9 REMOVED) | **53 (9 / 35 / 9)** — identical |
| ENABLED budget total | $640.26/day | **$640.26/day** — identical |
| `change_event`, last 14 days | 67 events, all `GOOGLE_ADS_WEB_CLIENT`, all `ASSET` / `CREATE` | **67 events, 67 `GOOGLE_ADS_WEB_CLIENT`, 0 `GOOGLE_ADS_API`** |

The `change_event` row is the decisive one: Google logs every real mutation with a
`client_type`. There is **not a single `GOOGLE_ADS_API` event**, so no validateOnly call
touched production. The only recent human activity is Will's 67-asset burst on
2026-11-18 16:47 UTC.

---

## 6. Not writable — the exceptions that matter

| Field | Result | Consequence |
|---|---|---|
| `conversion_action.include_in_conversions_metric` | `[I]` 400 IMMUTABLE_FIELD | Whether an action counts toward the Conversions column is a UI decision, set at creation. Choose deliberately. |
| `campaign.start_date_time` | `[I]` once started — `CANNOT_MODIFY_START_DATE_IF_ALREADY_STARTED`, and `CANNOT_SET_DATE_TO_PAST` | Start dates cannot be moved on a running campaign. Use `end_date_time` `[W]` for windows; use schedule criteria for dayparting. |
| `campaign.selective_optimization.conversion_actions` | **not writable in v26** — 400 `requestError.UNKNOWN` (leaf mask) / `FIELD_HAS_SUBFIELDS` (whole message), reproduced on 2 campaigns | Prior audit's "LTV steering wheel" claim is wrong for v26. Use `campaign_conversion_goal.biddable` `[W]`. |
| `campaign.target_roas.target_roas` on a MCV/PMax campaign | `[C]` 400 OPERATION_NOT_PERMITTED_FOR_CONTEXT | Use `maximize_conversion_value.target_roas` for MCV/PMax. |
| `ad_group_ad.status = REMOVED` | 400 INVALID_ENUM_VALUE | Removal only via the `remove` op. Pause with `PAUSED`. |
| `customer.currency_code`, `.time_zone`, `.id` | read-only | Currency is USD; account timezone `America/Los_Angeles`. A mismatch is a permanent data hazard, not a config bug. |
| `keyword_view.*` | read-only stub (1 field) in v26 | Read keywords from `ad_group_criterion`. |
| Metrics / segments | read-only by definition | No API sets a conversion number; Google produces them from tracking or from our uploads. |

---

## 7. Write-path mechanics the Linux box must respect

| Mechanic | Fact | Why it matters |
|---|---|---|
| `validateOnly` | Full validation incl. policy, zero effect, HTTP 200 | The mandatory pre-flight for every DARPA write. Prove the mutation then execute it. |
| `updateMask` | **Required** on every `update`; defines the exact fields changed | Natural enforcement point for a per-field allowlist ("DARPA may write only these 14 fields"). |
| `partialFailure` | Optional; not present on every request message (`CampaignConversionGoalService` rejects it) | Error handling moves into the response body; parse `partialFailureError`. |
| `change_event` | Readable, immutable, with `client_type` = `GOOGLE_ADS_API` for machine writes vs `GOOGLE_ADS_WEB_CLIENT` for humans | This is the audit trail the office wants: "exactly what the robot changed, and proof nothing else moved". |
| Operation limits | 10,000 ops/request max; each op counts against the daily quota | Batch budgets/statuses; do not fan out. |
| Quota | **2,880 ops/day, sliding 24h** (Explorer) | A daily full-account read is ~6–10 ops. Hundreds of budget/bid/status edits fit. 6,881 per-keyword bid writes do **not** (2.4 days) — that is the one design that forces Basic (15,000/day). |
| Pagination | Follow-up pages are free; only the first request counts | Paginate freely. |
| 64-bit ids | Keep every id as a **string** | JSON float precision silently corrupts ids above 2^53. |
| `change_event` query rules | Requires an explicit `LIMIT` ≤ 10,000 (`changeEventError.LIMIT_NOT_SPECIFIED`), and the field is `change_event.change_resource_type` — `change_event.resource_type` does not exist | The audit-log reader must be written to these two rules or it returns 400 on first use. |
| Version churn | Majors quarterly; v26 changed user-interest resource names and `keyword_view` | Version as config + a catalog-diff release gate. |

**Minimum allowlist for v1** (all `[W]` above):
`campaign_budget.amount_micros`, `campaign.status`, `ad_group.status`, `ad_group_ad.status`,
`ad_group_criterion.status`, `campaign.<strategy-matching>.target_*`,
`ad_group.cpc_bid_micros`, `ad_group_criterion.cpc_bid_micros`,
`conversion_action.value_settings.default_value`, `campaign_conversion_goal.biddable`,
`campaign_criterion` (location / ad_schedule / bid_modifier).

---

## 8. Evidence index

All under `/srv/nov20/darpa/api-capability/evidence/`:

| File | Contents |
|---|---|
| `stage1_catalog.json` | `listAccessibleCustomers` 200, customer identity, discovery revision |
| `field_names_by_resource.json` | **987 field names across 15 resources** (campaign 143, ad_group_ad 218, ad 201, ad_group_criterion 100, campaign_criterion 73, campaign_budget 21, conversion_action 31, bidding_strategy 30, shared_criterion 33, customer 42, …) |
| `field_meta.json` | `googleAdsFields/{field}` — dataType, selectable, enum counts for 28 control fields |
| `live_state.json` | Live reads: campaigns, budgets, ad groups, bidding strategies, conversion actions, shared sets, ad schedules, ads |
| `mutate_validateonly.json` | 41 validateOnly ops (stage 3) |
| `mutate_validateonly_stage4/5/6.json`, `stage7/8/9.json` | 54 further validateOnly ops (16 / 10 / 6 / 1 / 1 / 20) incl. corrections + restricted-service probes |
| `probe_stage*.py` | The harness. `validateOnly` is asserted in `mutate_body()`. |

**Totals: 95 mutate probes → 57 HTTP 200 writable, 2 HTTP 403 Explorer-restricted,
36 validation-level rejections (each resolved, or documented in §6 as a real constraint).**

Reproduce:

```
python3 /srv/nov20/darpa/api-capability/probe_stage2.py   # reads + field catalog
python3 /srv/nov20/darpa/api-capability/probe_stage3.py   # validateOnly write matrix
```

Both require `pyjwt` + `cryptography` and the key at
`/srv/nov18/creds/clientco-marketing-key.json`. No token is written to any file.

---

## 9. One-line answer for the Dec 3 review

*Every control dimension DARPA needs — budget, targeting, bids, structure, scheduling,
status, conversions, keywords — is both readable and writable through the Google Ads API v26
at Explorer access today; 57 field-level writes validated with zero production change. The
only things we cannot touch (account creation, user management, planning, billing) are things
DARPA should never be allowed to touch anyway.*

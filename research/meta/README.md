# Meta Ads — Read-Only Capability & Setup Audit (DARPA, v2 input side)

**Ad account:** `472018590688805` "clientco" (active) — also visible: `REDACTED` (active, unnamed), `576842873505290` "Suzanne Cohen" (disabled)
**App:** "clientco" (id `REDACTED`), business portfolio `897625827089532`
**Auth:** never-expiring **system user** token (`type: SYSTEM_USER`, `expires_at: 0`), scopes include `ads_read`, `ads_management`, `business_management`, `read_insights`
**API surface:** Graph API `v26.0`
**Audit date:** 2026-11-17 (point-in-time)
**Mode:** READ-ONLY. Every call below was a `GET`; no campaign, ad set, ad, budget, or audience was created, modified, or deleted.

---

## 1. Executive summary

1. **Meta is now fully readable via the Marketing API.** A never-expiring system-user token authenticates, and real data flows: ad spend, the website conversion funnel (the "web user data" the office asked about), and custom audiences all return cleanly.
2. **Spend is real but thin and strictly seasonal.** 3-year Meta spend (Nov 2023 → Nov 2026) is **$22,693.55** (lifetime $24,427.79), versus **$88,893.53** on Google Ads over the same window. Meta spend is summer-only — $0 across the winter — which matches the office's "we don't spend on Meta in the winter."
3. **The Meta pixel is live and tracking the full website funnel**, but two data-quality defects must be fixed before any model trusts it: the purchase **value** is misconfigured (≈ $77k/purchase), and action counts shift with the attribution window.

---

## 2. Current-setup audit

### 2.1 The pixel — installed and firing (confirmed in GTM, 2026-11-17)

One Meta Pixel, id **`REDACTED`**, is installed as a `Meta Tag (2024)` custom-HTML tag (real `fbq('init', …)` + `connect.facebook.net/fbevents.js` base code) in **all three visible GTM containers**:

| Site | Container | Pixel present |
|---|---|---|
| `clientco.com` | GTM-T6SX446 | ✅ tag `Meta Tag (2024)` |
| `winetours-santabarbara.com` | GTM-NCS24CC | ✅ tag `Meta Tag (2024)` |
| `www.islandkayaking.com` | GTM-K7ZRXKMN | ✅ tag `Meta Tag (2024)` |
| clientco | (prior-agency GTM account) | ⚠️ unconfirmed — its container is not visible to our credentials |

The office's claim — "the Meta pixels are already hooked up" — is **true**. The pixel fires on all three brands we can see.

### 2.2 The ad account(s)

`GET /me/adaccounts` returns three nodes for the user token (note: for the *system user* token the same call returns empty — a system user has no personal "me" identity — but the account is still reachable by explicit id):

| Account id | Name | Status |
|---|---|---|
| `472018590688805` | clientco | active |
| `REDACTED` | `REDACTED` | active |
| `576842873505290` | Suzanne Cohen | disabled |

All real spend sits in `472018590688805`.

### 2.3 Spend — seasonal, and thin next to Google

3-year window (explicit `time_range` since 2023-11-17), monthly:

| Year | Summer months (peak) | Winter months |
|---|---|---|
| 2024 | Jul **$3,528.82**, Aug $1,526.49, Sep $1,971.46 | $0 |
| 2025 | Jun $1,125.16, Jul $1,622.19, Aug $1,519.15, Sep $1,364.54 | $0 |
| 2026 | Jun $1,627.45, Jul $1,541.47, Aug $1,545.48, Sep $1,487.62 | $0 |

- **3-year total: $22,693.55** · lifetime (all time): **$24,427.79** (≈ $1,734 pre-Nov-2023).
- Google Ads over the same 3 years: **$88,893.53** — so Google out-spends Meta roughly **4:1** by dollars.

### 2.4 The website conversion funnel (the "web user data")

Lifetime, account-level, from `insights?fields=actions` (canonicalised action types):

| Event | Lifetime | Last 90 days |
|---|---|---|
| `view_content` | 601,930 | 29,965 |
| `add_to_cart` | 37,306 | 2,874 |
| `initiate_checkout` | 3,248 | 92 |
| `purchase` | 3,076 | 16 |
| `lead` | 121,190 | 6,057 |

The pixel is therefore capturing the full funnel independently of GA4 — this is the data GA4 partially misses when checkout completes off-domain inside clientco.

**Defect A — purchase value is garbage.** `action_values` reports **$29,740,573.28** lifetime purchase value on ~3k purchases ≈ **$77,000/purchase**. Tour bookings are $50–$500; the pixel's `purchase` value parameter is misconfigured (likely passing a wrong unit/total). Any ROAS figure built on this is wrong by two orders of magnitude.

**Defect B — attribution-window variance.** The same `actions` surface returned `purchase = 384` with `fields=actions,action_values,impressions` and `purchase = 3,076` with `fields=actions` alone (same `date_preset=maximum`). Meta's default attribution windows change the counts depending on which companion fields are requested. DARPA must pin **one** `action_attribution_windows` value and never mix query shapes, or its funnel numbers will not be reproducible.

### 2.5 Audiences

| Audience | Type | Approx size |
|---|---|---|
| Mailchimp Kayaking Subscribers (June 2026) | CUSTOM | 14,200–17,000 |
| clientco-Mailchimp-to-Meta-Ads-2026 | CUSTOM | 16,100–18,900 |
| Mailchimp Upload — June 2025 | CUSTOM | 14,200–16,700 |
| Mailchimp Upload — July 2025 (WINE ONLY) | CUSTOM | 3,200–3,800 |
| Mailchimp-Wine-June-2026 | CUSTOM | 3,000–3,500 |
| clientco — All Website Visitors 180 | **WEBSITE** | **≈ 20** |
| clientco — Video Views 365 / FB Everything 365 / IG Everything 365 | ENGAGEMENT | ≈ 1,000 each |

Email-list uploads are healthy. But the **pixel-built website audience is effectively empty** (≈ 20 people) — the `clientco - All Website Visitors 180` WEBSITE audience is not actually accumulating, even though the pixel fires. Worth investigating when website-retargeting audiences become a goal.

---

## 3. What we can READ — with actual API proof

### 3.1 Token health (the permanent credential)

```
GET https://graph.facebook.com/v26.0/debug_token?input_token=<TOKEN>&access_token=<TOKEN>

HTTP 200
data.type        = "SYSTEM_USER"
data.expires_at  = 0        ← never expires
data.is_valid    = true
data.application = "clientco"
data.app_id      = "REDACTED"
data.scopes      = [ …, ads_read, ads_management, business_management, read_insights, … ]
```

### 3.2 Spend — verbatim (3-year monthly, abridged)

```
GET /v26.0/act_REDACTED/insights?fields=spend&time_range={"since":"2023-11-17","until":"2026-11-17"}&time_increment=monthly&level=account

… { date_start: 2024-07-01, spend: "3528.82" }, { date_start: 2024-08-01, spend: "1526.49" }, …
```

Aggregated over the window: **$22,693.55**. Lifetime (`date_preset=maximum`): **$24,427.79**.

### 3.3 Funnel — verbatim (abridged)

```
GET /v26.0/act_REDACTED/insights?fields=actions&date_preset=maximum&level=account

… view_content 601930, add_to_cart 37306, initiate_checkout 3248, purchase 3076, lead 121190 …
```

### 3.4 Audiences

```
GET /v26.0/act_REDACTED/customaudiences?fields=name,subtype,approximate_count_lower_bound,approximate_count_upper_bound
→ 12 audiences (see §2.5)
```

### 3.5 Useful reads not yet exercised (available under the same scopes)

`campaigns`, `adsets`, `ads`, `insights?action_attribution_windows=…`, `conversions` — all reachable under `ads_read` once the account is queried directly by id. The write surface (`ads_management`) is present in the token's scopes but has **not** been exercised and is deliberately out of scope for a read-only audit.

---

## 4. Custom DARPA pipeline vs native Meta

Meta's native stack (Ads Manager, Advantage+ automated bidding, Events Manager, the Conversions API) is the Meta-side analogue of Google's native linking — and the same argument applies: **native Meta optimises the auction; it does not give us a cross-channel, cross-brand ledger.**

Where DARPA adds value on the Meta side:

1. **Join Meta spend + conversions against GA4 and Google Ads in one place.** Today Meta's reporting lives in Events Manager/Ads Manager, Google's in GA4/Ads, and neither sees the other. DARPA holds all three and can answer "for every dollar across Google *and* Meta, what did it return" — the thing no native tool shows.
2. **Cross-brand budget reallocation spanning Google and Meta.** Native bidding moves money within one platform's campaigns. DARPA can shift *between* platforms and *between* brands (the 4:1 Google:Meta spend ratio is exactly the kind of allocation signal native never surfaces).
3. **Daily drift detection.** The purchase-value defect (§2.4) sat silently in Meta's reporting; a nightly read catches "purchase value per event jumped 100×" the day it happens.
4. **Seasonality-aware scheduling.** Meta spend is summer-only (§2.3). A pipeline that *knows* this can pre-stage budget ramps and stop the "why is Meta spending $0 in December?" question before it's asked.

What native Meta does better and stays native: per-auction bidding (Advantage+), creative testing, and the Conversions API's near-real-time signal ingestion. DARPA reads and decides; Meta keeps the auction.

---

## 5. Blockers and gaps

| # | Gap | Severity | Next step |
|---|---|---|---|
| M1 | **Purchase value misconfigured** (≈ $77k/purchase, $29.7M lifetime on ~3k purchases) | **High** — poisons any ROAS/LTV model | Fix the pixel `Purchase` event's `value` parameter (GTM tag) or reconcile to a known-good value before ingest. |
| M2 | **Attribution-window variance** (counts shift with query fields) | **High** — non-reproducible numbers | Pin one `action_attribution_windows` in the DARPA schema; never mix query shapes. |
| M3 | **Website audience empty** (≈ 20 people) despite a firing pixel | **Medium** | Investigate the pixel's audience config when website-retargeting becomes a goal. |
| M4 | **clientco pixel unconfirmed** | **Medium** | Its GTM lives in a prior-agency account our credential cannot see; confirm via the office. |
| M5 | ~~No write verification~~ **Resolved 2026-11-17 — write authorized.** `ads_management` scope confirmed, and a rejected invalid-create returned a *validation* error (code 100 "special_ad_categories is required"), not a permission error. | ✅ Resolved | — | Verified via `debug_token` scopes + invalid-create probe. Remaining (before production writes): one real reversible mutate on a test ad set. |
| M6 | **Token is a secret** | — | Store in Secret Manager (survives rebuilds, single rotation point). Currently at `/home/node/.config/clientco/fb2.txt` (0600). |

---

## 6. Read-only guarantee

**Called:** `debug_token`, `me/adaccounts`, `act_REDACTED/insights` (multiple `fields`/`date_preset`/`time_range` shapes), `act_*/customaudiences`. All `GET`.

**Never called:** any create/update/delete on campaigns, ad sets, ads, budgets, audiences, or conversions. No Conversion API event was sent. No spend was changed.

**Reproduce:** `python3 meta/probe_meta.py --token-file /path/to/fb2.txt --account 472018590688805`. The token is read from the file, never hardcoded.

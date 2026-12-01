# Google Data Manager API

**Status: BLOCKED on 4 access gates. The API surface is fully known and implementable; 4 human actions are required.**

## The 4 gates (verified 2026-11-24)

| # | gate | state | who clears it |
|---|---|---|---|
| 1 | `datamanager.googleapis.com` enabled | NOT enabled; SA 403 on both projects | GCP project Owner/Editor or Service Usage Admin |
| 2 | `roles/serviceusage.serviceUsageConsumer` for the SA | absent (403 on enable + get) | project IAM admin |
| 3 | `UPLOAD_CLICKS` conversion action in Ads account `REDACTED` | **0 exist** (40+ actions, none of this type) | Ads account **Admin** (UI) |
| 4 | Enhanced-conversions terms signed | unverified | Ads admin (UI) |

Clear these four and the code path has no unknowns. `clientco-marketing` is a data-plane identity only — it cannot enable APIs or create conversion actions.

## Exact API surface (official docs, 2026-11-17)

```
POST https://datamanager.googleapis.com/v1/events:ingest
GET  https://datamanager.googleapis.com/v1/requestStatus:retrieve?requestId=...
```

- **Auth:** OAuth2 bearer, scope `https://www.googleapis.com/auth/datamanager` (service-account JWT works, no `sub`, no developer token).
- **Required:** `eventSource: "WEB"`, `encoding: "HEX"` (for UserData), `destinations.operatingAccount` = the Ads account that OWNS the conversion action (`REDACTED`).
- **Preflight:** `validateOnly: true` — validates without ingesting; our only way to prove the wiring.
- **Dedupe:** `transactionId` = the dedupe key (stable booking id). First event wins; later same-id = adjustment. No retraction.

## Request shape
```json
{"destinations":[{"operatingAccount":{"accountType":"GOOGLE_ADS","accountId":"REDACTED"},
  "loginAccount":{"accountType":"GOOGLE_ADS","accountId":"REDACTED"},
  "productDestinationId":"<UPLOAD_CLICKS action id>"}],
 "encoding":"HEX","consent":{"adUserData":"CONSENT_GRANTED","adPersonalization":"CONSENT_GRANTED"},
 "events":[{"transactionId":"<booking id>","eventTimestamp":"2026-11-23T14:07:01-08:00",
  "eventSource":"WEB","conversionValue":129.0,"currency":"USD",
  "userData":{"userIdentifiers":[{"emailAddress":"<sha256 hex>"},{"phoneNumber":"<sha256 hex>"}]}}],
 "validateOnly":true}
```

## Hashing (Google's rules — differ from Meta)
email: lowercase, trim ALL whitespace; gmail/googlemail strip dots + `+`. phone: E.164 **with** leading `+`. name: lowercase, drop prefixes/suffixes. Never hash `gclid`/`gbraid`/`wbraid`.

## Key facts
- **Window: 63 days** (enhanced-conversions-for-leads path; no click id). Guard: refuse anything >60 days.
- **Fast-fail:** one bad row fails the WHOLE batch (opposite of the Ads API). Validate each row.
- **Limits:** 2,000 events/req · 300 req/min · 100,000 req/day.
- **Match rate is unmeasured** — upload ~100 known bookings and compare `requestStatus` success vs Ads UI (~3h lag).

## Ordered steps (each write gated on human approval)
1. Quota project = `REDACTED` (where the SA lives).
2. Enable the API (Owner/Editor): `gcloud services enable datamanager.googleapis.com --project REDACTED`.
3. Grant SA `roles/serviceusage.serviceUsageConsumer` in that project.
4. Create the `UPLOAD_CLICKS` conversion action (Ads Admin UI: Goals → Conversions → New → Import → **Conversions from clicks**). Record the action id = `productDestinationId`.
5. Sign enhanced-conversions terms (Ads Admin UI).
6. Prove with `validateOnly: true` on 1–5 bookings → one live batch ≤10 → `requestStatus:retrieve` → scale.

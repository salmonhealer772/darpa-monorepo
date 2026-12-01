# darpa-threading — System Design Document

**Date: 2026-11-24 · Status: design (identity resolution). Infra partially live; the capture endpoint is the missing piece.**

## 1. Purpose — the ONLY thing this job does

`darpa-threading` does **identity resolution**. It writes a **tag — a variable in our database — that attaches a web user (the GA4 `user_pseudo_id`, and/or the Meta `fbclid`) to the clientco booking or Close.com deal that person made.**

One row in `darpa.thread_map`:

```
booking/lead_id  →  user_pseudo_id (the web user)  →  gclid  →  campaign
```

That tag lives in **our BigQuery**. Not in Google/Meta's reporting. This is the whole job — not a side output, not a bonus.

## 2. The problem

clientco knows **WHO booked** — clientco `email` (99.7%) / Close `contact_email` — and it records the **web sessions** that visited (GA4 export: `user_pseudo_id` + `gclid` + `campaign`). The missing link is the one between them: *"this web session = this booking."* The job builds that link and writes it to the database.

## 3. Final output (point blank)

`darpa.thread_map` — **one row per sold trip, carrying the web user's `user_pseudo_id` (the tag) + `gclid` + `campaign`.** Most web users never bought → they get no tag (correct, not a bug).

## 4. The mechanism (capture → store → join → tag)

1. **Capture** — a GTM tag on the CF7 lead form fires on CF7's native `wpcf7mailsent` event. It reads the **email** + the GA4 **`client_id`** (+ `fbclid`), SHA-256-hashes the email, and **POSTs `(email_hash, client_id, fbclid, ts)` to a first-party endpoint**.
2. **Store** — the endpoint (a tiny Cloud Run service `thread-capture`) writes that row to `darpa.thread_capture`.
3. **Join** — the `darpa-threading` job joins `hash(close.email) = thread_capture.email_hash → user_pseudo_id`, then pulls `gclid` + `campaign` from the GA4 export.
4. **Tag** — write the result to `darpa.thread_map`.

**Why a first-party endpoint** (not GA4 user-properties): we own the table, so there's no 36-char truncation, no consent-gating, no GTM4WP dependency. The only thing that has to be true is that the tag fires on the form and the endpoint receives the pair.

## 5. The two sources

### Close — threaded (buildable now)
The CF7 form is on **our** WordPress site → the capture tag fires → email + `client_id` are linked → the join works → `thread_map` gets the tag.

### clientco — blocked on the SPA (honest)
The clientco checkout is an SPA that discards query params and does not load our GTM, so we cannot capture the web-session id at the clientco booking moment. clientco threading needs **one** of: (a) access to the clientco container `GTM-KCH3SPM`, or (b) a clientco-side integration. Until then, **clientco gets campaign-attribution (email upload), not a tag** — but the job's identity-resolution output is `thread_map`, and Close is the source that fills it.

## 6. Inputs (BigQuery)

| source | table | keys used |
|---|---|---|
| **Close** leads | `darpa.daily_close_lead` / `_opportunity` | `contact_email`, `contact_phone`, `value` |
| **clientco** bookings | `darpa.daily_clientco` | `email` (99.7%), `name`, `mobile`, `passenger_count` |
| web sessions | `analytics_*` (GA4 export) | `user_pseudo_id`, `gclid`, `traffic_source` |
| **captured pairs** | `darpa.thread_capture` | `email_hash`, `client_id`, `fbclid`, `ts` |

## 7. Outputs

### 7a. `darpa.thread_map` — the tag (identity resolution)
One row per sold trip, keyed on the client:

| column | from | meaning |
|---|---|---|
| `lead_id` / `opportunity_id` | `daily_close_*` | the client (Close) |
| `email` | `daily_close_*` | the client |
| `user_pseudo_id` | GA4 export | **the tag** — the web user |
| `gclid` | GA4 export | the ad click |
| `campaign` | GA4 `traffic_source.name` | which campaign drove it |
| `email_hash` | SHA-256(email) | the bridge key |

### 7b. `darpa.thread_capture` — the raw captured pairs (first-party endpoint)

| column | from | meaning |
|---|---|---|
| `email_hash` | GTM tag (SHA-256) | the hashed email |
| `client_id` | GTM tag (`_ga` cookie) | the web session id |
| `fbclid` | GTM tag (URL) | the Meta click id (nullable) |
| `ts` | endpoint | capture time |

## 8. Infrastructure

**Live:**
- Google Ads + Meta API access (SA admin, pixel `REDACTED`).
- The email + web-session data (loaders + GA4 export).

**To build (the missing pieces):**
- `infra/gtm-capture/` — the capture tag (fires `wpcf7mailsent`, POSTs the pair to the endpoint).
- `thread-capture` — a Cloud Run service + `darpa.thread_capture` table.
- `run-job/` — the job: join `thread_capture` → GA4 → `thread_map`.

## 9. Hashing

One rule for the bridge: `trim → lowercase → strip gmail/googlemail dots + everything after '+' → SHA-256 → hex` (full 64 chars — we own the table, no truncation). Used identically by the tag and the job.

## 10. Incremental + backfill

- **Daily run**: for each Close lead with no `thread_map` row, join its email → `thread_capture` → `user_pseudo_id` → write the tag. Idempotent.
- **Backwards pass** (`backfill/`): sweep history. The `thread_capture` table only fills going forward (capture can't be backfilled), so the thread covers leads that arrive *after* the capture goes live.

## 11. Naming audit

| thing | name |
|---|---|
| Cloud Run job | `darpa-threading` |
| Scheduler | `darpa-threading-schedule` |
| Capture endpoint | `thread-capture` (Cloud Run) |
| Captured pairs table | `darpa.thread_capture` |
| **The tag (output)** | `darpa.thread_map` |
| **The tag variable (join key)** | `user_pseudo_id` |
| The bridge key | `email_hash` (SHA-256) |

## 12. Not negotiable

READ-ONLY vs Close/clientco · SHA-256 all PII, never log raw · idempotent · the tag lives in OUR database.

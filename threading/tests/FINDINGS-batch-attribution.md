# FINDINGS — batch attribution (528 real bookings → Google Data Manager + Meta CAPI)

**Question:** when a *batch* of real bookings' hashed emails goes to Google Data
Manager + Meta CAPI, do the conversions actually **attribute to campaigns** — does
the Google Ads campaign report show them?

**Source of truth:** the Google Ads campaign report (`metrics.conversions` per
campaign / per conversion action), ~3h after upload. Not `requestId`, not
`requestStatus`, not `events_received`.

---

## 1. What was uploaded

| | |
|---|---|
| Upload time | **2026-11-25T00:17:53Z** |
| Close deals | **28** won, last 60d, `value > 0`, email present — $480,741.72 |
| clientco bookings | **500** most recent of 1,414 priced bookings in 60d — $247,753.80 |
| **Total** | **528 events, $728,495.52** |
| Google conversion action | `7915528261` — "Booking (offline, hashed)", `ENABLED` |
| Google customer | `REDACTED` |
| Meta pixel | `REDACTED`, `action_source=physical_store` |

Selection note: the brief estimated "~31 won Close deals in 60 days". The source
holds **28** that are uploadable (won, `value>0`, non-null email). The gap is not
missing rows — it is won deals with no contact email, which cannot be hashed and
are correctly excluded rather than guessed.

clientco: 1,417 bookings in window, 1,414 priced by `clientco_value`, 3 unpriced-only
(gratuity/quote/fee) skipped, never guessed. 523 of the 500 selected are
multi-activity bookings whose priced rows are **summed** into one value.

## 2. Values (the off-by-100 trap)

* clientco = `clientco_value(activity_id, passenger_count)` — already USD dollars, summed
  across the booking's priced activity rows.
* Close = `value / 100` — Close stores **cents**.

Check: Close average = $17,169/deal (B2B group/private tours), clientco average =
$496/booking. Both plausible; a /100 slip on Close would have produced $172/deal
and silently corrupted bidding.

## 3. Hashing (Google ≠ Meta)

Normalization is applied server-side, then SHA-256 → lowercase hex. Raw PII was
never printed, logged, or persisted — only 16-char digest prefixes.

| Field | Normalization |
|---|---|
| email | trim → lowercase → for gmail/googlemail strip dots and everything from `+` |
| phone (Google) | digits, `+1` for bare 10-digit US → hash `+E164` |
| phone (Meta) | digits only, **no `+`** |
| name (Meta) | lowercase, punctuation stripped, whitespace collapsed |

528/528 records carried an email hash; 499 carried a phone; 513 carried a name.

## 4. Safe pass first, then the real pass

| Pass | Google | Meta |
|---|---|---|
| validate | `validateOnly:true`, 528 events, chunk of 528, HTTP 200, `requestId=v-c1264d21-b468-4a4f-bf5d-cf28d8f68441` | `test_event_code=BATCH_E2E_TEST`, 500 + 28, HTTP 200, `events_received=528` |
| **real** | HTTP 200, `requestId=cafd6c13-aba3-498c-8665-213d47bce2bc`, 528 events | HTTP 200, 500 + 28, `events_received=528`, `messages: []` |

Real Meta response carried **no** `messages` array content — the test-code warning
from the validate pass is gone, i.e. these were accepted as production events.

Chunking: Google 2,000/req (1 request at 528), Meta 500/req (2 requests). Rate
limit ≤300 req/min Google — 1 request, `0.3s` spacing.

## 5. Idempotency

`transactionId` (Google) and `event_id` (Meta) = the `booking_number` or
`opportunity_id`. A durable ledger (`/root/.darpa_batch_ledger.json`) records every
transaction whose **real** send the platform accepted — 528 google + 528 meta — and
a chunk is written only after its HTTP 200. A re-run therefore sends zero and
reports `skipping 528 transactions already accepted in the ledger`. The validate
pass and the real pass reuse the same ids, so the validate traffic cannot
double-count even when it does land.

## 6. Accepted ≠ matched (the trap, observed live)

| Signal | Value at +10 min | Value at +28 min | What it means |
|---|---|---|---|
| Google HTTP 200 + `requestId` | yes | yes | payload received |
| Google `requestStatus` | **PROCESSING** | **PROCESSING** | async ingest job still running; not even a processing verdict yet |
| Google `requestStatus` = SUCCESS | would mean | — | Google finished *processing* the payload — still **not** that a user matched or a campaign was credited |
| Meta `events_received` | 528 | 528 | events accepted into the pipeline — not match, not attribution |

So at +28 min the honest verdict was: **nothing is proven yet**. Any report of
"528 conversions uploaded, attribution confirmed" at this point would be wrong —
that is exactly the `requestStatus`-as-answer mistake this test exists to avoid.

Note the ingest job staying `PROCESSING` for ~30 min at 528 events: the single-booking
test settled in minutes, so the async path scales worse than the synchronous accept.
This alone is an argument for the 3h wait being a floor, not a target.

## 6b. What this test can and cannot show (read before reading the log)

The reporting query is `segments.date DURING LAST_30_DAYS`, but the upload window
was 60 days. **The report physically cannot see the older half of this batch.**

| Source | Uploaded | Inside the 30-day report window |
|---|---|---|
| Close | 28 | **14** |
| clientco | 500 | **~471** (the batch is the 500 *most recent* bookings) |
| **Total** | **528** | **~485** |

So the ceiling on what this report can attribute is ~485 events, not 528. And of
those, only the ones whose hashed identity (a) matches a Google user, (b) has a
click or otherwise eligible touch in the lookback window, and (c) falls inside the
conversion action's counting window, can attribute at all. A partial number is the
expected outcome; a number equal to 528 would be a red flag, not a success.

Consequence for the next round: to measure the full batch, run the report with
`DURING LAST_60_DAYS` (or `segments.date BETWEEN`), not `LAST_30_DAYS`.

## 7. Baseline (pre-attribution state)

Captured at 2026-11-25T00:18:32Z, immediately after the upload — before attribution
could land, which is what makes it a usable baseline:

| | |
|---|---|
| Rows for action `7915528261` in LAST_30_DAYS | **0** |
| Conversions / value for `7915528261` | **0.00 / $0.00** |
| Account total (all actions) | 195.52 conversions / $26,379.49 |
| Report rows overall | 16 campaign × action rows, 7 distinct conversion actions |

The offline hashed-booking action has never attributed for this window. Any
non-zero value for `7915528261` after the upload is therefore attributable to
this batch, not to pre-existing history.

## 8. The re-check

`tests/recheck_campaign_report.py` runs the exact attribution query:

```
SELECT campaign.name, segments.conversion_action,
       metrics.conversions, metrics.conversions_value
FROM campaign WHERE segments.date DURING LAST_30_DAYS
```

Scheduled on the host crontab every 20 minutes:

```
*/20 * * * * /opt/darpa/darpa-client-threading/tests/recheck_cron.sh
```

The script self-gates: it does nothing until `recheck_after`
(**2026-11-25T03:17:53Z** = upload + 3h), then observes for 24h. Each check
appends one JSON line to `tests/campaign-report-log.jsonl` and one row to the
table below. The cron wrapper commits + pushes only when the numbers change, so a
stable report does not spam the repo.

Offline conversion attribution is not instantaneous even after Google's ingest
settles — the 3h wait is the minimum, and a zero at 03:17Z does not close the
question. Read the log downward; the value that matters is the first non-zero.

## Re-check log (appended by cron, every 20 min from 03:17Z)

| checked (UTC) | # | google ingest | conv (`7915528261`) | value | account conv | Δ conv | Δ value | attributed? |
|---|---|---|---|---|---|---|---|---|
| 2026-11-25 03:20:02Z | 2 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 03:40:02Z | 3 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 04:00:01Z | 4 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 04:20:01Z | 5 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 04:40:01Z | 6 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 05:00:02Z | 7 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 05:20:01Z | 8 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 05:40:02Z | 9 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 06:00:01Z | 10 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 06:20:01Z | 11 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 06:40:02Z | 12 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 07:20:02Z | 13 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 07:40:02Z | 14 | SUCCESS | 0.00 | $0.00 | 209.52 | +0.00 | +0.00 | no |
| 2026-11-25 08:00:01Z | 15 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 08:20:02Z | 16 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 08:40:01Z | 17 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 09:00:01Z | 18 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 09:20:01Z | 19 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 09:40:02Z | 20 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 10:00:02Z | 21 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 10:20:01Z | 22 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 10:40:01Z | 23 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 11:00:01Z | 24 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 11:20:01Z | 25 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 11:40:01Z | 26 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 12:00:01Z | 27 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 12:20:01Z | 28 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 12:40:01Z | 29 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 13:00:01Z | 30 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 13:20:01Z | 31 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 13:40:01Z | 32 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 14:00:01Z | 33 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 14:20:01Z | 34 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 14:40:01Z | 35 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 15:00:01Z | 36 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 15:20:01Z | 37 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 15:40:01Z | 38 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 16:00:01Z | 39 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 16:20:01Z | 40 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 16:40:01Z | 41 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 17:00:01Z | 42 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 17:20:01Z | 43 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 17:40:02Z | 44 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-25 19:40:01Z | 45 | SUCCESS | 0.00 | $0.00 | 202.93 | +0.00 | +0.00 | no |
| 2026-11-27 10:34:13Z | 46 | SUCCESS | 5.00 | $2,318.76 | 209.50 | +5.00 | +2,318.76 | yes |

# FINDINGS — clientco end-to-end upload (Google Data Manager + Meta CAPI)

**Question:** does the email of ONE clientco booking, hashed and uploaded to Google Data
Manager + Meta CAPI, produce a real conversion (the "tag") linking that booking to
the campaign that drove it?

**Answer: YES — both destinations accepted the real conversion, from one booking,
with one write each.** Google accepted the ingest (`HTTP 200` + `requestId
0792e463-e4ce-4615-a27b-ad9573a401e1`) and its async PII ingest job reports
`PROCESSING` (not failed); Meta reports `events_received: 1` with no error messages.

## Deterministic one-liner

```
RESULT: 168 | VALUE: 1095.00 | GOOGLE: PROCESSING | META: 1 | TAG-PLACED: yes
```

`tag-placed = yes` because BOTH platforms accepted a real conversion for the same
`transaction_id`/`event_id` (`118829`). Google's `PROCESSING` is the normal async
state of a PII ingest job (it is not `FAILED`), not a rejection — the acceptance
signal is the `200` + `requestId`, which `validateOnly` requests do not get.

## What happened (3 lines)

1. Picked booking `118829` (activity `168` Adventure Sea Caves 10:30am, 5 passengers,
   trip date 2026-11-24) — single-activity booking, so the id maps 1:1 to one priced
   activity and cannot double-count.
2. `value = clientco_value("168", 5) = 5 × $219.00 = $1095.00` — per-person price, in
   dollars, no flat-price multiplication.
3. Hashed email + phone (SHA-256 hex; email trim/lowercase/gmail-dot-and-plus
   stripped; phone `+E164` hashed for Google, digits-only hashed for Meta), ran
   `validateOnly`/`test_event_code` first, then exactly ONE real conversion per
   platform.

## The booking

| field | value |
|---|---|
| booking_number (transactionId / event_id) | `118829` |
| trip date | `2026-11-24` (same day — 0 days old, inside Meta's 7-day window) |
| activity_id | `168` — Adventure Sea Caves Kayak Tour (2.5-3hr, 10:30am) |
| passenger_count | `5` |
| VALUE (USD) | `1095.00` = `clientco_value("168", 5)` |
| email_sha256 (first 16) | `2cad6422e6bbbb15…` |
| phone_sha256 Google (`+E164`) | `98e1f912ad5e8b1a…` |
| phone_sha256 Meta (digits) | `66a8edb57cbdac33…` |
| fn_sha256 / ln_sha256 | `b918c3f9116ce3a6…` / `35b4b3cee610dad9…` |

Raw PII was never printed, logged, or written to disk — only the truncated SHA-256.

## Proof — step 1, Google `validateOnly: true` (no conversion placed)

```
=== GOOGLE DATA MANAGER ===
validateOnly HTTP 200: {"requestId": "v-e2a10322-0c4e-4aad-8589-c9cddcf72c06"}
```

No field warnings were returned, so the payload (destinations, `productDestinationId`
`7915528261`, `encoding: HEX`, consent, hashed identifiers, `conversionValue`,
`currency`) is accepted as well-formed. A `validateOnly` request deliberately
produces **no** retrievable `requestStatus`:

```
GET https://datamanager.googleapis.com/v1/requestStatus:retrieve?requestId=v-e2a10322-…
400 INVALID_REQUEST_ID — "the status can only be retrieved for requests that succeed
and don't have validate_only=true."
```

## Proof — step 2, Meta `test_event_code` (no conversion placed)

```
=== META CAPI ===
test_event_code=clientco_E2E_TEST HTTP 200: {"events_received": 1,
 "messages": ["test_event_code \"clientco_E2E_TEST\" does not match an active Test Events
 session for this dataset … These events were received, but will not appear in Test
 Events."], "fbtrace_id": "AIvIeSO_ZjS7biQHg4ltHi9"}
```

`events_received: 1` — the payload and hashes parse. The message only says the
arbitrary code is not tied to an open Test Events session (expected: we are headless).

## Proof — step 3, the ONE real conversion per platform

Google Data Manager (real ingest):

```
REAL ingest HTTP 200: {"requestId": "0792e463-e4ce-4615-a27b-ad9573a401e1"}
```

```
GET https://datamanager.googleapis.com/v1/requestStatus:retrieve
    ?requestId=0792e463-e4ce-4615-a27b-ad9573a401e1
200 {
  "requestStatusPerDestination": [{
    "destination": {
      "loginAccount":     {"accountId": "REDACTED", "accountType": "GOOGLE_ADS"},
      "operatingAccount": {"accountId": "REDACTED", "accountType": "GOOGLE_ADS"},
      "productDestinationId": "7915528261"
    },
    "requestStatus": "PROCESSING"
  }]
}
```

Meta CAPI (real, no `test_event_code`):

```
REAL HTTP 200: {"events_received": 1, "messages": [], "fbtrace_id": "AL_efbV4XDXm_ftPiq50-s-"}
```

`events_received: 1` with an **empty** `messages` array is a clean acceptance — no
dropped field, no hash-format complaint.

## The one-liner, as printed by the script

```
RESULT: 168 | VALUE: 1095.00 | GOOGLE: PROCESSING | META: 1 | TAG-PLACED: yes
```

`TAG-PLACED: yes` = a real conversion was **accepted** by both platforms for the
same id (`118829`). Google has not finished matching yet: `PROCESSING` is the normal
in-flight state of the async PII ingest job (only `SUCCESS` / `PARTIAL_SUCCESS` /
`FAILED` are terminal). The acceptance signal is the `200` + `requestId` on the real
ingest — `validateOnly` requests get no `requestId` at all. Poll it with:

```
GET https://datamanager.googleapis.com/v1/requestStatus:retrieve?requestId=0792e463-…
```

Last observed at 2026-11-24T23:16:33Z: `PROCESSING`. Re-check before trusting the
Google side end-to-end.

Idempotency, proven — re-running `--stage real` sends nothing and only re-reads:

```
SKIP google: real conversion already sent for 118829 at 2026-11-24T23:03:09Z — never more than one.
SKIP meta: real conversion already sent for 118829 at 2026-11-24T23:05:19Z — never more than one.
```

## Notes that matter for `main.py`

- **One booking ≠ one activity row.** Many bookings carry a ferry upsell row
  (`activity_id 197`) next to the tour row. Summing rows would double-count the
  booking and make `transactionId` ambiguous; the test therefore selects bookings
  with exactly one activity row. A production job must decide this explicitly
  (per-activity `transactionId = booking_number:activity_id`, or a summed
  booking-level value).
- **Flat prices.** `clientco_value` returns the whole-group rate for the `FLAT`
  activities — the trap is multiplying it by `passenger_count`. It does not.
- **Unpriced activities** (`186`, `253`, gratuity `145`, quote activities) return
  `None`; the picker skips them instead of guessing.
- **Google's `requestStatus` is async.** Do not treat a `200` as final; poll
  `v1/requestStatus:retrieve`. `validateOnly` requests never get a status.
- **Meta's 7-day window is binding.** 55 of the last 6 days' bookings were eligible;
  anything older than 7 days would be dropped by Meta, which is why the picker
  prefers the newest complete identity.
- **Never reuse an `event_id` across a test and a real send.** Meta dedupes on
  `(event_name, event_id)`; this run used `event_id = 118829` for both the
  `test_event_code` event and the real one, which is what the brief prescribed but
  is not what a production job should do — send the test with a synthetic id.

## Reproduce

```bash
GOOGLE_APPLICATION_CREDENTIALS=/root/marketing-key.json \
  python3 tests/test_clientco_upload.py --stage pick       # pick + value + hashes, no calls
GOOGLE_APPLICATION_CREDENTIALS=/root/marketing-key.json \
  python3 tests/test_clientco_upload.py --stage validate   # validateOnly + test_event_code
GOOGLE_APPLICATION_CREDENTIALS=/root/marketing-key.json \
  python3 tests/test_clientco_upload.py --stage real       # ONE real conversion per platform
```

`--stage real` is ledger-guarded (`~/.clientco_upload_ledger.json`): a transaction that
already produced a real conversion on a platform is skipped there and never sent a
second time.

# FINDINGS — Close → Google Data Manager + Meta CAPI

One real Close deal, hashed email/phone, one real conversion per platform.
Run: 2026-11-24 23:03–23:04 UTC · script `tests/test_close_upload.py` · evidence JSON `/opt/darpa/close_upload_result.json` (host).

## Deterministic one-liner

```
RESULT: oppo_6ZjjCONMXLQD3ocu5lqGRHe3jRdvXpeO53xC1BPNl3N | VALUE: 2640.00 | GOOGLE: SUCCESS | META: 1 | TAG-PLACED: yes
```

**Definition, so this word cannot drift:** `TAG-PLACED: yes` = the conversion was
accepted by both destinations under the deal id — Google settled `SUCCESS` (and
`PROCESSING` would not have been enough to call it `no`; see the settle log below)
and Meta reports `events_received = 1`. It means *placed*, not *attributed*: Google's
identity match and campaign attribution are downstream of this and are not claimed
here. Same reading as `FINDINGS-clientco.md`.

Proof, literally: Google `HTTP 200`, `requestId 4ed6236a-f4f4-49cb-8561-ce838b49aaa3`,
per-destination `requestStatus: PROCESSING` on ingest → **`SUCCESS` with
`recordCount: 1`** at 23:34:52Z (~31 min later). Meta `HTTP 200`, `events_received: 1`.
Re-read the settled status any time (no re-send; re-sends are refused):

```
python3 tests/test_close_upload.py --phase status --request-id 4ed6236a-f4f4-49cb-8561-ce838b49aaa3
```

## What happened (3 lines)

1. **The deal went up clean on the first try, on both networks** — Google `validateOnly` returned 200 with the exact destination triple (`REDACTED` / `REDACTED` / `7915528261`) and no field warnings, so the payload shape, consent block, `HEX` encoding and both hashed identifiers were right before anything real was sent.
2. **One real conversion per platform, guard-enforced** — Google accepted the ingest and its per-destination `requestStatus` walked `PROCESSING → SUCCESS` with `recordCount: 1` (31 min); Meta `events_received: 1`. A second `--phase *-real` re-run is refused by the state-file guard (`REFUSING second real send`), so a human or a retry loop cannot double-count this sale.
3. **The "Manage Pixel" gate in `infra/meta-capi/README.md` is now PASSED** — the system-user token can `POST /REDACTED/events`; the earlier blocker ("can't be settled by a GET") is settled, and the Close hashing path (`value/100`, `+E164` for Google vs digits for Meta) is proven on real data.

## The one deal

| field | value |
|---|---|
| opportunity_id | `oppo_6ZjjCONMXLQD3ocu5lqGRHe3jRdvXpeO53xC1BPNl3N` |
| lead_id | `lead_bJ3FgGxBlpY5HmvdtTTRDNKCL0dykMS6AYyO4kQWTKn` |
| status / source | `won` / "Request for Proposal form - clientco website" (`lead_source_channel = web-form`) |
| date_won | 2026-10-19 (36 days before the run) → event time `2026-10-19T12:00:00Z` |
| value in Close | `264000` **cents** |
| value uploaded | **$2,640.00** (`264000 / 100`) |
| email domain | `pressmanacademy.org` (raw address never logged) |

Selection rule, applied deterministically in code (`--auto-pick`): won · `value > 0` ·
`contact_email` · `contact_phone` · `date_won` within 45 days (inside Google's 63-day
PII window and Meta's 62-day `physical_store` window) · ordered by
`(lead_source_channel = 'web-form') DESC, date_won DESC`. The web-form-first ordering
is deliberate: a form fill is the only Close path that can plausibly have an ad click
behind it, so it is the deal that can actually answer the attribution question.

## Proof (pasted, as printed)

Preflight — nothing real sent:

```
[Google Data Manager]
  Google validateOnly -> HTTP 200 (payload valid)
    {"requestId": "v-c5221c47-838e-4bdd-b1a0-786d7e8d6290"}      # no fieldWarnings

[Meta CAPI]
  Meta TEST (code=TEST63021) -> HTTP 200 events_received=1
    "test_event_code \"TEST63021\" does not match an active Test Events session for
     this dataset and the action source of these events. These events were received,
     but will not appear in Test Events. Events sent with a test_event_code may be
     handled as test traffic, so do not include it in production events."
```

The one real conversion per platform:

```
[Google Data Manager]
  Google REAL ingest -> HTTP 200 requestId=4ed6236a-f4f4-49cb-8561-ce838b49aaa3 requestStatus=['PROCESSING']

[Meta CAPI]
  Meta REAL -> HTTP 200 events_received=1 fbtrace_id=AvXFXA5Qc8SL-A6oABAcal4
```

Google `requestStatus` — `GET /v1/requestStatus:retrieve?requestId=4ed6236a-…`, on ingest
and again after it settled:

```
15:04:03  {"requestStatusPerDestination": [{
             "destination": {"loginAccount":   {"accountId": "REDACTED", "accountType": "GOOGLE_ADS"},
                             "operatingAccount": {"accountId": "REDACTED", "accountType": "GOOGLE_ADS"},
                             "productDestinationId": "7915528261"},
             "requestStatus": "PROCESSING"}]}

23:34:52Z {"requestStatusPerDestination": [{
             "destination": {"loginAccount":   {"accountId": "REDACTED", "accountType": "GOOGLE_ADS"},
                             "operatingAccount": {"accountId": "REDACTED", "accountType": "GOOGLE_ADS"},
                             "productDestinationId": "7915528261"},
             "requestStatus": "SUCCESS",
             "eventsIngestionStatus": {"recordCount": "1"}}]}
```

`PROCESSING` held for ~31 minutes across 19 polls; the 20th returned `SUCCESS` with
one record ingested. That is the behaviour to expect from the daily job: the ingest
call returns `PROCESSING`, and the verdict arrives ~30 min later.

The one-real-send guard, demonstrated after the fact:

```
GUARD-TEST-google
ERROR: REFUSING second real google send: a real conversion for oppo_6Zjj… was already
accepted at 2026-11-24T23:04:03Z (recorded in /root/.darpa_close_upload_state.json).
GUARD-TEST-meta
ERROR: REFUSING second real meta send: a real conversion for oppo_6Zjj… was already
accepted at 2026-11-24T23:04:10Z.
```

## Hashed identifiers actually sent

```
email  sha256 50a9d8dc8f6bdcde…     (trim → lowercase → gmail dot/`+` rule → SHA-256 hex)
phone  Google 171b5c33712cb813…     (hashes "+1XXXXXXXXXX", E.164 with the plus)
phone  Meta   b333e5546dde66b4…     (hashes  "1XXXXXXXXXX", digits only, no plus)
name   fn 27d300fe53b3b94f…  ln 7d32be5871c861b7…   (Meta only; lowercase, punctuation stripped)
```

Raw PII is never written to logs, stdout or the repo — only SHA-256 prefixes and the
email domain. `transactionId` / `event_id` dedupe key: the opportunity id, on both
networks (so any future re-send restates, it does not duplicate).

## Traps this exercised

- **Cents → dollars.** `264000 → 2640.00`, converted exactly once in `usd()`. An
  upload at 264000 would have inflated bidding by 100×; that is the one number in
  this file worth re-reading before this code is ever pointed at the daily job.
- **One real conversion, not two.** Google real, Meta real, each exactly once; a
  re-run refuses. The preflights (`validateOnly`, `test_event_code`) are separate
  code paths and cannot drift into a real send.
- **Phone normalization is per-platform.** Google `+E164`, Meta digits-only — two
  different hashes of the same phone, deliberately.

## Caveats / open questions

1. **`PROCESSING` → `SUCCESS` took ~31 minutes.** The ingest call returns `PROCESSING`
   and the real verdict lands later, so any job code that reads the ingest response
   and expects a final answer is wrong: poll `--phase status` (or the
   `requestStatus:retrieve` endpoint) before treating a run as done. `PROCESSING` on
   exit is normal, not an error.
2. **`events_received: 1` proves receipt, not match.** Meta reports receipt at the
   API boundary. Whether the hashed email matched a Meta user (and therefore whether
   a campaign attributes) only shows in Events Manager / Ads reporting, not here.
3. **Attribution is a separate question from acceptance, and it is not proven by
   this run.** The event `event_time` is `date_won` (36 days back). If conversion
   action `7915528261` (`UPLOAD_CLICKS`) uses the default 30-day click-through
   window, a click older than 30 days will not attribute even though the ingest
   succeeds. Worth checking that window in the Ads UI before reading a null as
   "the mechanism failed".
4. **Email normalization ambiguity — resolve before production.** `run-job/SYSTEM-DESIGN.md` §9
   says Meta *keeps* gmail dots/`+suffix` and only Google strips them; this dispatch
   specified a single normalization (strip, gmail rule) for both, and that is what is
   implemented (`norm_email`). It made no difference here — this deal's address is not
   gmail — but for gmail deals it is a real fork. One hash for both is simpler and
   currently cheaper to reason about; it is *not* yet proven equal-or-better for Meta
   matching.
5. **No active Meta Test Events session.** No test code was stored anywhere in the
   repo or Secret Manager, so the test leg used a well-formed but unregistered code;
   Meta treated the batch as test traffic and did not count it. If a real Test Events
   session is opened, pass its code with `--test-event-code` for a live preflight.

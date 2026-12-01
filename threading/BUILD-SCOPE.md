# Build scope — what we are actually building (locked)

## FINAL OUTPUT (point blank)
`darpa.thread_map` — the **tag**: every sold trip tagged to its web user (`user_pseudo_id` + `gclid` + `campaign`), in our database.

## We build exactly 3 things
1. **The capture tag** (`infra/gtm-capture/`) — fires on CF7 `wpcf7mailsent`, reads email + `client_id` (+ `fbclid`), hashes the email, POSTs the pair to a first-party endpoint.
2. **The capture endpoint** (`infra/thread-capture/`) — a tiny Cloud Run service writing `darpa.thread_capture` (`email_hash`, `client_id`, `fbclid`, `ts`).
3. **The job** (`run-job/`) — join `hash(close.email) = thread_capture.email_hash → user_pseudo_id`, pull `gclid`/campaign from GA4, write `darpa.thread_map`.

## Already done
- Email: `daily_clientco` (99.7%) + `daily_close_*`.
- Web sessions: GA4 export (`user_pseudo_id` + `gclid` + `traffic_source`).
- Google Ads + Meta access (SA admin, pixel `REDACTED`).

## Blocked (honest)
- **clientco threading** — the checkout SPA discards query params + doesn't load our GTM. Needs `GTM-KCH3SPM` access or a clientco integration. Until then clientco = campaign-attribution only.

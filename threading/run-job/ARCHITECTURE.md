# darpa-threading — the job

**Identity resolution.** Writes `darpa.thread_map`: every sold trip tagged to its web user (`user_pseudo_id` + `gclid` + `campaign`).

## Flow
1. GTM capture tag fires on the CF7 form (`wpcf7mailsent`) → POSTs `email_hash` + `client_id` (+ `fbclid`) to the `thread-capture` endpoint → `darpa.thread_capture`.
2. The job joins `hash(close.email) = thread_capture.email_hash → user_pseudo_id`, pulls `gclid`/campaign from the GA4 export, writes `darpa.thread_map`.

## Sources
- **Close** — threaded (CF7 form on our site).
- **clientco** — blocked on the SPA; campaign-attribution only until `GTM-KCH3SPM` access or a clientco integration.

## Incremental
Daily: for each Close lead with no `thread_map` row → join → tag. Idempotent. Backfill in `../backfill/` (capture is forward-only).

## Files
`main.py`, `requirements.txt`, `Dockerfile`, `setup.md`.

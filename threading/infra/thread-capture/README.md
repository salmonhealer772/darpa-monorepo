# thread-capture — the first-party capture endpoint

A tiny Cloud Run service. Receives `POST {email_hash, client_id, fbclid, ts}` from the GTM capture tag and writes one row to `darpa.thread_capture`.

| column | type | meaning |
|---|---|---|
| `email_hash` | STRING | SHA-256(email), 64-char hex |
| `client_id` | STRING | GA4 client_id (`_ga` cookie → `user_pseudo_id`) |
| `fbclid` | STRING (nullable) | Meta click id |
| `ts` | TIMESTAMP | capture time |

## Status
Not built yet. This is the piece that makes identity resolution possible without the fragile GA4-user-property path.

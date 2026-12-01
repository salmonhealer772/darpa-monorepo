# GTM capture tag — the identity-resolution capture

Fires on the CF7 lead form (`wpcf7mailsent`, CF7's native event — no plugin), reads the **email** + GA4 **`client_id`** (+ `fbclid`), SHA-256-hashes the email, and **POSTs `{email_hash, client_id, fbclid, ts}` to the first-party `thread-capture` endpoint**.

This is the join key for identity resolution: it links the email to the web-session id at the moment of conversion, so the job can later join `hash(close.email) = email_hash → user_pseudo_id`.

## Why first-party (not GA4 user-properties)
We own the `thread_capture` table — no 36-char truncation, no consent-gating, no GTM4WP dependency. The only requirement is that the tag fires on the form and the endpoint receives the pair.

## Status
Not built yet. The old GA4-user-property capture was dropped (fragile); this first-party approach replaces it.

# Compliance — canonical hashing + consent spec

**Status: spec locked, with test vectors. This is the product — a wrong hash uploads 200 OK and matches zero people, silently.**

## The bridge hash (identity resolution — ONE rule)
`trim → lowercase → strip gmail/googlemail dots + everything after '+' → SHA-256 → lowercase hex (64 chars)`. Used identically by the capture tag and the job. We own the `thread_capture` table, so no truncation.

## The upload hash (campaign attribution — SEPARATE, Google and Meta differ)
Normalize → SHA-256 → **lowercase hex**. Google and Meta **differ** — you cannot share one hash for phone or gmail email. Produce two normalized strings per person.

| field | Google | Meta |
|---|---|---|
| email | lowercase, trim all whitespace; **gmail/googlemail: strip dots + `+`** | lowercase, trim only (keep dots/`+`) |
| phone | **E.164 with `+`** | digits only, strip leading zeros, **no `+`** |
| name | lowercase, drop prefixes/suffixes, keep punctuation | lowercase, strip punctuation |

Example: `redacted@example.com` → Google `redacted@example.com`, Meta `redacted@example.com`. Different hashes.

## Test vectors (computed, matching Meta's docs bit-for-bit)
```
sha256("redacted@example.com") = 62a14e44f765419d10fea99367361a727c12365e2520f32218d505ed9aa0f62f
sha256("16505551212")          = e323ec626319ca94ee8bff2e4c87cf613be6ea19919ed1364124e16807ab3176
sha256("mary")                 = 6915771be1c5aa0c886870b6951b03d7eafc121fea0e80a5ea83beb7c449f4ec
```
`+165…1212` vs `165…1212` = same customer, different hashes = the silent 0-match. Ship these as CI fixtures; a refactor that breaks one fails the build.

## Never hash
`gclid`/`gbraid`/`wbraid`, `fbclid`, `fbc`, `fbp`, `client_ip_address`, `client_user_agent`, `region_code`, `postal_code`. (`external_id` = **"hashing recommended"**, not never-hash — the real rule is consistent format everywhere.)

## Consent (CCPA — recorded at collection, not at upload)
1. Stamp `consent` bool + `consent_ts` + notice version on the booking row at collection. Never infer, never back-fill.
2. Upload only rows where `consent = true` and no withdrawal.
3. Withdrawal = exclusion join at ETL.
4. Honor GPC/"Do Not Sell" for CA rows. SHA-256 is pseudonymization, NOT CCPA deidentification.

**Meta:** LDU flags `data_processing_options:['LDU']`, country `1`, state `1000`.

## Architectural note
Google now accepts **unhashed** and (as of 2026-11-16) **TEE-encrypted** data — so let Google own its normalization, and implement exactly **one** (Meta's rules). This deletes the gmail-dot/`+` bug class for Google.

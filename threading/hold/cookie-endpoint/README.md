# First-party cookie endpoint

**Status: deferred (GATE — do not build now)**

## What
A tiny service that sets the first-party cookie server-side.

## The finding — GATE it
- The client-side GTM cookie is probably enough for the core path. The server endpoint adds little.
- Only build if Safari click-id loss exceeds **~25–30%** — measure first (fire a `click_id_state` GA4 event with `has_gclid`/`has_fbclid`).
- **If** it trips, build a **Cloudflare Worker on the existing 4 zones** (NOT Cloud Run).
- It adds an unauthenticated public write surface (cache-poisoning failure mode) — not worth it speculatively.

## Status
Deferred. No build until the Safari-loss measurement justifies it.

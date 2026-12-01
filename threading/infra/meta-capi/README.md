# Meta Conversions API (CAPI)

**Status: GO, gated on one "Manage Pixel" POST test. Pixel + token already exist — reuse, do not create.**

## Already exists (verified 2026-11-24)
- **Pixel `REDACTED`** "clientco Pixel (NEW)", `is_consolidated_container: true`, last fired 2026-11-23. Reuse it.
- **Token `darpa-meta-token`** (Secret Manager `darpa-pipeline`, created 2026-11-18), in prod use by `darpa-meta-loader`.
- Ad account `act_REDACTED`, Graph API **v27.0** (introduced 2026-11-04).

The old plan's "create a dataset via Business Manager GUI" is **cancelled** — no GUI action needed.

## The one gate
Confirm the system user holds **"Manage Pixel"** (POST `/events`) on `REDACTED`. Ad-account access does **not** imply it, and it can't be settled by a GET (`assigned_users` edge unavailable). One authorized POST with `test_event_code` resolves it.

## Key facts
- **Window: 7 days** (`event_time`; 62 only for `action_source=physical_store`). Out-of-window rejects the WHOLE batch.
- **Phone (Meta):** digits only, strip leading zeros, **no** `+` (differs from Google's `+E164`).
- **`em` is the only high-value key today** — `fbclid` is captured nowhere (repo README confirms).
- Traps: cents-vs-dollars; `America/Los_Angeles` vs GMT-seconds timestamps.

## Send
`POST graph.facebook.com/v27.0/REDACTED/events` — hashed `em`/`ph`/`fn`/`ln` (+ `fbc`/`fbp` when present).

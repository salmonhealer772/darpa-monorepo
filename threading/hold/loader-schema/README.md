# Loader schema — click-id columns

**Status: deferred (only for the blocked bonus)**

## What
Add `gclid`/`fbclid`/`client_id` columns to `daily_close_*`.

## Why it's deferred
These columns exist solely for the **click-id-into-Close bonus**, which is **blocked** (see `close-lead-fields/`). The core email/phone path needs no schema change — `email`/`phone` are already in the tables.

## Note (correction)
The dq-monitor's `schema.drift` check **does not cover the close tables** (it checks only ga4/ads/meta/clientco), so adding columns would NOT fire a false drift. The earlier "must update the expected-schema list" premise was wrong. When this is unblocked, the edits are 3 columns in the loader's schema tuples (exact file/line map in `/srv/nov23/darpa/threading/infra-setup/loader-schema/FINDINGS.md`).

## Status
Deferred — unblocked only when `close-lead-fields/` is unblocked.

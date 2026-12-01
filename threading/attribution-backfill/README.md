# attribution-backfill/ — one-time historical offline-conversion backfill

Re-uploads the matchable history (every contactable booking/deal, priced OR imputed-priced)
that the daily `darpa-attribution-upload` job never sent.

- **Google**: hash-based enhanced conversions match back ~63 days; gclid-based import ~90 days. We have no gclid, so ~63–90 days is the ceiling.
- **Meta**: `event_time` hard limit 7 days; our `action_source` is `physical_store` (62-day offline allowance). Safe ~7 days, optimistic ~62 days.

Depends on dispatch-1 (margin imputation) so every tour type carries a value.

Companion dispatches: `/srv/nov27/threading-patchup/` (fix send + recheck) and `/srv/nov27/threading-backfill/dispatch-1-backfill.md`.

Not scheduled. Human-triggered, idempotent (dedupes against `darpa.upload_ledger`).

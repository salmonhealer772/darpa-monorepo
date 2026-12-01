# backfill/ — the backwards pass

One-time sweep: tag every historical Close lead that the daily job hasn't tagged yet.

**Important:** `darpa.thread_capture` only fills **going forward** (the capture tag must be live before pairs exist). So the backfill can only thread leads that arrive *after* the capture goes live. The join itself has no window (the GA4 export holds ~3 years), but there is no historical `thread_capture` data to join against for old leads.

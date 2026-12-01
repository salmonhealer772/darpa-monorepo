# Close lead fields (HOLD — blocked, and NOT the thread)

**Status: held. This is the BLOCKED "click-id into Close records" idea — a *different thing* from the actual thread.**

## What this is (and isn't)
- **NOT** the thread. The actual Close thread (email + session id) is described in `run-job/ARCHITECTURE.md` and works without form access.
- **This** is the *click-id precision* idea: put `gclid`/`fbclid`/`client_id` onto the Close lead record via hidden fields, for click-level precision + internal join.

## Why it's held
The forms are WordPress + Contact Form 7; Close's Forms API is read-only; we hold no wp-admin/FTP/SSH. So we can't add the hidden fields.

## Note
- We CAN add the 3 custom fields via the Close API (`POST /custom_field/lead/`, `{"name":"gclid","type":"text"}`) — GO.
- We CAN'T populate them (no form access) — BLOCKED.
- 587/587 custom values are name-keyed (write by id, read by name).

Revisit only if/when we get form access or a different capture path.

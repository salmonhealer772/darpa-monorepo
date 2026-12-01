# test-the-mechanism

**CONCLUDED 2026-11-24:** we tested the thread/capture approach, found it fragile (GTM4WP missing, consent-gating, 36-char truncation, thin yield), and simplified to **email upload only** — see `run-job/SYSTEM-DESIGN.md`. This folder is the record of that test.

---


**The one question this folder answers — and the ONLY question:**

> *Does our plan, as stated in `run-job/SYSTEM-DESIGN.md`, actually let us link a sold trip to web data?*

Not "does the infra work" (it does — verified). Not "does the schema look right" (it does). Just: **if we run the plan on real data, does a real sale actually stitch to a real web session?**

## Why this comes before `run-job/`

The whole value of DARPA threading is the link between a booking and the web session/ad that drove it. That link is a **chain of unproven assumptions**:

1. The GTM tag fires + captures `email` + `client_id`
2. The CF7 form actually creates a Close lead
3. The hashed email lands in GA4 as a user property *(designed, NOT implemented yet)*
4. `hash(contact_email)` joins to a real `user_pseudo_id` with a `gclid`/`campaign`
5. Uploading that lead attributes in Google/Meta

If any link fails, the job runs green every day and produces **zero attribution** — the silent "measurement system vs no-op" trap. So we test the chain with real data **before** writing `main.py`.

## The plan (mirrors `run-job/SYSTEM-DESIGN.md` exactly)

### Phase 1 — Close thread (the critical chain)

**T1 · Capture** *(prereq: implement the GA4 user property)*
The published tag (v52) only pushes to `dataLayer`; it does not set the hashed email as a GA4 user property. Add that (a GA4 event tag forwarding `tc_email_sha256`, or `gtag('set','user_properties',…)`), then submit one real CF7 form and confirm the `user_properties.hashed_email` lands in the GA4 export.

**T2 · Lead → Close**
After the same form submit, confirm a Close lead/opportunity was created/updated with that email — proving the CF7→Close hop actually carries the email.

**T3 · The join (the make-or-break)**
Query BigQuery: `hash(contact_email) = user_properties.hashed_email` → get `user_pseudo_id` → read `gclid` + `campaign` from that session's first event.
- **PASS** = non-null `gclid` + campaign (a real ad-driven session).
- **FAIL** = no match → the mechanism is a no-op; stop and rework capture.

**T4 · Upload**
Upload that one lead (hashed email + value + timestamp) to Google Data Manager (`validateOnly` → real) and Meta CAPI (`test_event_code` → real). Confirm accepted (requestStatus SUCCESS / events_received).

### Phase 2 — clientco upload (the long way)

**T5 · Value extrapolation**
For a real clientco booking, look up `price_per_person` for its `activity_id` (clientco price API) → `value = passenger_count × price` → confirm the number is sensible.

**T6 · clientco upload**
Upload that one booking (hashed email + extrapolated value) → confirm Google/Meta accept it.

## Pass / fail

- **PASS** = at least one real lead stitches to a web session with a non-null `gclid`/campaign (T3), AND one upload attributes (T4/T6).
- **FAIL** = zero matches → do **not** build the job; rework the capture first.

## Dispatches

Draft prompts live in `/srv/nov23/identity-resolution/test-the-mechanism/phase-1/dispatches/` (Phase 1 only). They are **drafted, not sent.**

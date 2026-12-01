# Close.com REST API — what it can give DARPA (capability inventory)

**Status:** read-only research. No code, schema, credential or cloud resource was touched.
**Written:** 2026-11-29
**Question answered:** what *else* can the Close.com API provide, beyond the leads + opportunities we
already stream, and what is each thing worth to the attribution / budget-optimisation model.

## How this was produced (and how to re-check it)

| Source | What it gave |
|---|---|
| `https://developer.close.com/api/llms.txt` | The full page index — every resource and every endpoint. |
| `https://developer.close.com/openapi.json` (OpenAPI 3.1) | Machine-readable truth for object shapes: **163 paths, 1,321 schemas**. Field lists below marked "schema" come from here. |
| `/api/resources/advanced-filtering-fields.md` | Close's own auto-generated index of every **filterable** field per object type (357 on `lead`, 70 on `activity.call`, 21 on `sequence_subscription`, …). Used to name fields where the published response schema is empty. |
| Per-endpoint pages under `/api/resources/…` | Endpoint paths, query parameters, enums, examples. |
| `/opt/darpa/darpa-monorepo/loaders/close/README.md` | The current loader's actual columns — the ✅/⚠️/❌ marks are against *that*, not against a guess. |

**Honest limitation:** Close's public reference leaves the **response body undocumented for a handful
of objects** — tasks, users, sequences, comments, webhooks, smart views, custom objects all render as
"Empty response body" in the OpenAPI spec. For those, fields are named here only where Close documents
them elsewhere (filter index, endpoint prose, examples). Anything not documented is called out rather
than invented; those objects need a one-shot authenticated `GET` to nail the final field list.

## What DARPA streams today (the baseline these tables are marked against)

The hourly `darpa-close-loader` (Cloud Run job, `us-west1`, project `darpa-pipeline`) issues exactly:

- `GET /api/v1/lead/` → `darpa.daily_close_lead` (17 columns)
- `GET /api/v1/opportunity/` → `darpa.daily_close_opportunity` (22 columns)
- `GET /api/v1/custom_field/…` (read-only, to resolve custom-field IDs → names)

So: **two objects, a subset of their fields, nothing else.** No contacts as first-class rows, no
activities of any kind, no tasks, no events, no sequences, no users, no stage history.

**Legend**

| Mark | Meaning |
|---|---|
| ✅ STREAMED | Already a column in BigQuery. |
| ⚠️ PARTIAL | Present but degraded — nested in a JSON blob, or only half the pair (`status_label` without `status_id`). |
| ❌ NOT STREAMED | Available from the API, absent from the warehouse. |

---

## 1. API mechanics that decide what a loader can do

| Capability | Documented detail | Why it matters to DARPA | In use? |
|---|---|---|---|
| Auth | HTTP Basic: API key as username, empty password. OAuth 2.0 apps also supported (`Bearer`). Everything is scoped to one organization. | The loader already uses the API key from Secret Manager; nothing new needed per object. | ✅ |
| Offset pagination | `_skip` / `_limit` (default 100) + `has_more`. **"The maximum is 35,000 for some organizations"** (`/activity/`), and the ceiling varies per resource. | A full activity refresh will hit that wall. Backfilling activities needs date-window paging, not `_skip`. | ⚠️ fine for leads/opps |
| Deep-pagination workaround | Walk `date_created__gte/__lte` (or `activity_at__gte/__lte`) windows. | The correct pattern for a historical activity/status-change backfill. | ❌ |
| Cursor pagination | Advanced Filtering (`cursor`), Events (`_cursor`). | Only incremental mechanism Close offers per-object. | ❌ |
| `_fields` projection | Comma-separated; `custom` / `custom.FIELD_ID` for custom fields; `_fields=_all` also returns optional fields (`primary_email`, `primary_phone`, `contact_ids`). | Pull a wider object without new endpoints — and see how much we currently drop. | ⚠️ default payload only |
| `_params` body filters | Parameters may be sent as JSON in the request body under `_params` with `x-http-method-override: GET`, to dodge the 2,000-char URL limit. | Enables `_fields` + long ID lists in one call. | ❌ |
| Rate limits | Per **endpoint group** *and* per API key; the org limit is currently **3× a key's** limit. `RateLimit: limit=…, remaining=…, reset=…` header; 429 + `retry-after`, and Close recommends the `rate_reset` value. | Each new object type is a separate budget — streaming activities does not starve leads. | ✅ backoff exists |
| Server-side aggregation | `/opportunity/` supports `_group_by` (`date_won__week/month/quarter/year`, `user_id`) and returns per-group aggregate values (won / lost / active / annualized). `/lead/` exposes ~40 such aggregate fields as filters. | Lets DARPA get won-revenue-by-month-by-rep straight from the API, with no warehouse at all — a fast cross-check on any loader. | ❌ |
| Global change feed | `GET /event/` — every mutation, **30 days only**, cursor-paginated. | The only cross-object incremental signal; must be consumed continuously or it is lost. | ❌ |
| Campaign identifiers | **No `utm_*`, `gclid`, `fbclid`, ad id or campaign id on any object** (verified across lead, contact, opportunity, activity, form submission). | The attribution ceiling is structural. See §17. | — |

---

## 2. Leads — the account record (`/lead/`) · 29 schema fields

The company/organisation: parent of contacts, opportunities, activities, tasks. Loader persists
**8 of the 29** (`id`, `name`, `display_name`, `status_label`, `addresses`, `primary_email`,
`primary_phone`, `contacts`) plus values from 7 named custom fields.

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `id` | Stable account key — the join spine for every child object. | ✅ `lead_id` |
| `name` | Company/organisation as typed by the rep ("Westmont College"). The human label on a group/team/school deal. | ✅ `lead_name` |
| `display_name` | `name`, else first contact's name/email/phone. | ⚠️ folded into `lead_name` |
| `status_label` | Lead lifecycle stage ("Potential", "Qualified", "Bad Fit") — the denominator of conversion-rate-by-channel. | ✅ |
| `status_id` | The stage's id — needed to join status history and lead statuses. | ⚠️ label only |
| `addresses[]` | Street/city/state/zip/country, labelled business/mailing/other. Geo attribution (county, drive-time targeting). | ⚠️ one flattened string |
| `primary_email` / `primary_phone` | First contact's email / phone — the identity bridge to clientco bookings. | ✅ |
| `contacts[]` | All people on the lead (inline, deprecated but still returned). | ⚠️ opaque `contacts_json` |
| `contact_ids` / `contacts_summary` | Contact ids in order; "Bruce Wayne +2" style. Cheap people-per-deal count. | ❌ |
| `date_created` | **When the lead entered Close** — *the* cost-side timestamp: the ad spend that bought this lead is the spend just before it. | ❌ |
| `date_updated` | Last touch on the record — incremental-sync watermark. | ❌ |
| `created_by` / `created_by_name` | Which rep (or import) created it. Territory/ramp analysis. | ❌ |
| `updated_by` / `updated_by_name` | Last rep to touch it. | ❌ |
| `description` | Free-text account notes — occasional campaign hints ("spring school flyer"). | ❌ |
| `url` / `html_url` | Company site; deep link into Close for humans. | ❌ |
| `organization_id` | Owning Close org — key hygiene if a second org ever appears. | ❌ |
| `localtime` | Local time at the lead's address — contact-time-window analysis. | ❌ |
| `primary_address_full` / `primary_address_summary` | One-line and short ("City, State") renders. | ❌ |
| `integration_links` | Org-defined deep links (e.g. into clientco) rendered with this lead's data. | ❌ |
| `tasks` / `opportunities` | Inline children (tasks = incomplete only; opportunities deprecated inline). | ❌ |
| `custom.FIELD_ID` | **The lead custom fields.** `lead_source`, `trip_start_date`, `trip_end_date`, `budget`, `group_size`, `county`, `activity_category` all live here. | ✅ 7 named |

> Attribution-relevant filter fields Close documents on the lead (not in the object, but queryable):
> `first_created_source` (how the record was first created), `first_lead_status_change_date`,
> `first_opportunity_won_date_won`, `last_activity_date`, `time_to_first_email`, `time_to_first_call`,
> `time_to_first_meeting`, touch counters (`num_emails`, `num_calls`, `num_notes`,
> `num_completed_meetings`), and rollups of opportunity value by period and outcome
> (`total_one_time_won_opportunity_value`, …). Those aggregates are free analytics if we ever query
> the API directly instead of the warehouse.

---

## 3. Opportunities — the deal (`/opportunity/`) · 41 schema fields

The money table. Loader persists **14 fields** (`id`, `lead_id`, `lead_name`, `contact_id`,
`contact_name`, `value`, `value_currency`, `value_period`, `expected_value`, `confidence`,
`status_type`, `status_label`, `date_won`, `date_lost`) plus contact email/phone derived from the
contact record and the lead's source/trip custom fields.

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `id` | Deal key. | ✅ `opportunity_id` |
| `lead_id` / `lead_name` | The account the deal belongs to. | ✅ |
| `contact_id` / `contact_name` | The person on the deal — identity join to clientco and GA4. | ✅ |
| `value` (integer, **cents**) | Deal amount. Revenue, attributable per channel via `lead_source_channel`. | ✅ |
| `value_currency` / `value_period` | USD; `one_time` / `monthly` / `annual`. Never sum across periods. | ✅ |
| `value_formatted` | "$6,362.60" — display only. | ❌ |
| `annualized_value` | `value` normalised to a year. Comparable revenue across one-off trips and retainers. | ❌ |
| `expected_value` / `annualized_expected_value` | `value × confidence` — the **forecast** number: what the pipeline is worth per channel before it closes. | ✅ / ❌ |
| `confidence` (0–100) | Rep's win probability. Calibration: does Google-sourced pipeline close at the stated rate? | ✅ |
| `status_type` | `active` / `won` / `lost` — the pivot of every revenue query. | ✅ |
| `status_label` / `status_display_name` | Stage name ("Quote Sent", "Booked in clientco"). | ✅ label only |
| `status_id` | Stable stage id — join key to the status dimension and stage history. | ❌ |
| `pipeline_id` / `pipeline_name` | Which pipeline. **Without it we cannot separate clientco revenue from Adventure Co.** | ❌ |
| `date_created` | When the deal was opened — lead→deal lag; the date to align spend against. | ❌ |
| `date_updated` | Sync watermark. | ❌ |
| `date_won` | Close date (actual, or expected while active) — **revenue timing** for ROI/payback. | ✅ |
| `date_lost` | Loss date — loss rate and time-to-loss per channel. | ✅ |
| `user_id` / `user_name` | **The rep who owns the deal** — revenue per rep, cost per rep, which rep closes which channel. | ❌ |
| `created_by` / `created_by_name` | Who created it (may differ from owner). | ❌ |
| `updated_by` / `updated_by_name` | Last editor. | ❌ |
| `note` / `note_html` | Free-text deal note — sometimes the real attribution story ("school found us via the spring IG ad"). | ❌ |
| `is_stalled` / `stall_status` / `suggested_action` | Close's own "this deal is dying" flag plus an AI next step. Leading indicator of leakage by source. | ❌ |
| `attachments[]` | Proposals / signed contracts (URL, filename, size, content type). | ❌ |
| `organization_id` | Owning org. | ❌ |

> **Free pre-aggregation:** `/opportunity/?_group_by=date_won__month` returns per-month groups with
> totals, and `_order_by` accepts `value`, `annualized_value`, `annualized_expected_value`,
> `confidence`, `date_won`, `user_name`. Won-revenue by month by rep is a single API call — useful as
> an independent check on whatever we build in BigQuery.

---

## 4. Contacts — the people (`/contact/`) · 18 schema fields

One contact belongs to exactly one lead; a lead has many. Contacts are the **identity layer** — the
only place a real email/E.164 phone exists that can be matched to a clientco booking or a GA4 user.

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `id` | Contact key. | ⚠️ inside JSON only |
| `name` / `display_name` | Person's name; falls back to email/phone/"Unnamed". | ⚠️ inside JSON |
| `emails[]` (`email`, `is_unsubscribed`, `type`) | **All** addresses with office/home labels and unsubscribe state. Multi-email is the difference between matching ~60% and ~90% of clientco bookings. | ⚠️ first only → `primary_email` |
| `phones[]` (`phone` E.164, `type`, `country`, `phone_formatted`) | All numbers in E.164 — normalises cleanly against clientco's `mobile`. | ⚠️ first only → `primary_phone` |
| `title` | Job title ("Activities Director", "Head of Year 9") — tells you *who* buys school/team trips. | ⚠️ inside JSON |
| `lead_id` | Owning lead. | ⚠️ |
| `timezone` / `timezone_source` | IANA tz, manual or inferred. Contact-time optimisation. | ❌ |
| `urls[]` | LinkedIn / school-site links. | ❌ |
| `date_created` / `date_updated` | When the person was added / last touched. Second-touch identity: the teacher who joins later still maps back to the ad-clicked parent. | ❌ |
| `created_by` / `updated_by` (+ `_name`) | Which rep owns the relationship. | ❌ |
| `integration_links` | Org-defined deep links. | ❌ |
| `custom.FIELD_ID` | Whatever we store on people (role, district, decision-maker flag). | ❌ (schema unknown — §9) |

> **Verdict:** contact data is in the warehouse only as an opaque `contacts_json` blob. Every "find
> the booking for this email" query fans out over JSON — no index, no dedupe, no second email.

---

## 5. Activities — everything that happened (`/activity/` + per-type endpoints)

The interaction history: calls, emails, threads, SMS, WhatsApp, notes, meetings, form submissions and
every status change. This is the only source of **effort** and **velocity** data — touches per closed
deal, days per stage, first-response time — the denominators that separate "the ads worked" from
"the sales team worked".

Shared fields on every type: `id`, `_type`, `lead_id`, `contact_id`, `user_id` / `users`,
`activity_at`, `date_created`, `date_updated`, `created_by`, `updated_by`, `organization_id`,
`source`. **None of it is streamed.**

### 5.1 Calls (`/activity/call/`) — 23 schema fields, 70 filterable

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `status`, `outcome_id`, `disposition` | Answered / missed / voicemail, plus a structured outcome ("Qualified", "Demo booked"). The first real signal of *lead quality* per channel. | ❌ |
| `direction` | Inbound vs outbound. Inbound-call leads behave nothing like form leads. | ❌ |
| `duration`, `talk_time`, `user_talk_time`, `user_talk_time_ratio` | How long, how much was actually said, and by whom — conversation quality, not just volume. | ❌ |
| `is_missed`, `has_voicemail`, `voicemail_duration`, `transferred`, `transferred_to_user` | Operational losses: how many good leads never got answered. | ❌ |
| `recording_url`, `voicemail_url`, `recording_transcript`, `recording_summary` | Audio and (where AI is on) a transcript — the literal words of the sale. | ❌ |
| `remote_phone` / `local_phone` | Numbers in E.164 → another identity join key; `local_phone` identifies which tracking line rang. | ❌ |
| `sequence_id` / `sequence_subscription_id`, `dialer_id` | Which automation or dialer produced the call. | ❌ |
| `playbook_id`, `agent_config_id` | Which script / AI agent ran the call. | ❌ |

### 5.2 Emails (`/activity/email/`) — 55 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `date_sent`, `status`, `direction`, `date_scheduled` | Sent/received, draft/scheduled/sent. First-response time and outbound cadence. | ❌ |
| `has_reply`, `in_reply_to_id`, `thread_id` | Whether the prospect replied — the honest engagement metric when open tracking is unreliable. | ❌ |
| `opens[]` (`opened_at`, `opened_by`, `ip_address`), `opens_summary` | Per-open tracking. Interest signal; lets you discount Apple-privacy-inflated opens. | ❌ |
| `subject`, `body_preview`, `body_text` / `body_html` | Content — offer/message testing by source. | ❌ |
| `to` / `cc` / `bcc` / `sender` / `send_as_id` | Recipients and sender identity — confirms the contact was actually reached. | ❌ |
| `template_id` / `template_name`, `bulk_email_action_id` | Which template or bulk send produced it. | ❌ |
| `sequence_id`, `followup_sequence_id`, `followup_sequence_delay` | Nurture provenance. | ❌ |
| `attachments[]` | Proposals sent. | ❌ |
| `send_attempts[]`, `error_message` | Deliverability problems that quietly lose real leads. | ❌ |

### 5.3 Email threads (`/activity/email_thread/`) — 22 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `n_emails`, `latest_normalized_subject`, `activity_at` | Conversation length and recency — thread depth is a decent buying-intent proxy. | ❌ |
| `participants[]`, `latest_emails[]` | Addresses involved (multi-stakeholder deals). | ❌ |
| `summary` (AI), `importance` | Close's AI summary and importance flag — cheap triage signal. | ❌ |

### 5.4 Notes (`/activity/note/`) — 27 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `note`, `note_html`, `title` | Human-written context — **frequently the only place the real attribution story lives** ("referred by Hotel clientco", "saw the Instagram reel"). | ❌ |
| `pinned`, `pinned_at`, `note_mentions` | Importance, and who was tagged. | ❌ |

### 5.5 SMS (`/activity/sms/`) — 38 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `direction`, `status`, `date_sent`, `text` | Two-way texting — often the actual closing channel for school/team trips. | ❌ |
| `remote_phone` / `local_phone` (+ `*_country_iso`) | E.164 numbers → identity join key. | ❌ |
| `cost` | Per-message cost — real marketing cost, usually forgotten in CAC. | ❌ |
| `sequence_id`, `template_id`, `error_message` | Automation provenance and failures. | ❌ |

### 5.6 WhatsApp (`/activity/whatsapp_message/`) — 32 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `direction`, `text`, `message_markdown`, `attachments[]` | Content and media of the conversation. | ❌ |
| `remote_phone`, `external_whatsapp_message_id`, `sequence_id` | Identity and automation provenance. | ❌ |

### 5.7 Meetings (`/activity/meeting/`) — 53 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `starts_at`, `ends_at`, `duration`, `actual_duration` | Scheduled vs actual time — quote-call effort per deal. | ❌ |
| `attendees[]`, `conference_links[]`, `location`, `is_recurring` | Who joined, how (Zoom/Meet), recurring or one-off. | ❌ |
| `status` (`upcoming`/`completed`/`canceled`/`declined-by-lead`/…), `outcome_id`, `outcome_reason`, `outcome_autofill_confidence` | Structured result, sometimes AI-filled. The conversion step per channel. | ❌ |
| `summary` (AI), `note`, `user_note`, `transcripts`, `talk_time` | What was discussed — the qualitative "why did they buy". | ❌ |
| `playbook_id`, `provider_calendar_*`, `calendar_event_link` | Which sales script ran; which calendar it came from. | ❌ |
| `attached_call_ids` | Links meeting to call recording. | ❌ |

### 5.8 Form submissions (`/activity/form_submission/`) — the closest thing to a campaign field

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `source_url` / `source_url_normalized` | The page the form was submitted from. **If our embedded form preserves the query string, this is where a `utm_*`/`gclid` could survive** — the single highest-leverage thing to check on the live org. | ❌ |
| `values` / `values_by_name` | Full submitted field map, keyed by field id *and* human name — includes any hidden fields the form captured. | ❌ |
| `form_id`, `form_configuration_id`, `form_name` | Which form converted (CTB RFP vs school enquiry vs newsletter). Different forms = different intent. | ❌ |
| `origin`, `ip_address` | Where the form ran; submitter IP (geo, bot filtering). | ❌ |
| `activity_at`, `lead_id`, `contact_id` | When, and whom — the conversion event itself. | ❌ |

### 5.9 Lead status changes (`/activity/lead_status_change/`) — 21 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `old_status_id` / `old_status_label`, `new_status_id` / `new_status_label`, `activity_at`, `user_id` | Full lifecycle history: Potential → Qualified → Bad Fit, with timestamps. Gives **time-in-stage** and a real funnel instead of today's single current label. | ❌ |

### 5.10 Opportunity status changes (`/activity/opportunity_status_change/`) — 34 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `old/new_status_id`, `old/new_status_label`, `old/new_status_type`, `old/new_pipeline_id`, `old/new_pipeline_name` | Every stage transition — **pipeline velocity by channel**, the metric that decides "buy more" vs "fix the funnel". | ❌ |
| `opportunity_value`, `opportunity_value_period`, `opportunity_confidence`, `opportunity_date_won` | The deal's numbers *at the moment of the change* — reconstructs value progression and forecast accuracy. | ❌ |
| `activity_at`, `user_id`, `opportunity_id` | When, who moved it, which deal. | ❌ |

### 5.11 Task completed (`/activity/task_completed/`) — 23 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `task_id`, `task_text`, `task_assigned_to`, `task_assigned_to_name`, `activity_at` | Which follow-up was actually done, by whom. Sales-SLA compliance. | ❌ |
| `sequence_id`, `sequence_name`, `sequence_subscription_id` | Whether automation or a human completed it. | ❌ |

### 5.12 Created (`/activity/created/`) — 17 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `source`, `import_id`, `activity_at` | **How the lead arrived** — hand-entered, imported list, API, form. Separates paid traffic from outbound prospecting in one field. | ❌ |

### 5.13 Lead merges (`/activity/lead_merge/`) — 21 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `source_lead_id`, `destination_lead_id`, `source_display_name`, `destination_display_name`, `merge_status`, `error_message` | Identity-resolution history. Merges are *the* reason two channels appear to own the same customer — without this you double-count a merged lead's two origin records. | ❌ |

### 5.14 Import updates (`/activity/import_update/`) — 17 schema fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `import_id`, `reverted`, `activity_at` | Which bulk import changed a lead, and whether it was rolled back. Data-quality forensics. | ❌ |

### 5.15 Custom activities (`/activity/custom_activity/`) — 26 schema fields + custom fields

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `custom_activity_type_id`, `status`, `pinned`, `mentions`, `comment_summary` | Whatever structured events the team invented ("Site visit", "Tasting booked"). Potentially the richest domain data in the org — schema must be read live (§9). | ❌ |

### 5.16 The generic list endpoint

`GET /activity/` returns **all** activity types in one stream, filterable by `lead_id`, `contact_id`,
`user_id`, `_type` / `_type__in`, `id__in`, and `date_created__gte/__lte` or
`activity_at__gte/__lte` (the latter requires `_order_by=-activity_at`). That makes it the cheapest
bulk backfill path — one endpoint, one pagination scheme, `_skip` capped at 35,000, so walk date
windows.

---

## 6. Tasks (`/task/`)

Action items assigned to a rep. `_type` has **14 documented subtypes** applicable to filtering
(`lead`, `outgoing_call`, `draft_email`, `draft_sms`, `incoming_email`,
`lead_suggestion_incoming_email`, `incoming_sms`, `incoming_whatsapp_message`, `missed_call`,
`voicemail`, `opportunity_due`, `answered_detached_call`, `email_followup`,
`opportunities_awaiting_action_notification`), plus `all`. Without a `_type` filter only `lead` tasks
are returned.

| Field | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| `_type` | What kind of work item (call, draft email, missed call…). Workload mix by channel. | ❌ |
| `text` | The task itself ("Call back re: Sept 24 team build"). | ❌ |
| `date` / `due_date` (deprecated), `is_complete`, `is_dateless` | Due date + completion → **follow-up SLA and backlog** — the operational reason good leads die. | ❌ |
| `assigned_to` | Rep workload balance. | ❌ |
| `lead_id`, `contact_id`, `object_id`, `object_type` | What it is about, and which call/email/opportunity spawned it. | ❌ |
| `view` (`inbox` / `future` / `archive`), `priority`, `is_new` | Position in the rep's queue. | ❌ |
| `date_created` / `date_updated` / `created_by` / `updated_by` | Audit trail. | ❌ |

> `format=ical` returns the same queue as an iCalendar feed — a zero-code way to test task volume.

---

## 7. Sequences (workflows) and subscriptions (`/sequence/`, `/sequence_subscription/`)

A sequence is an automated multi-step nurture (email → wait → call → …) that runs until the prospect
replies. A *subscription* is one contact's enrolment — the object that says whether someone is
mid-nurture, replied, finished or paused.

> **Documentation caveat:** the public reference lists every sequence endpoint (list/create/get/
> update/delete, list/create/get/update/delete subscriptions) but leaves the sequence body
> undocumented in the OpenAPI spec, so step-level fields (`step_type`, delays, template ids) must be
> confirmed against `GET /sequence/` on the live org. The subscription fields *are* documented.

| Field / object | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|
| Subscription `sequence_id`, `lead_id`, `contact_id`, `owner_id`, `start_date` | Who is in which nurture, and since when. | ❌ |
| Subscription `status` (`active`/`paused`/`finished`/`goal`/`error`) + `status_reason` (33 documented values: `reply-received`, `call-answered`, `meeting-booked`, `lead-status-changed`, `email-bounced`, `rate-limited`, …) | **Why** the sequence stopped — reply vs bounce vs manual pause. The difference between a live opportunity and a dead address. | ❌ |
| Subscription `steps_completed`, `last_processed_step`, `step_last_processed_at`, `time_to_goal`, `date_paused`, `run_once` | Nurture depth and speed — did the ad bring a fast closer or a 12-touch slow burn? | ❌ |
| Subscription history (`subscription_history`: `step_id`, `step_type`, `status`, `date_sent`, `email_id`, `subject`, `template_id`) | Step-by-step audit of what was sent when. Separates "the ad worked" from "the nurture worked". | ❌ |
| Activity `sequence_id` / `sequence_name` / `sequence_subscription_id` | Already on every email, call and SMS — activity-level provenance is free once activities are streamed. | ❌ |

---

## 8. Pipelines, statuses, labels (reference data — cheap, high value)

| Object | Key fields | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|---|
| Pipelines `/pipeline/` | `id`, `name`, `statuses[]` | Named stage groups (Sales vs clientco). **Without this we cannot separate CTB / group / school revenue from Adventure Co** — the segmentation the whole budget model rests on. | ❌ |
| Opportunity statuses `/opportunity_status/` | `id`, `label`, `type` (`active`/`won`/`lost`), `pipeline_id` | Canonical stage dimension — turns `status_label` strings into a stable, ordered funnel. | ❌ |
| Lead statuses `/lead_status/` | `id`, `label`, `color` | Lead lifecycle dimension. | ❌ |
| Standard object labels `/standard_object_label/` | display names for `lead`, `lead_status`, `contact`, `opportunity`, `opportunity_status` | The org may have renamed "Leads" to "Accounts" in the UI. Display only — **API field names never change**, so this prevents mistaking a rename for a new object. | ❌ |

---

## 9. Custom fields and custom objects — the extensibility layer

| Capability | Documented detail | Why it matters to DARPA | Streamed? |
|---|---|---|---|
| Custom field **schema** `GET /custom_field_schema/{object_type}/` | All regular + shared fields for an object type, in display order: `name`, `description`, `type`, `choices[]`, `accepts_multiple_values`, `editable_with_roles`, `referenced_custom_type_id`, `back_reference_is_visible`. Types: `text`, `number`, `date`, `datetime`, `choices`, `user`, `contact`, `custom_object`, `textarea`, `hidden`. Close recommends this endpoint for listing fields. | **How we discover every field we are silently not streaming** — including any campaign / UTM / referral-sub-source field the office has added, and how many custom fields exist in total. | ⚠️ loader resolves ids only |
| Per-object field endpoints | `/custom_field/lead/`, `/contact/`, `/opportunity/`, `/activity/`, `/custom_field/custom_object_type/`, `/custom_field/shared/` + `/shared/{id}/association/` | Manage definitions; shared fields attach to several objects at once. | ❌ |
| Values on records | `custom.FIELD_ID` on lead / contact / opportunity / custom activity; `_fields=custom` or `_fields=custom.X,custom.Y` | Values already ride along on objects we pull — we persist only 7 named ones. **Widening the existing loader is the cheapest data win available.** | ⚠️ 7 of N |
| Custom object types `/custom_object_type/` + instances `/custom_object/` | Arbitrary user-defined types with their own fields, attached to leads (`lead_id`, `custom_object_type_id`, `date_created`, …). Full CRUD. | Could hold quotes, itineraries, school terms, vehicles. Must be inspected live to know whether anything valuable lives there. | ❌ |
| Custom activity types | `custom_activity_type_id` on custom activities | Structured, repeatable events the team invented. | ❌ |
| Lead summaries (`lead_summary`) | AI-generated `text` per lead (`summary_type`, `status`) | A machine-written account summary — cheapest possible "what is this lead about" feature. | ❌ |

---

## 10. People and organisation (dimensions, not facts)

| Object | Key fields | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|---|
| Users `/user/` | `id`, `first_name` / `last_name` (documented via `_order_by`); plus `GET /user/me/` and availability statuses | **The rep dimension.** Every `user_id` on an opportunity, call, email or status change resolves here. Enables revenue-per-rep, cost-per-rep, "which rep closes which channel". *Response body not enumerated in the public reference — confirm live.* | ❌ |
| Groups `/group/` | `id`, `name`, `members[]` | Sales pods (CTB team vs schools team) — team rollups without inventing a mapping. | ❌ |
| Memberships `/membership/` | user ↔ org, role, pinned views, call-recording settings | Who is on the team now; handles leavers so historical revenue still resolves to a person. | ❌ |
| Roles `/role/` | `id`, name, permissions (incl. `view_all_leads`) | Gates what an API key can read — explains "why are some leads missing". | ❌ |
| Organizations `/organization/` | `name`, `currency`, `lead_statuses`, unsubscribe settings | Single org today; keeps keys unambiguous and fixes the currency assumption. | ❌ |

---

## 11. Reporting endpoints — pre-aggregated numbers (`/report/…`)

| Endpoint | What it returns | Why it matters | Streamed? |
|---|---|---|---|
| `POST /report/activity/` | Per-period (`overview`) or per-user (`comparison`) metrics over `datetime_range` or `relative_range`, optionally filtered by a saved search or user list; JSON or CSV. Metrics come from `GET /report/activity/metrics/` (the reference lists the endpoint but not the metric ids — read them live). | A ready-made **sales-activity fact table** (calls, emails, SMS, meetings, won/lost value by rep and period). Cheap to land daily and instantly comparable to spend, and a free cross-check on any activity loader we build. | ❌ |
| `POST /report/funnel/opportunity/stages/` and `…/totals/` | Opportunity funnel: counts and totals per stage for a range | Stage-by-stage drop-off, already computed. Compare funnel shape per channel. | ❌ |
| `GET /report/custom/{org_id}/` | Arbitrary Explorer graph: `x`, `y` (numeric only, e.g. `opportunity.value`, `call.duration`, `lead.custom.MRR`), `group_by`, `interval`, `transform_y` (`sum`/`avg`/`min`/`max`), `start`, `end`, optional `query`. Field list at `GET /report/custom/fields/`. | Ad-hoc analytics with no warehouse: revenue by lead-source custom field by month, call length by rep. Ideal for validating a hypothesis *before* building ETL. | ❌ |
| `GET /report/sent_emails/{org_id}/` | Sent-email counts by user/period | Rep outbound effort — the honest cost side of a channel. | ❌ |
| `GET /report/statuses/lead/{org_id}/`, `…/opportunity/{org_id}/` | Status distributions over time | Pipeline composition trend, without reconstructing it from activities. | ❌ |

---

## 12. Event log and webhooks — the change feed

| Capability | Documented detail | Why it matters | Streamed? |
|---|---|---|---|
| `GET /event/` | Every mutation for the last **30 days**: `object_type` (`lead`, `opportunity`, `activity.email`, `status_change.opportunity`, `task.lead`, …), `action` (`created`/`updated`/`deleted`/`merged`/`sent`/`completed`/`paused`/…), `object_id`, `lead_id`, `user_id`, `changed_fields[]`, `data` (the object), `previous_data` (old values), `request_id`, `api_key_id`, `meta` (bulk action id, merge source/destination, request path). Cursor pagination. **41 object types × 15 actions = 132 documented combinations.** | **The only near-real-time, cross-object feed.** Enables incremental sync instead of hourly full refreshes, real delete detection (our MERGE never sees deletes), and *what changed* — e.g. a deal value edited down after the fact. `previous_data` is an audit trail we otherwise cannot reconstruct. 30-day window ⇒ must be consumed continuously, never backfilled. | ❌ |
| Webhooks `/webhook/` | Subscriptions filtered by object type + action (plus JSON event filters for advanced matching); POSTs the same event payload; endpoint must answer 2xx **within 15 seconds**; failures retried with exponential backoff. | Push instead of polling — removes hourly latency from revenue reporting and closes the 30-day-window risk. | ❌ |
| Caveat | For non-admin API keys, `data` / `previous_data` are only returned for events **under one hour old**. | An admin key (or a webhook consumer) is required for full audit history. | — |

---

## 13. Advanced filtering (`POST /data/search/`)

Close's own search engine, exposed: a structured JSON query (`and`/`or`, `field_condition`,
`has_related`, object-type scoping), returning any objects with `_fields` projection, sorted, 100 per
page, **cursor-paginated** so it does not suffer the `_skip` ceiling.

| Why it matters to DARPA | Streamed? |
|---|---|
| The supported way to pull *exactly* the subset you need — e.g. every opportunity with `status_type=won` and a value above $5k, returning only `id,value,date_won,pipeline_name` — without paging the whole table. It is also the query language behind Smart Views and bulk actions, so it is the one filter definition worth learning. | ❌ |

---

## 14. Exports, bulk actions, smart views (bulk paths around the 35k cap)

| Capability | Documented detail | Why it matters | Streamed? |
|---|---|---|---|
| Exports `/export/` | Async CSV/JSON export of **leads** (`/export/lead/`) or **opportunities** (`/export/opportunity/`) selected by search query, with an explicit `fields[]` list, `format`, `date_format`, plus `status`, `n_docs`, `download_url`; poll until `status=done`. | The documented escape hatch for deep pagination — and the way to export *every* field (all custom fields included) for a full historical reload without paging. | ❌ |
| Bulk actions `/bulk_action/…` | Bulk email / edit / delete / sequence-subscribe over a filtered lead set (`s_query`); pausable, resumable until 7 days after pausing; sub-resources for bulk sequence subscriptions and bulk SMS. | Write-side (we are read-only), but bulk sequence-subscription lists reveal who is enrolled in nurture at scale. | ❌ |
| Smart Views `/saved_search/` | Saved lead/contact queries, private or org-shared (`name`, `is_shared`, `user_id`); usable as the `query` filter on reports and bulk actions. | Encodes the team's own definitions of "hot lead" / "school pipeline" — reusable segments instead of re-derived filters. | ❌ |

---

## 15. Telephony and communication infrastructure (context, not facts)

| Object | Key fields | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|---|
| Phone numbers `/phone_number/` | number, type (`internal`/`external`/`virtual`), group flag, participants, labels | Which lines exist and who owns them. Needed to interpret `local_phone` on calls/SMS; **inbound tracking numbers are how phone leads get attributed at all**. | ❌ |
| Blocked numbers `/blocked_phone_number/` | blocked numbers, org-wide anonymous-call settings | Suppression/compliance. | ❌ |
| Dialers `/dialer/` | `type` (power/predictive), source type + value, session users | Outbound call campaigns — effort bursts by list. | ❌ |
| Connected accounts `/connected_account/` | `_type` (google / microsoft / custom_email / zoom / calendly), synced calendars | Which mailboxes and calendars feed Close. Explains gaps: an unconnected rep's email never appears as an activity. | ❌ |
| Send As `/send_as/` | user → delegated sender | Whose name an email went out under — matters when attributing replies. | ❌ |
| Scheduling links `/scheduling_link/` | `name`, `url`, `source` (manual / third-party / calendly), `duration_in_minutes` | Which booking links are in circulation — a conversion-path fact. | ❌ |
| Outcomes `/outcome/` | `id`, `name`, `description`, `applies_to`, `type` | The canonical call/meeting result vocabulary — required to read `outcome_id`, and to count "qualified conversations" per channel. | ❌ |
| Playbooks `/playbook/` | `name`, `description`, summary guidance, linked custom fields and outcomes, archive state | Which sales script was in use — experiment/versioning of the sales motion. | ❌ |

---

## 16. Content, comments and files

| Object | Key fields | Plain-English meaning / DARPA value | Streamed? |
|---|---|---|---|
| Comments `/comment/`, `/comment_thread/` | thread → `object_type` / `object_id`, rich-text body, mentions, author, timestamps, `comment_count` | Internal discussion on a deal ("finance needs a deposit"). Where objections are recorded. | ❌ |
| Files `/files/upload/` + `attachments[]` on objects | `filename`, `content_type`, `size`, `url`, `thumbnail_url` (upload = signed S3 POST, must complete within 60 s) | Proposals/contracts actually sent. A signed attachment ≈ a stronger won signal than the status alone. | ❌ |
| Lead files `/lead/{id}/files/` | `LeadFile`: `name`, `size`, `content_type`, `checksum`, `download_url`, `is_pinned`, `last_activity_at` | The documents on an account — RFPs, itineraries, contracts. | ❌ |
| Email templates `/email_template/` | `name`, `subject`, `body` | What offers the team sends — content-level A/B analysis. | ❌ |
| SMS templates `/sms_template/` | `name`, `body` | Same for SMS. | ❌ |
| Unsubscribed emails `/unsubscribed_email/` | address, date | Suppression list **and an audience-health metric** — rising unsubscribes on a channel is a leading indicator of wasted spend. | ❌ |
| Forms `/form/` | `name`, `is_archived`, `field_definitions[]` (`formfld_…`, name, type, choices) — read-only | **Maps the `formfld_` keys in form-submission `values` to human field names**; without it, submission payloads stay opaque. | ❌ |
| Integration links `/integration_link/` | `name`, url template, object type | Admin convenience links; no analytical content. | ❌ |
| Field enrichment `/field_enrichment/` | AI-fills lead/contact custom fields from a prompt | Could auto-fill missing attribution fields, but it is a mutation, not a read. | ❌ |

---

## 17. What Close structurally cannot give us

Verified across lead, contact, opportunity, all 15 activity types, tasks and form submissions:
**no object carries `gclid`, `fbclid`, `utm_*`, campaign id, ad id, ad group id or click id.** The only
source field that exists is the lead custom field *"How did they hear about us/contact us?"* — a
coarse, frequently blank dropdown of channels.

Two consequences:

1. **Channel-level attribution is achievable today** (`Google`, `Search Engine`,
   `Facebook/Insta/…`, `Referral`, `Outbound`, `web-form`, `Repeat`, …).
2. **Campaign/ad-level attribution is not** — unless (a) the office starts recording the campaign in
   a Close field, or (b) our website forms start capturing and preserving UTMs, in which case
   `form_submission.source_url` / `values` is the only place it could surface. That is a live-payload
   check, not an assumption.

Also structurally limited: **event-log history stops at 30 days**, and the `_skip` ceilings mean any
table past ~35k rows must be walked by date windows or handed to the Export API.

---

## 18. Highest-value gaps, ranked

| # | Gap | Why it changes a decision |
|---|---|---|
| 1 | **Opportunity `pipeline_id`/`pipeline_name` + `user_id`/`user_name`** | Separates clientco / group / school revenue from Adventure Co, and puts a named rep on every dollar. Two fields, immediate segmentation payoff. |
| 2 | **Opportunity status-change activities** | Stage-by-stage velocity: whether a channel is slow-but-solid or fast-but-lossy — the difference between "buy more" and "fix the funnel". |
| 3 | **Contacts as typed rows (multi-email, multi-phone, E.164)** | Identity match rate to clientco bookings is the binding constraint on all cross-channel attribution. |
| 4 | **Form submissions (`source_url`, `values`, `form_name`)** | The only plausible path to campaign-level attribution without changing the website form. Must be checked against the live payload. |
| 5 | **`date_created` on leads and opportunities** | Without creation timestamps you cannot align spend to the lead it bought, or compute lead→close lag and payback. |
| 6 | **Event log + webhooks** | Incremental sync, real delete detection, `previous_data` audit — none of which a full-refresh MERGE can see. |
| 7 | **Notes / emails / meetings text** | The only place qualitative attribution ("saw the IG reel", "hotel referred us") is ever written down. |
| 8 | **Lead merges** | Merged leads from two channels are the main source of double-counted revenue. |
| 9 | **Users / groups / outcomes** | Dimensions required to make any of the above readable by person, team and call result. |
| 10 | **Sequences + subscriptions** | Separates "the ad worked" from "the nurture worked" — otherwise paid credit is over-stated. |

---

## 19. Summary — what we are missing and why it matters

We take two objects at a fraction of their fields — 8 of the 29 documented lead fields and 14 of the
41 documented opportunity fields — with contacts only as an opaque `contacts_json` blob. Everything
that describes **what happened between the click and the cash** — every call, email, SMS, meeting,
note, form submission, task, stage transition, sequence enrolment, merge and delete — is available
from the API and absent from BigQuery. That gap is precisely the gap in the attribution model: we can
see that a Google-sourced deal closed and for how much, but not how many touches it took, how long it
sat in each stage, which rep moved it, which pipeline (Adventure Co vs clientco) it
belonged to, or whether the ad or the follow-up sequence did the work. Filling it is mostly cheap:
several of the highest-value fields (`pipeline_name`, `user_name`, `date_created`,
`annualized_value`) ride on objects we already fetch every hour, and the rest hang off a handful of
list endpoints that share the same auth, pagination and MERGE shape as the existing loader — with one
genuine engineering decision, namely that activity history must be backfilled by date windows (or
Export) rather than `_skip`, because of the 35,000 offset ceiling.

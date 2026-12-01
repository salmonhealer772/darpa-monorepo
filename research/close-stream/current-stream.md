# What we CURRENTLY stream from Close.com — ground-truth inventory

**Scope:** every column that lands today in `darpa-pipeline.darpa.daily_close_lead` and
`darpa-pipeline.darpa.daily_close_opportunity`, traced to the Close.com API field it comes from and
what it tells the business. Read-only inventory — nothing was modified.

**Ground truth (three independent sources, all agreeing):**

| Item | Where it came from | What it says |
|---|---|---|
| Loader source | `/app/main.py` inside the deployed image `us-west1-docker.pkg.dev/darpa-pipeline/darpa/darpa-close-loader@sha256:8369ddc5731f6731e273e460ddda74c51e9600d49a779bc3d20a10f4a20b8ef5` (`WORKDIR /app`, `ENTRYPOINT python main.py`, built 2026-11-23T16:56:25-08:00) | 895 lines, md5 `b3caf183e727e8bdeabd7c8b6c4a93da` — byte-identical to the checkout at `/tmp/close-work/darpa-close-loader/main.py` (commit `4593e52`). This is the code that actually writes the tables. |
| Live schema | `bq show --schema` on both tables (no column descriptions exist) | `daily_close_lead` = **17** columns, `daily_close_opportunity` = **22** columns, matching `LEAD_SCHEMA` / `OPPORTUNITY_SCHEMA` exactly, in order, types included. |
| Live data | queries against both tables | 12,132 leads / 2,773 opportunities; last load `2026-11-29 12:01:38` UTC; **0** duplicate MERGE keys on either table; **0** opportunities whose `lead_id` is missing from the lead table; 10,046 leads carry no opportunity. |

**Where the source is NOT:** the brief's host backup `/srv/darpa-backup-20261128/darpa-close-loader/`
does not exist. What exists is a stale mirror, `/srv/darpa-backup-20261128/darpa-close-loader.git`,
whose `HEAD` is `95a3377` — the docs-only commit, with **no `main.py` in any commit**. The monorepo's
`loaders/close/` holds a README only. The deployed image and the `/tmp/close-work` checkout are the
only real copies of the source.

**How it runs:** read-only `GET /api/v1/lead/` and `GET /api/v1/opportunity/` (paginated
`_skip`/`_limit`=200 until `has_more=false`, 429/5xx backoff), API key from Secret Manager
`darpa-pipeline/darpa-close-key`, then `MERGE` on `lead_id` / `opportunity_id`. Only a trimmed field
set is requested (`_fields`: 9 fields on leads, 16 on opportunities) plus the custom fields below,
resolved by id *or* display name (`custom.<field_id>` or `custom["<name>"]`).

---

## `darpa.daily_close_lead` — one row per lead/account (17 columns)

| BQ column | Close.com API source field | Plain-English business meaning |
|---|---|---|
| `lead_id` | `id` on `GET /api/v1/lead/` (e.g. `lead_qphTTr5dFEWDPpYwqbBGniTtNgZsIfYhuzkrsJZC8cc`) | Close's permanent id for this customer/organisation. The MERGE key, and the id every deal points back at. |
| `lead_name` | `display_name`, falling back to `name` | The name the office knows the account by — the group, company, school or event ("Boy Scout Troop 319", "McKinney Family Vineyards", "2022 Santa Monica PD - TB - 14 Jun"). The group, not a person. |
| `status_label` | `status_label` | Where the account sits in the lead pipeline: `Outbound Target` (5,095), `Did Not Book - Warm` (2,455), `Lead - Cold` (1,324), `Past Group - Warm` (1,312), `Bad Fit`, `Partner - Active`, `Lead - Warm`, `Confirmed Group`, `Proposal/Contract Sent`, `Booked In clientco`, `Organization No Longer Active`, … Tells you whether the enquiry is live, dead, a past customer, a partner, or was never a real enquiry. The lead's `status_type` is **not** landed. |
| `address` | `addresses[0]` flattened to `address_1, address_2, city, state, zipcode` (falls back to the legacy `address` object) | One-line postal address ("920 Cedar Place, Costa Mesa, CA, 92627"). The handle for "where do our groups come from" and drive-time/distance questions. NULL on 50.9%. |
| `lead_source` | lead custom field **"How did they hear about us/contact us?\*"** (`lcf_A91Dx7I1c6xlvBXnBiwVmgeTidAUWeC6Dx2d94Fjjnr`), stored verbatim | The rep's literal dropdown answer: `Google`, `Search Engine`, `Repeat`, `Request for Proposal form - clientco website`, `Called clientco directly (phone)`, `Hotel Referral`, `Aquasports`, `Chamber of Commerce Meeting 1/26`, `IPCO`, … Multi-select answers arrive joined with `; `. **This is the only attribution signal in the CRM** — a coarse channel, never a campaign — and it is **NULL on 75.3% of leads** (9,134 of 12,132). |
| `lead_source_channel` | derived by the loader (`normalize_channel`) from the **first** `;`-separated choice | That answer squeezed into one of nine buckets — `google`, `search`, `facebook-social`, `direct`, `referral`, `repeat`, `outbound`, `web-form`, `other` — or NULL when the field was never filled. Prefix rules catch drifting wording ("Repeat from inbound" → `repeat`). This is the only field ad spend can be joined to. Distribution: NULL 9,134 · repeat 984 · web-form 745 · other 333 · direct 238 · referral 219 · search 209 · outbound 205 · google 62 · facebook-social 3. |
| `contacts_json` | the lead's full `contacts[]` array, serialised as a JSON **string** | Every person the sales team has on the account: id, name, title, all `emails[]` (`email`, `type`) and `phones[]` (`phone`, `phone_formatted`, `type`), timezone, urls, integration links, created/updated stamps — including contact-level custom fields (e.g. "Message Undeliverable"). Nothing about people is discarded; it is just not columnised and needs `PARSE_JSON`/`UNNEST`. NULL on 2.3%. |
| `primary_email` | first contact that has one → its `emails[0].email` | The best email on the lead. The cross-channel identity bridge: matches clientco's booking `email` and lets Close revenue meet GA4/Ads data. NULL on 13.1%. |
| `primary_phone` | same contact → `phones[0].phone_formatted`, else `phones[0].phone` | Best phone, as Close displays it (`+1 949-351-0171`). Second identity key — matches clientco's `mobile` — and the only handle for the phone-led outbound segment. NULL on 25.7%. |
| `trip_start_date` | lead custom field **"Trip Start Date"** (`lcf_gwsOiDBFLTGiYgKgrxov1gwKmaHPsjxnIvOIENt4XwK`) | The day the group actually travels. Lets revenue be attributed to the *travel* date rather than the closing date, which is what makes it comparable to clientco's `date` and to spend on the days the trip was sold. Timestamps are shifted to `America/Los_Angeles` before the date is taken. NULL on 71.2%. |
| `trip_end_date` | lead custom field **"Trip End Date"** (`lcf_b1DmrICXrnJnC8JLZ9ipp6pSSKqM6ej4NNIBuaE2EZt`) | Last day of the trip; with the start date gives trip length — single-day tour vs multi-day group, which have very different margin per guest. NULL on 87.2%. |
| `budget` | lead custom field **"Budget"** (`lcf_H8848HOPgETw4xtkd3OjT0B8VyqMCw4R3e6rZkhxWog`), kept as free text | What the customer said they could spend. A sales-conversation signal, not a number: NULL on 97.3% (324 rows) and hand-typed. Never sum it without parsing. |
| `group_size` | lead custom field **"Final Guest Count Given Prior to Trip"** (`lcf_shHgejpzRRoRoD5ZlN2dldFi604oZPVz9Eu561g0WRG`), kept as free text | Headcount the rep recorded before the trip ("12", "8.0", "50 students + 6 chaperones"). Deal size in people — the denominator for per-guest revenue and the input to capacity/boat planning. NULL on 92.1%, unparsed. |
| `county` | lead custom field **"County\*"** (`cf_ed7XKypG7TFegNmsw75JKSWyObfcSZCYamIs4j81cz0`) | California county the group comes from. The geographic demand signal for regional targeting and for local referral partners (hotel, DMC, Visit clientco, schools all cluster by county). NULL on 76.6%. |
| `activity_category` | lead custom field **"Activity Category"** (`lcf_plV37dFO290A8rdniNmiMn9qHOnRw1xVKai32SGkxNW`), multi-select joined with `; ` | Which product the enquiry is for ("Team Building", "CHI kayak - full day", "Outdoor Education Program - CHI", "Ropes Course - high ropes", "Wine Country by Van"). The only way to split Close revenue by product rather than brand. NULL on 77.7%. |
| `date_updated` | `date_updated` | When Close last changed this lead. Freshness/staleness signal: a 2019 stamp means nobody has touched it; an hours-old stamp means a rep just worked it. A bare date is rejected to NULL rather than promoted to midnight. |
| `ingested_at` | the loader's run clock (UTC ISO) | When DARPA copied the row — pipeline freshness, independent of the record's age. Audit only, never a business metric. |

## `darpa.daily_close_opportunity` — one row per deal (22 columns)

| BQ column | Close.com API source field | Plain-English business meaning |
|---|---|---|
| `opportunity_id` | `id` on `GET /api/v1/opportunity/` (e.g. `oppo_SVV7Mh8fIyiEgTP32xzRxUbxyvok68ntQdrXhN8bAST`) | Close's permanent id for this **deal**. One row per quote/booking, and the MERGE key that makes the hourly reload idempotent — re-runs can never duplicate revenue. |
| `lead_id` | `lead_id` | The customer/organisation the deal belongs to → `daily_close_lead.lead_id`. 2,773 deals sit under 2,086 leads (10,046 leads have no deal at all), so one group can hold several — a quote, a rebooking, a second trip. |
| `lead_name` | `lead_name` on the opportunity, falling back to the lead's `display_name` | Customer name copied onto the money row so revenue reports need no join. |
| `contact_id` | `contact_id` | Which person on the lead the deal is with. **NULL on 79.0%** (2,191 of 2,773) — most deals hang off the account, not a named person. |
| `contact_name` | `contact_name` | That person's name, same 79.0% NULL. Who to call about this money, when Close knows. |
| `contact_email` | resolved contact's `emails[0].email` — the deal's contact if it is on the lead, else the lead's first contact with an email | Email for this deal. **The join key on the money row** — what matches a won deal to a clientco booking and to an Ads/GA4 customer. Because it is a fallback identity it can be a different person from `contact_id`. NULL on 21.2%. |
| `contact_phone` | same resolution order, `phones[0].phone_formatted` falling back to `.phone` | Phone for this deal; matches clientco's `mobile`. NULL on 25.1%. |
| `value` | `value` | **The deal amount in CENTS** — `129800` = $1,298.00, `636260` = $6,362.60. The revenue number; divide by 100 before reporting and never sum across `value_period`. Never NULL, but 353 deals carry 0. Largest single deal today: $205,140. |
| `value_currency` | `value_currency` | Currency of `value`. `USD` on all 2,773 rows — no FX work needed today, but a foreign deal would be visibly wrong rather than silently summed. |
| `value_period` | `value_period` | Whether the amount is `one_time`, `monthly` or `annual`. 100% `one_time` in this tenant, so summing is safe here — a recurring retainer landing later would double-count if summed blindly. |
| `status_type` | `status_type` | Close's three-way deal state: `active` (still open), `won`, `lost` — 228 / 1,882 / 663 today. **The field to filter revenue on.** |
| `status_label` | `status_label` | The human stage inside that state: `Won - Final Payment Received` (1,776), `Lost - Did Not Book` (645), `Reach out for rebooking` (150), `Booked in clientco` (106), `Confirmed` (28), `Lead Phase` (20), `Not rebooking` (18), `In Proposal / Contract` (14), `Confirmed - Deposit Received` (13), `Postponed w/ Holding Credit` (3). Exclude `Booked in clientco` when summing Close revenue — those 106 deals ($249,588.04) also live in `daily_clientco`. |
| `date_won` | `date_won` | The Pacific day the deal became won — the date won revenue is booked to. Range 2014-04-15 → 2027-10-21, because forward-sold groups close years before they travel. NULL on 10.5%. |
| `date_lost` | `date_lost` | The day the deal was marked lost (2015-12-08 → 2026-11-27). With `status_type` this is how win rate and loss timing per channel get computed. NULL on 76.1%. |
| `confidence` | `confidence` | The rep's 0–100% confidence the deal closes (avg 48 on open deals). Separates a 20% cold maybe from a 90% verbal yes inside the same open pipeline. Never NULL; 100 on won, 0 on lost. |
| `expected_value` | `expected_value` | Close's probability-weighted forecast, **also in CENTS**: verified on all 2,773 rows as `value × confidence / 100`. $555,411.57 of the $1,192,401.35 open pipeline is "expected". A forecast number — divide by 100, and never add it to `value`. |
| `lead_source` | the deal's **lead's** "How did they hear about us/contact us?\*" custom field (Close stores no source on the opportunity) | Attribution for the deal, inherited by the loader. Same blind spot, slightly better coverage than leads because deals cluster on the quote flow where the field is asked: NULL on 24.3% of deals, and on 377 of the 1,882 won deals. |
| `lead_source_channel` | derived from `lead_source` (same nine buckets, first choice decides) | The channel copied onto the money row so "won dollars by channel" is one GROUP BY. Won, excluding `Booked in clientco`: repeat $8,209,790.04 · **no source $2,088,864.76** · web-form $1,322,129.57 · outbound $1,265,034.87 · referral $963,575.73 · direct $915,034.97 · other $400,932.49 · search $332,184.95 · google $45,969.27 · facebook-social $2,382.09. |
| `trip_start_date` | opportunity's **"Trip Start Date"** custom field if set, else the lead's copy | Travel date for *this* deal, preferred from the deal when a rep filled it there. NULL on only 6.5% on deals vs 71.2% on leads — reps do fill it at quote time. Puts revenue on the day the trip happens, the basis for comparing Close revenue to clientco travel dates and to spend. |
| `trip_end_date` | opportunity's **"Trip End Date"** custom field if set, else the lead's copy | Travel end date for the deal; with the start date gives trip length, i.e. how many guest-days the money bought. NULL on 35.9%. |
| `date_updated` | `date_updated` | When Close last touched the deal — is this a live negotiation or a 2022 record nobody has opened since. The best available momentum signal, since no activity history is streamed. |
| `ingested_at` | the loader's run clock (UTC ISO) | When DARPA copied the row. Audit only. |

---

## What is deliberately NOT in these tables (as of today)

- **No campaign, ad id, gclid, UTM, keyword or landing page anywhere.** Close's "How did they hear"
  dropdown is the only source signal, so revenue can be tagged to a **channel** but never to a
  **campaign or ad**.
- **No sales activity or history** — no calls, emails, notes, tasks, meetings, stage transitions.
  Each run re-reads the list endpoint and `MERGE`s over the row, so only current state exists
  (there is no CDC).
- **No owner/rep, no created dates, no lead `status_type`, no products or line items**, and no
  opportunity custom fields except the two trip dates. Lead custom fields outside the seven above
  (and contact-level custom fields unless dug out of `contacts_json`) are not streamed.
- **An empty `lead_source` becomes NULL, never `other`** — a field nobody filled must not be counted
  as a known "other" channel.
- **No `lead_source` at opportunity level**: there is one field, and the loader copies it down from
  the lead, so a deal cannot carry a source its lead lacks.

---

## Summary

For every Close.com lead we hold the customer's identity — name, one-line postal address, best email
and phone, and the complete roster of contacts with all their emails, phones and contact-level custom
fields as raw JSON — together with where it sits in the sales pipeline, the trip it is for (start and
end dates), the shape of the sale (free-text headcount, free-text budget, county, product category),
and the single attribution fact the CRM records: the rep's answer to "how did you hear about us",
kept both verbatim (`lead_source`) and squeezed into nine channels (`lead_source_channel`), stamped
with when Close last touched it and when we copied it. For every deal we hold the money on top of
that context: the amount **in cents** with its currency and period, the won/lost/active type and the
exact stage label, the won and lost dates, the rep's confidence and Close's probability-weighted
expected value, the travel dates the money buys, the same inherited channel, and an email/phone that
can be matched to clientco and to web/ad data. That is enough for DARPA to see and attribute the
high-ticket group, team, school and clientco revenue that never touches clientco's calendar
— **$15.55M of won deals across 1,776 deals** once the 106 "Booked in clientco" overlaps ($249,588.04)
are removed, plus $5.55M of losses and $1.19M of open pipeline — to compute win rate and expected
value per channel, to place that revenue on travel dates next to ad spend and GA4 traffic, and to
bridge a Close customer to a clientco booking and a web session through email or phone. Its limits are
equally clear: the only source signal is a coarse channel that is missing on 75% of leads and 24% of
deals (13% of won dollars), no ad-level identifier exists anywhere in the stream, and the useful
qualifiers are sparse and stored as free text (budget 97% NULL, group size 92% NULL, no products or
line items) — so DARPA can today allocate budget to **channels** on won deal value and margin, but
not to individual campaigns, and not yet on per-guest revenue.

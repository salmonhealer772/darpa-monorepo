# Google Tag Manager — Read-Only Capability & Setup Audit

**Scope:** clientco (4 brands) · **API:** TagManager v2 (`tagmanager.googleapis.com/tagmanager/v2`)
**Auth:** service account `redacted@example.com`, scope `https://www.googleapis.com/auth/tagmanager.readonly`
**Date of observation:** 2026-11-16 (all figures below are a point-in-time snapshot)
**Mode:** READ-ONLY. No tag, trigger, variable, container, workspace or version was created, modified or published. Nothing was written to any site.

---

## 1. Executive summary (3 lines)

1. We have full read access to **3 GTM accounts / 3 containers / 51 tags / 46 triggers / 9 variables**, and the API exposes every field we would need to audit or (with a wider scope) rewrite them — but the 4th brand, **clientco.com, runs `GTM-T9L9TK3`, which is not in any account we can see** (API returns 404 "not found or permission denied"), so the "Coastal has no GTM" premise in the brief is wrong and must be corrected before the Dec 3 review.
2. All tracking on the three accessible brands is genuinely centralised in GTM (zero hardcoded GA4/Meta/Ads snippets in their HTML), but the setup carries real debris: a paused Universal Analytics tag, a dead form-submit tag wired to a plugin that is not installed, three legacy Google Ads conversion mechanisms using 2012-era `pagead/conversion.js`, and **no Google Consent Mode v2 signal anywhere** even though GTM itself is consent-gated by Complianz.
3. The API is a **configuration** API, not a data API: it can enumerate and manage tags/triggers/variables/versions/environments and publish, but it cannot tell you whether a tag fired. DARPA must pair GTM config reads with the GA4 Data API / BigQuery for measurement, and will need `edit.containers` + `publish` scopes (plus a GTM user grant for the service account) before it can write anything.

---

## 2. Current-setup audit

### 2.1 Accounts and containers (as returned by the API)

| Account | Account ID | Container | Container ID | Public ID | Usage | Tags | Triggers | Vars | Versions | Live version |
|---|---|---|---|---|---|---|---|---|---|---|
| SBAC Websites | 6000561349 | clientco.com | 30626501 | `GTM-T6SX446` | web | 37 | 36 | 6 | 51 | v51 "up" |
| Wine Country Tours | 6000810626 | winetours-santabarbara.com | 30933512 | `GTM-NCS24CC` | web | 10 | 7 | 3 | 22 | v22 "Added OpenAI Pixel form tracking" |
| clientco | 6245510968 | www.islandkayaking.com | 193102707 | `GTM-K7ZRXKMN` | web | 4 | 3 | 0 | 9 | v9 "Complianz Configuration (v2)" |
| **clientco** | **— not visible —** | clientco.com | **unknown** | **`GTM-T9L9TK3`** | web | ? | ? | ? | ? | ? |

Totals on the accessible side: **51 tags, 46 triggers, 9 variables, 82 published versions.**

`GET /accounts/containers:lookup?tagId=GTM-T9L9TK3` → `404 NOT_FOUND "Not found or permission denied."`
The snippet **is** installed on clientco.com (verified in the page HTML, including the `<noscript>` iframe), so the container exists — it is owned by an account this service account is not a member of (almost certainly a previous agency).

### 2.2 What each container actually contains

**clientco.com — 37 tags** (type mix: 23 × GA4 event `gaawe`, 7 × custom HTML, 4 × Google Tag `googtag`, 1 × Conversion Linker, 1 × Universal Analytics, 1 × Google Ads `awct`)

Destination IDs wired in this one container serve **three brands**:

| Brand | GA4 stream | Where defined |
|---|---|---|
| clientco | `G-E63WX2LWL6` | tag 17 + variable 27 `GA4- Datastream` |
| Wine Country Tours | `G-MTG2TFEFHY` | variable 64 `GA4 - Wine Tours`, tag 66 |
| clientco | `G-1MQ79JFDKC` | variable 65 `GA4 - clientco`, tag 82 |

Other third parties in this container:

| Vendor | Identifier | Tag |
|---|---|---|
| Google Ads conversion | conversion `1071254412`, label `sC8vCI-F2qEYEIyX6P4D` | 20 "Book Now Button" (`awct`, fires on *Just Links* click) |
| Google Ads conversion (legacy) | `1071254412`, label `F8FmCOPrrmMQjJfo_gM` | 14 "Google Team Building Conversion TrackingTag" (2012-era `pagead/conversion.js`) |
| Google Ads call tracking (legacy) | `1071254412`, label `NlbyCIzL_2gQjJfo_gM` | 7 "Callback Tag" (`_googWcmGet`, rewrites the phone number on the page) |
| Meta | pixel `REDACTED` | 57 "Meta Tag (2024)" |
| Yonder chat | client `673` | 89 |
| TourFill | CollectId `66e8aa66f4318a97acfbbf70` | 87 |
| clientco | embed.js + `clientco.open()` binding | 15 "clientco Booking Tag" |

**winetours-santabarbara.com — 10 tags:** GA4 `G-MTG2TFEFHY` (tag 8), Meta pixel `REDACTED` (tag 5), **five OpenAI ads pixel tags** on pixel `5epndNizFzkyPCd696QpC7` (base, PageView, clientco Book-Now click, Contact-form Lead, Private-Groups Lead), Yonder chat, a Complianz template tag, and a CF7 → Thank-You redirect helper.

**www.islandkayaking.com — 4 tags:** GA4 `G-1MQ79JFDKC` (tag 4), Meta pixel `REDACTED` (tag 3), Yonder chat, Complianz template tag. **Zero variables.**

**clientco.com (not ours):** `GTM-T9L9TK3` + a hardcoded GA4 `gtag.js` for `G-3RQS7LGZ1H` (WP Site Kit) + LinkedIn Insight partner `6493764` + **PixelYourSite Pro** (an all-in-one plugin that fires Meta / TikTok / OpenAI / Google Ads / Pinterest / Bing / Reddit, including server-side CAPI endpoints `wp-json/pys-*/v1/event`). Coastal's tracking therefore lives in a WordPress plugin and vendor clouds, not in any container we can reach.

### 2.3 GTM vs hardcoded — who owns tracking today

| Brand | GTM snippet | Hardcoded GA4 | Hardcoded Meta | Hardcoded Ads | Verdict |
|---|---|---|---|---|---|
| clientco.com | yes (Complianz-injected) | none | none | none | **100% via GTM** |
| winetours-santabarbara.com | yes (Complianz-injected) | none | none | none | **100% via GTM** |
| www.islandkayaking.com | yes (Complianz-injected) | none | none | none | **100% via GTM** |
| clientco.com | yes, but **not our container** | `G-3RQS7LGZ1H` via Site Kit | via PixelYourSite | via PixelYourSite | **0% via GTM-we-control** |

This is the good news for DARPA: on the three brands we can read, GTM is already the single point of control — there is no shadow `gtag.js` to reconcile. The exception is entirely Coastal.

### 2.4 Inactive, dead, duplicate and legacy (the previous-SEO audit)

Every entity was checked programmatically for: `paused`, orphan trigger references, triggers referenced by no tag, variables referenced by nothing, and known-dead plugin contracts.

**Dead / inactive (confirmed, high confidence)**

| Container | Entity | Finding |
|---|---|---|
| SBAC | tag 5 "GA - Pageview Tag - All Pages" | `paused: true`, Classic UA on `UA-REDACTED-1`. Universal Analytics stopped processing in July 2023 — this is dead weight and the only paused tag in any container. |
| SBAC | tag 24 "GA4 Event- Form submit" + trigger 23 "contact form submitted" | Trigger matches `gtm4wp.contactForm7Submitted`. **GTM4WP is not installed on any of the four sites** (plugin scan: `arprice, complianz-gdpr-premium, contact-form-7, contact-form-7-honeypot, new-royalslider, top-bar, wpcf7-redirect`). The event never fires → the tag has never fired. Form submits are **not** reaching GA4. |
| SBAC | tag 15 "clientco Booking Tag" | Injects `clientco.net/.../embed.js` and binds `document.getElementsByClassName('header-book-btn')`. Live homepage has **0** `header-book-btn` elements and no `clientco.open()` call; booking is now plain `<a href="https://clientco.clientco.net/booking/web/#/default/...">` links. Legacy from the modal-embed era (caveat: homepage-only inspection — may still apply to a template I did not fetch). |
| SBAC | tag 12 "Hashit Tag - All Pages" | Not tracking at all — a jQuery UI snippet (`.stickyTabs()`) living in the container. Depends on a global `$`; will silently break the day jQuery is deferred. |
| SBAC | tags 14, 7 | 2012-era `//www.googleadservices.com/pagead/conversion.js` and `_googWcmGet` call-tracking. Both deprecated; both still reference conversion `1071254412`. |

**Duplicate / redundant**

| Container | Entities | Finding |
|---|---|---|
| SBAC | triggers 10 "Not on Tours Main" and 11 "All Pages except tour main - Trigger" | Same filter (`{{Page URL}} equals https://www.clientco.com/adventures/`, negated). Identical twins; **neither is used by any tag**. |
| SBAC | 6 triggers referenced by nothing: 10, 11, 40 "Event- view_item", 48 "Page View- Checkout", 52 "clientco- Page View", 61 "Exclude clientco" | Leftovers from superseded architectures (see 2.5). |
| SBAC | tags 31/33/35/37/39/45 "clientco GA4- <tour name>" | Six **click**-based tour-interest tags driven by `{{Click Text}}` filters. They duplicate the newer dataLayer `view_item` path and will double-count interest now that the ecommerce events exist. |
| WT | trigger 26 "Page View - Thank You" | Referenced by no tag. |
| WT | variables 3 "Google Analytics Settings", 9 "GA - clientco", 10 "WCT - Form Submission" | All three defined, **none referenced** anywhere in tags/triggers/variables. Classic-UA and auto-event-era leftovers. |
| all 3 | "Meta Tag (2024)" | The same pixel `REDACTED` is initialised from three different containers on three different domains. Intentional-looking, but it means **one Meta pixel aggregates three brands** — no per-brand separation in Meta reporting. |
| IK | GTM snippet | The page template contains a **commented-out** copy of the container snippet plus the live one — install cruft (harmless, but it is the kind of thing that breaks when someone edits the theme). |

**Audit-trail quality:** zero `notes` on every tag, trigger, variable and container across all three containers. Version names are the only history: the last six SBAC publishes are `add yonder chat`, `no clientco chat`, `remove clientco exclusion`, `yonder move`, `move yonder up`, `up` — i.e. six published versions spent nudging one chat widget. Nobody is writing change notes.

### 2.5 What the clientco integration actually looks like

The interesting part of the SBAC container is the site→booking-engine bridge. clientco pushes GA4-style ecommerce events into `dataLayer`, and GTM splits them **by brand** so that a single clientco engine feeds three GA4 streams:

```
clientco_page_view, view_item, add_to_cart, view_cart, begin_checkout, purchase
```

| Trigger | Match |
|---|---|
| 62 "clientco - clientco" | `_event` equals `clientco_page_view` AND `dlv- pageUrl` contains `islandkayaking` |
| 63 "clientco - Wine Tours" | same event, pageUrl contains `winetours` |
| 67/69/70/71/72 | `purchase` / `add_to_cart` / `view_item` / `begin_checkout` / `view_cart` **where pageUrl contains `winetours`** |
| 73–77 | the same five events where pageUrl contains `islandkayaking` |
| 25 "Purchase" | `_event` = `purchase`, `dlv- pageUrl` contains `default`, and `dlv- item_names` contains `Private` |
| 28 "Custom Event- clientco Page view" | `_event` = `clientco_page_view` (default SBAC stream) |

The brand-specific tags then carry `blockingTriggerId` for the *other* brand, which is how one container avoids cross-contaminating the Wine Tours and clientco GA4 properties. This is a genuinely sensible design and it is the exact seam the DARPA pipeline will have to plug into — note what is **absent** from every one of these events: a customer identifier and a booking reference.

---

## 3. What we can READ (with actual API proof)

### 3.1 Auth

```
python3 /tmp/mint_token.py --key <sa-key.json> \
  --scope https://www.googleapis.com/auth/tagmanager.readonly
```
(Self-signed JWT, RS256, `aud=https://oauth2.googleapis.com/token`, 1-hour token. Requires `PyJWT` **and** `cryptography` for RS256.)

### 3.2 Enumerate accounts — `accounts.list`

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  https://tagmanager.googleapis.com/tagmanager/v2/accounts
```
```json
{
  "account": [
    { "path": "accounts/6000561349", "accountId": "6000561349", "name": "SBAC Websites",
      "features": { "supportUserPermissions": true, "supportMultipleContainers": true } },
    { "path": "accounts/6000810626", "accountId": "6000810626", "name": "Wine Country Tours",
      "features": { "supportUserPermissions": true, "supportMultipleContainers": true } },
    { "path": "accounts/6245510968", "accountId": "6245510968", "name": "clientco",
      "features": { "supportUserPermissions": true, "supportMultipleContainers": true } }
  ]
}
```
`HTTP 200`. Three accounts, exactly as briefed — and **no Coastal account**, which is the first independent confirmation of the gap in §2.1.

### 3.3 Enumerate containers — `accounts.containers.list`

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  .../accounts/6000561349/containers
```
```json
{ "container": [ { "containerId": "30626501", "name": "clientco.com",
    "publicId": "GTM-T6SX446", "usageContext": ["web"] } ] }
```
Per-container detail (`containers.get`) also returns `fingerprint`, a full `features` map and `tagIds`. Observed features for all three: `supportEnvironments/Workspaces/Tags/Triggers/Variables/Versions/Folders/Templates/Zones = true`; `supportGtagConfigs/Clients/Transformations = false` (i.e. **no server-side container**, no gtag config store, no transformations). `domainName` and `notes` are unset on all three.

### 3.4 Enumerate tags / triggers / variables — everything about each entity

Tags and triggers and variables live under a **workspace**, not the container (`.../workspaces/{id}/tags`). Each container has exactly one workspace: SBAC `52`, WT `23`, IK `10`.

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  .../accounts/6000561349/containers/30626501/workspaces/52/tags
```
```json
{ "tag": [ {
  "tagId": "20", "name": "Book Now Button", "type": "awct",
  "parameter": [
    { "key": "conversionId",    "value": "1071254412" },
    { "key": "conversionLabel", "value": "sC8vCI-F2qEYEIyX6P4D" },
    { "key": "conversionCookiePrefix", "value": "_gcl" },
    { "key": "enableEnhancedConversion", "value": "false" } ],
  "firingTriggerId": ["19"], "tagFiringOption": "oncePerEvent",
  "consentSettings": { "consentStatus": "notSet" }, "fingerprint": "1684515282650"
} ] }
```

What each entity type exposes — this is the full readable surface, and it is enough to rebuild the container's entire behaviour offline:

- **Tag:** `tagId`, `name`, `type` (which determines the vendor), every `parameter` (conversion IDs, GA4 measurement IDs, arbitrary custom-HTML bodies), `firingTriggerId[]`, `blockingTriggerId[]`, `paused`, `tagFiringOption`, `priority`, `liveOnly`, `scheduleStartMs`/`scheduleEndMs`, `consentSettings`, `setupTag`/`teardownTag`, `notes`, `fingerprint`.
- **Trigger:** `type`, `eventName`, `customEventFilter[]`, `filter[]` (with `{{Variable}} <operator> value` semantics), `selector`, `visiblePercentageMin/Max`, `interval`, `limit`, `waitForTags`, `checkValidation`, `notes`.
- **Variable:** `type`, `parameter[]` (which is how we read `G-E63WX2LWL6` out of variable 27), `disablingTriggerId`/`enablingTriggerId`, `formatValue`, `scheduleStartMs/EndMs`.
- **Container version:** the complete frozen contents — `tag[]`, `trigger[]`, `variable[]`, `folder[]`, `zone[]`, `customTemplate[]`, `builtInVariable[]`, plus a nested `container` snapshot.

### 3.5 Read the published (live) state vs the draft

```bash
curl .../containers/30626501/versions:live     # → containerVersionId 51
curl .../containers/30933512/versions:live     # → 22
curl .../containers/193102707/versions:live    # → 9
```
`versions:live` resolves to the newest version in all three containers, and diffing published vs workspace shows **zero drift** — same tag names, same IDs, same counts. There are no unpublished edits sitting in any container. `workspaces.getStatus` returns `{}` (no merge conflicts).

### 3.6 Read the install snippet — `containers.snippet`

```bash
curl .../accounts/6000561349/containers/30626501:snippet
```
```json
{ "snippet": "\u003c!-- Google Tag Manager --\u003e\n\u003cscript\u003e(function(w,d,s,l,i){...
  })(window,document,'script','dataLayer','GTM-T6SX446');\u003c/script\u003e" }
```
Same call returns the correct snippet for `GTM-NCS24CC` and `GTM-K7ZRXKMN`. This is how DARPA can verify — from the API, without crawling — that a site is carrying the right container.

### 3.7 Read history and environments — `version_headers` / `environments`

```bash
curl .../containers/30626501/version_headers?includeDeleted=false   # 51 headers
```
```json
{ "containerVersionId": "50", "name": "move yonder up",
  "numTags": "37", "numTriggers": "36", "numVariables": "6" }
```
```bash
curl .../containers/30626501/environments
```
```json
{ "environment": [
  { "environmentId": "1", "type": "live",  "name": "Live",
    "authorizationTimestamp": "2020-02-13T22:10:34.177Z" },
  { "environmentId": "2", "type": "latest","name": "Latest" },
  { "environmentId": "3", "type": "workspace", "name": "Preview Environment 1 2020-02-13 142540",
    "workspaceId": "52", "authorizationCode": "…" } ] }
```

### 3.8 What the API will **not** give us (verified, not assumed)

| Attempt | Result |
|---|---|
| `accounts.user_permissions.list` with the readonly token | `403 PERMISSION_DENIED / ACCESS_TOKEN_SCOPE_INSUFFICIENT` — "Request had insufficient authentication scopes." **We cannot audit who has access to these containers** without `tagmanager.manage.users`. |
| Any change-history timestamp for a version | The `ContainerVersionHeader` schema has `containerVersionId, name, numTags, numTriggers, numVariables, numCustomTemplates, numClients, numZones, numGtagConfigs, numTransformations, deleted, path, account/containerId` — **no timestamp field at all.** GTM's API does not expose "when was v51 published" or "who published it". |
| Whether a tag actually fired | Not an API concept. GTM is config-only; firing evidence lives in GA4 / Tag Assistant / BigQuery. |

---

## 4. What we can CONTROL (enumerated, nothing executed)

From the v2 discovery document (revision `20261111`): **39 read methods and 68 write methods**, gated by 7 OAuth scopes. The write surface, grouped by the scope that unlocks it:

**`tagmanager.edit.containers`** — 56 methods. The whole authoring surface:
- `workspaces.tags` — `create`, `update`, `delete`, `revert`
- `workspaces.triggers` — `create`, `update`, `delete`, `revert`
- `workspaces.variables` — `create`, `update`, `delete`, `revert`
- `workspaces.built_in_variables` — `create`, `delete`, `revert`
- `workspaces.templates` — `create`, `update`, `delete`, `revert`, `import_from_gallery`
- `workspaces.folders` — `create`, `update`, `delete`, `revert`, `move_entities_to_folder`
- `workspaces.zones` / `workspaces.transformations` / `workspaces.clients` / `workspaces.gtag_config` — full CRUD
- `workspaces` — `create`, `update`, `delete`, `sync`, `resolve_conflict`, `bulk_update`
- `containers` — `create`, `update`, `combine`, `move_tag_id`
- `containers.environments` — `create`, `update`, `delete`
- `containers.destinations.link` — link a container to a GA4/Ads destination
- `containers.versions.set_latest`

**`tagmanager.edit.containerversions`** — `workspaces.create_version` (freeze the draft into a new version), `workspaces.quick_preview` (get a preview/share link without publishing), `versions.update`, `versions.undelete`, `versions.delete`.

**`tagmanager.publish`** — `versions.publish` (make a version live), `environments.reauthorize`.

**`tagmanager.delete.containers`** — `containers.delete`, `workspaces.delete`.

**`tagmanager.manage.users`** — `accounts.user_permissions` CRUD (add/remove users, set container-level permissions).

**`tagmanager.manage.accounts`** — `accounts.update`.

### What this means for DARPA concretely

The full loop is available programmatically: **create/edit tag → `create_version` → `publish`**, plus `quick_preview` to hand a human a preview link before anything goes live. That is a real, first-class API — DARPA could manage every tag on all three containers without a browser.

Two hard prerequisites before DARPA can write anything:

1. **Wider scopes.** The service account currently has only `tagmanager.readonly` (proven by the 403 above). Writing needs `tagmanager.edit.containers` + `tagmanager.edit.containerversions` + `tagmanager.publish`.
2. **A GTM user grant.** Scopes are necessary but not sufficient: the service account must be added as a **user on each account/container** with publish permission (a human does this once in the GTM UI, or via `user_permissions.create` once we hold `manage.users`). Today it is a read-only member.

Governance note worth carrying into the design doc: because publishing is a single API call with no approval gate, a "DARPA writes Ads configs" design that also lets DARPA publish tags is a materially larger blast radius than one that drafts + previews and leaves the publish click to a human. `bulk_update` and `combine` exist too, which means one bad script can rewrite dozens of entities atomically.

---

## 5. Critical integration facts

**5.1 How the snippet is installed.** Not in the theme, not Site Kit, not GTM4WP. On all three of our brands the container is injected by the **Complianz GDPR Premium** WordPress plugin, inline in `<head>`, wrapped in a consent category:

```html
<!-- Statistics script Complianz GDPR/CCPA -->
<script data-category="functional">
  (function(w,d,s,l,i){...})(window,document,'script','dataLayer','GTM-T6SX446');
  const revokeListeners = [];
  window.addRevokeListener = (callback) => { revokeListeners.push(callback); };
  document.addEventListener("cmplz_revoke", function (e) {
    cmplz_set_cookie('cmplz_consent_mode', 'revoked', false); ...
```

Three consequences that matter to DARPA:
- **The container is gated on the "functional" consent category.** If a visitor refuses functional cookies, `gtm.js` never loads and *nothing* fires — not analytics, not the booking-embed helper. Analytics sitting behind "functional" rather than "statistics" is an unusual choice and worth a question to whoever configured Complianz.
- **No `<noscript>` iframe** on the three of ours (Coastal has one). JS-disabled visitors are simply not tracked — low impact, but it is an asymmetry.
- **Consent Mode v2 is not implemented anywhere.** There is no `gtag('consent','default',…)`, no `consent_mode` signals in any page, and the container's tags all carry `consentSettings.consentStatus = "notSet"` (SBAC: *all 37*; IK's Meta tag likewise). Consent is being handled by the plugin switching the whole container on/off, which is a blunter instrument than Google Consent Mode and gives Google no signal to model. As of 2024 Google requires Consent Mode v2 for EEA ads personalisation — this is a live commercial risk, not just a data-quality nit. WT and IK are the partial exception: they each ship a Complianz *template tag* firing on `Consent Initialization - All Pages` (built-in trigger `2147479572`) and fire GA4/Meta on `cmplz_event_statistics` / `cmplz_event_marketing`; SBAC has neither.

**5.2 The version / publish model.** Each container has exactly one workspace (the draft). `create_version` freezes the draft into an immutable numbered version; `publish` points the **Live** environment at a version; `set_latest` moves the **Latest** environment; `versions.undelete` exists, so nothing is truly unrecoverable. Volume observed: 51 versions for SBAC (since 2020-02-13), 22 for WT (since 2020-03-24), 9 for IK (since 2024-08-13). Because versions carry no timestamp in the API (§3.8), **we cannot answer "when did this change" from the API** — only "what is in it".

**5.3 Environments (live vs preview).** All three containers have the same trio: `Live` (currently published version), `Latest` (newest created version), and a `workspace`-type **Preview** environment with a persistent `authorizationCode` — SBAC's dates from 2020-02-13, WT's from 2022-04-26, IK's from 2024-08-15. Those preview codes are long-lived, meaning anyone holding an old preview link can still inject the container against staging. Worth rotating if those links ever went outside the team (`environments.reauthorize`).

**5.4 GTM as the single control plane — and its limit.** Will's position is that GTM should be where all tracking is managed. The audit supports it on three of four brands: there is no hardcoded GA4, Meta or Ads snippet on clientco.com, winetours-santabarbara.com or islandkayaking.com — every vendor is inside a container, and one container (SBAC) already serves three brands' GA4 streams. That is exactly the centralised model DARPA wants to program against. Two limits to state plainly in the design doc: (a) GTM manages **tags, not data** — it has no idea what a booking is worth, so "manage all tracking in GTM" is not the same as "manage all measurement in GTM"; (b) the fourth brand is outside the model entirely, and Coastal's PixelYourSite stack means its Meta/TikTok/OpenAI conversions are being sent by the plugin directly, bypassing GTM and therefore any DARPA logic.

**5.5 The site → clientco seam.** The booking engine is a **separate origin** (`*.clientco.net`). GTM on the marketing site cannot read into it; the only reason the purchase event exists in GA4 at all is that clientco itself pushes `purchase` into `dataLayer` and GTM picks it up and re-routes it per brand (§2.5). That data carries `item_names` and `pageUrl` — **no customer ID, no booking number, no gclid**. This is the precise hole the DARPA pipeline exists to fill, and it is a hole inside Google's own plumbing, not something a tag can be added to fix.

---

## 6. Custom DARPA pipeline vs native Google linking

The honest framing first: **most of what the brief calls "our system vs Google" is not actually a choice.** The conversions have to arrive in Google Ads through Google Ads' own API or its native import either way; GA4's raw event data is already available natively in BigQuery for free; and daily automation already exists natively as Ads scripts and portfolio bid strategies. The real question is narrower and more defensible: **where does Google's native chain have no data, and therefore no way to make the decision?**

### 6.1 Person-level LTV via clientco (clientco) — *native cannot see this*

Google sees a `purchase` event with a value. It does not see that the person who booked a $95 kayak tour in March came back in July with four family members, bought a gift certificate in December, and no-showed once. That history lives in clientco's reservation records, which we hold a clientco token for.

The defensible version of this claim is *not* "Google can't take a value" — Google Ads absolutely can bid on value, and enhanced conversions for leads will accept an uploaded, hashed, per-lead value. The defensible claim is: **someone has to compute LTV, and Google has no access to the bookings to compute it from.** clientco is the only source of repeat-booking history, refunds and no-shows, and it is per-customer, not per-click. So the pipeline is not competing with Google's conversion import — it is manufacturing the number that conversion import would consume. That is a genuinely non-substitutable role, and it is the strongest argument in the deck.

### 6.2 Cross-brand — *real, but the native workaround must be named*

Four brands, four GA4 properties, four containers (one of which we cannot even read). Native linking is per-property and per-account: GA4 audiences flow to the linked Ads account, conversions flow to the linked account, and nothing joins Wine Country Tours' customer to clientco's. A person who does a wine tour and then a kayak tour is two unrelated users to Google.

The honest caveat: **GA4 → BigQuery export plus a `UNION ALL` across the four property datasets is the native-adjacent path to the same table**, and it is free. The custom pipeline's claim should therefore be "we need a cross-brand warehouse and identity resolution, and we would be building that on top of BigQuery anyway" — not "native can't do cross-brand." What native genuinely cannot do is the *write-back*: express a cross-brand decision (e.g. "this searcher has already bought twice at another brand, don't pay again for the same person") as a bid or audience without someone coding it.

### 6.3 Daily automation vs quarterly manual — *partly true, needs sharpening*

Native automation is not quarterly. Google Ads scripts, automated rules, portfolio bid strategies and tROAS all run continuously, and Smart Bidding re-optimises every auction. Claiming "native is manual" would not survive a Dec 3 review.

What is genuinely missing natively is **business-constrained automation**: don't raise bids on a departure that is sold out; shift budget toward the tour with open seats and the best margin this week; pull spend when the weather cancels the whole weekend. Google has no idea how many seats are left on the 9am Scorpion Anchorage departure — that is clientco data again. So the defensible claim is not "daily vs quarterly" but **"capacity- and margin-aware pacing, which native bidding structurally cannot express."** (Google's conversion value rules cover location/device/audience adjustments — not inventory.)

### 6.4 The site → clientco attribution gap — *URL params genuinely cannot close it*

Three independent reasons: (a) the booking completes on `clientco.net`, a different origin, so the marketing site's `client_id`, `_ga` cookie and `gclid` do not follow the user across unless clientco persists them; (b) GTM cannot read a cross-origin iframe's DOM, so no tag on our side can observe completion; (c) clientco's own `purchase` push (§2.5) carries items and pageUrl but **no customer identity and no booking ID**, so even the event that does arrive cannot be joined to a booking record.

The custom pipeline can close this the way native cannot: it holds both sides — GA4/Ads identifiers on one side, and the clientco reservation with customer email, tour, date and amount on the other — and can reconcile on timestamp + tour + amount, then write the joined value back. Note the honest limit: enhanced conversions for leads would close *most* of this gap **if** clientco's checkout captured and preserved the `gclid`. It does not expose such a field, which is why we end up at clientco reconciliation. This is the most technically defensible of the five points.

### 6.5 A GUI the office can see and steer — *a product argument, not an API one*

Real and non-trivial: GA4 and Google Ads UIs are per-product and per-account, use Google's vocabulary (not "departures", "seats", "margin"), and offer no view that combines "what we spent" with "what we sold and what it cost us". A single pane across four brands, in the office's own terms, with a human able to steer, is worth building. But it should be argued as **product value**, not as an API capability — anyone can build a dashboard on top of Google's APIs, and native Looker Studio exists.

### 6.6 Where native wins outright — say this out loud

| Capability | Native | Our pipeline |
|---|---|---|
| GA4 → Ads conversion import & audience sharing | Yes — zero code, officially supported, maintained by Google | We would be re-implementing it, worse |
| Raw event-level data | GA4 → BigQuery export, free, daily + streaming, schema maintained | Duplicating it adds cost and drift risk |
| Attribution & auto-tagging | `gclid`/`gbraid` capture, modelled conversions, Consent Mode modelling | Cannot beat it; must not break it |
| Bid optimisation | Smart Bidding, tROAS, portfolio strategies, value rules | Should not try to out-optimise Google's auction model |
| Daily automation | Ads scripts + automated rules | Only wins where inventory/margin data is the constraint |
| Operational risk | No VM, no uptime, no PII store, no key rotation, no API deprecation to chase | Every one of those becomes ours |
| Compliance surface | Enhanced conversions hashes client-side; data stays in Google | Person-level LTV on our VM = PII custody, retention policy, breach exposure |

**Recommendation for the design doc.** A hybrid, and say so plainly: keep native linking for conversion import and audience sync; use **BigQuery as the warehouse** (native export, not a custom collector); build the custom pipeline *only* for the two things native structurally cannot do — the **clientco↔GA4 identity/booking join that produces LTV and margin-aware pacing signals**, and the **cross-brand write-back decision layer**. Everything else should ride Google's own rails. That framing is defensible in a review because it concedes the plumbing to Google and stakes the build on data Google does not have.

---

## 7. Blockers and gaps

**Blocking, must be resolved before Dec 3**

1. **clientco's container is inaccessible.** `GTM-T9L9TK3` is installed on clientco.com but is not in any account this service account can see (`404 "Not found or permission denied"`). The brief's premise that Coastal has no GTM container is incorrect. Someone must establish who owns that account (likely a previous agency) and either grant access or accept that brand 4 is out of scope for phase 1. Coastal's tracking is also plugin-based (PixelYourSite Pro, incl. server-side CAPI), so it cannot be managed through GTM even with access — it would need a migration decision.
2. **Cannot audit who has access.** `user_permissions.list` returns `403 ACCESS_TOKEN_SCOPE_INSUFFICIENT` under `tagmanager.readonly`. If the office's question is "what did the previous SEO people leave behind and who can still touch it", we need `tagmanager.manage.users` — a scope widening, which is a decision, not a task.
3. **No consent story for ads.** No Consent Mode v2 on any of the four sites, and GTM is gated on the *functional* category rather than statistics/marketing. Until this is fixed, conversion modelling and EEA/California ads personalisation are impaired, and any LTV-based bidding DARPA ships inherits the defect. Also inconsistent across brands: SBAC has no Complianz template tag or consent-init trigger at all, while WT and IK have both.

**Non-blocking, but should be on the work list**

4. **Dead tag: form submits are not tracked.** SBAC tag 24 + trigger 23 depend on `gtm4wp.contactForm7Submitted`; GTM4WP is not installed on any site. Every contact-form enquiry on the main brand is invisible to GA4 today. (Fixing this would be a *change* — out of scope for this audit.)
5. **Legacy Ads tags.** Three conversion mechanisms for `1071254412` in one container, two of them 2012-era (`pagead/conversion.js`, `_googWcmGet`). They will keep "working" until Google retires the endpoints, then break silently.
6. **No change audit trail.** GTM's API exposes no version timestamps and no `who`; no entity has a `notes` field set. Any "audit of previous SEO work" has to be inferred from content, as done in §2.4 — we cannot produce a dated timeline from the API.
7. **No structure for scale.** One workspace per container, no folders, no zones, no naming convention. DARPA writing tags programmatically into a flat 37-tag workspace will become unmanageable fast; folders/zones and a naming scheme should be agreed before automation starts.
8. **Write access not provisioned.** Read-only token today. Writing needs `edit.containers` + `edit.containerversions` + `publish` scopes **and** a GTM user grant with publish rights on each account. That grant is a human action and should be tracked as a dependency, not assumed.
9. **Publish blast radius.** `publish`, `bulk_update` and `combine` are single API calls with no approval gate. The design should decide up front whether DARPA may publish, or whether it drafts + `quick_preview`s and a human clicks publish.
10. **Stale preview environments** from 2020/2022/2024 with live `authorizationCode`s — rotate via `environments.reauthorize` if those links ever circulated.

**Method note / limitations.** All findings come from the TagManager v2 API and a single fetch of each site's homepage HTML. Homepage-only inspection means site-side claims (e.g. "tag 15 is dead") are confident for the homepage but not proven for every template; any tag-level "unused" finding is a static reference analysis (no tag references it), not proof it has never fired — GTM offers no such proof. Figures are a 2026-11-16 snapshot.

---

### Appendix — reproducible commands

```bash
# token (readonly)
python3 mint_token.py --key key.json --scope https://www.googleapis.com/auth/tagmanager.readonly

# enumerate
curl -H "Authorization: Bearer $T" .../tagmanager/v2/accounts
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers/30626501/workspaces
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers/30626501/workspaces/52/tags
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers/30626501/workspaces/52/triggers
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers/30626501/workspaces/52/variables

# state / history / install
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers/30626501/versions:live
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers/30626501/version_headers?includeDeleted=false
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers/30626501/environments
curl -H "Authorization: Bearer $T" .../accounts/6000561349/containers/30626501:snippet

# the access gap
curl -H "Authorization: Bearer $T" ".../accounts/containers:lookup?tagId=GTM-T9L9TK3"   # 404
curl -H "Authorization: Bearer $T" .../accounts/6000561349/user_permissions              # 403 scope

# API surface
curl https://www.googleapis.com/discovery/v1/apis/tagmanager/v2/rest
```

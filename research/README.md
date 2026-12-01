# DARPA — Research

## What we're building

Read **GA4 → BigQuery**, **Google Ads**, **Meta**, and **clientco (bookings)** → run it through a **self-adjusting budget model** → write the **Google Ads** and **Meta** settings automatically. The goal is the same one everyone in the room shares: more margin out of every ad dollar. *(Full picture: `architecture.md`.)*

> **Architecture:** READ — GA4 (→ BigQuery), Google Ads, GTM, Meta, clientco (bookings + margin). WRITE — Google Ads + Meta (both verified).
>
> ⚠️ **FINAL-SALE TRACKING = clientco, NOT GA4.** GA4 never fires a `purchase` event (its funnel stops at `begin_checkout`) — it is a traffic/funnel signal only. The only source of *what actually sold* + revenue is **clientco (clientco)**. The model is **self-adjusting (online learning)** — it updates as new data arrives instead of returning a fixed answer. See `architecture.md`.

---

## Where DARPA fits (next to Google's tools, not instead of them)

Google's free tools already get us a big chunk of the way — GA4 plugs straight into Google Ads and adjusts bids automatically, and that's live on all four brands today. The pipeline isn't here to replace any of that. It's the layer that covers the few things those tools were never built to do. Here's the full picture, with the numbers.

### What's already working (and stays)

- Google already links GA4 to Google Ads **for free**, across all four brands, in one Ads account (`REDACTED`).
- Google's bidding is genuinely great at the **second-by-second stuff** — it sees the auction, the device, the time of day, and reacts instantly. We're never going to beat that, and we don't want to.
- **That stays exactly as it is.** It's doing its job.

### Where there's money left on the table (and where we plug in — v1)

**1. Seeing all four brands as one business.**
The brands already share one Ads account, but GA4 keeps them in four separate silos you can't view side by side. When **clientco hands 446 visitors / $219 to Adventure Co** (8.5% of its traffic), that's money moving inside the family that nobody can currently see. One view across all four means we stop accidentally competing with ourselves.

**2. Moving budget to where it actually pays off.**
Google's free link optimizes bids *inside* a campaign, but it doesn't tell us which brand or channel to shift money toward. The pipeline uses **media-mix modeling + online learning** (a model that updates as results come in) to turn **GA4 revenue + Google Ads + Meta spend** into per-channel return, then reallocates the budget so each dollar goes where it returns the most. All from data we already have.

**3. Catching setup drift before it costs us.**
Google optimizes whatever settings it's given — it just won't ring an alarm if those settings have gone stale. A quick read found a few worth tidying: three "conversions" priced at **$500/$300 that haven't fired once in a year**; **Wine Tours counting 4,197 page views as "conversions"** (92% of its total); **clientco's personalization switched off**. Nobody set out to do any of that — it just crept in. A nightly check catches it automatically.

**4. From quarterly to daily.**
Ad settings get touched by hand about once a quarter today — not because anyone's dropping the ball, just because that's the cadence. The pipeline reads all four brands every night and has a fresh suggestion ready before the office opens. Same team, more turns at bat.

### clientco — now a core input (was deferred, now in scope)

The booking system (clientco) holds the real bookings and the real margin per booking — the thing goal #1 is about. It is now a first-class READ input (bookings + revenue + margin → BigQuery), alongside GA4, Google Ads and Meta.

This unlocks the two items previously deferred:
- **Person-level lifetime value** — matching which customers come back, now possible because clientco ties each booking to a customer.
- **Closing the checkout loop** — tying each ad all the way to the exact booking (site → clientco handoff), now possible end-to-end.

Open question to resolve before building: does clientco expose an API / export / webhook, or is it manual-only?

### The bottom line

Google's tools are already making us money — we keep every bit of that. v1 adds the one thing they were never built to do: **see all four brands at once and move budget to where it returns the most.** More margin, for everyone.

*(Full detail and raw API evidence live in `ga4/`, `gtm/`, `google-ads/`, and `meta/`; the data-layer + self-adjusting-model decision is in `architecture.md`.)*

---

## Why this repo exists

Before we build, two questions decide everything:

1. **What can we actually READ?** — what data GA4 and GTM give us today.
2. **What can we actually CONTROL?** — what Google Ads settings we can change from code.

Read first, build later. Nothing here touches or changes production.

## Directories

| Directory | What's in it |
|---|---|
| `ga4/` | What's set up, what data we can pull, API proof. |
| `gtm/` | What's set up, what we can manage, API proof. |
| `google-ads/` | What's set up, what we can control, API proof. |
| `meta/` | Facebook/Instagram ads: spend, the pixel conversion funnel, audiences — API proof (v2 source, now readable). |

Each holds a detailed read-only research report written by an engineer. `architecture.md` (repo root) is the full architecture — the data layer, the self-adjusting model, and the open-source options.

## Ground rules

- **Read-only.** No changes to live campaigns, tags, or tracking until the design doc is approved.
- Every report includes a **custom-pipeline vs native-Google** section: what our own system adds on top of what Google's built-in tools already do.

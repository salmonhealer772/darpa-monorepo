# DARPA — What We Have, in Plain English

**Date:** 2026-11-21

*(This is the plain-English companion to the full System Design Document. For exact table names, row counts and schemas, see `nov20-SYSTEM-DESIGN-DOC.md`.)*

## What DARPA is

A system that pulls the company's ad, website, and **booking** data into **one place**, so the office can finally see — in a single view — which ad dollars actually turn into **margin** (real profit per sale, not just "a sale happened"). Right now it does the **reading** half. The "automatically move money to the winners" half is designed but not built yet.

## What exists today

**1. What we built (the data pipeline).** Four small programs run every hour and copy data into a Google database (BigQuery):

- **Google Ads** — what's being spent, per campaign.
- **Meta** — Facebook/Instagram ad spend (off for the winter — that's a deliberate seasonal pause, and part of DARPA's job is to change it).
- **Google Analytics (GA4)** — who visits the four websites (traffic only, not sales).
- **clientco** — the real bookings and the real money from them (the booking system's own ledger).

**2. What the office already had (before us).** The actual ad accounts, website tracking, and booking system the office set up by hand:

- The **Google Ads** account.
- The **Meta** ad account.
- **GA4** for the four websites.
- **Google Tag Manager (GTM)** — the thing that fires the tracking pixels on the sites.
- **clientco** — the booking system where a sale actually completes.

## The headline numbers

- Ad spend over 3 years: **Google ~$89,000**, **Meta ~$24,000** (summer-only).
- The four brands: **clientco**, **clientco Co (clientco)**, **clientco**, **clientco**. (Adventure Co is the parent of the other three.)
- What the company sells: **26 tours** (kayaking, wine, surf, rock climbing…) and **92 retail products**.

## The single most important thing we found

**GA4 doesn't actually see a sale.** When someone books, the checkout finishes on **clientco's** website, not ours — so Google Analytics never records the "purchase." On a day when clientco recorded **3 real bookings**, GA4 recorded **zero** purchases. That means:

- **GA4 is a traffic counter** — great for "who visited, and from where," useless for "what actually sold."
- **clientco is the sales ledger** — the real bookings and the real revenue.

This one fact reshapes the whole system: **the money truth comes from clientco, not Google Analytics.**

## Where the money is hard to see right now (the honest gaps)

1. **Group and team sales are invisible.** The individual tours (kayaking, wine, etc.) flow through clientco fine. But the **group / team / school bookings** — often the biggest tickets — go through a quote form or email, never touch clientco's calendar, and **clientco has no online booking at all** (just a contact form). There's **no API into group sales today**, so that revenue is a blind spot.

2. **The $500 "team-building" value is our group-sales estimate — and it's worth keeping.** The one signal we *do* have for group sales is the **"Teambuilding Profiles" action** — every team-building form fill is a **group-sales lead**, currently valued at **$500 each** (that's where the "$65,000 of value" comes from — about 130 leads). That is **not a bug**; it's a reasonable stand-in, and honestly it may be the **best available system** we have for group sales right now. **The fix is to update that $500 number to what a group-sales lead is actually worth — not to throw the signal away.**

3. **Meta's spend can't be tied to a brand yet.** Google Ads can be matched to a campaign, but Meta's ~$24,000 just lands in the database with no brand attached. Until we build a shared key (most likely the customer's **email**), we can't answer the core question: *is a Meta dollar earning more or less than a Google dollar?*

## Things already spotted (documented, not acting on yet)

- **Wine Tours counts page views as "conversions."** 4,177 of its 4,502 "conversions" are just people looking at pages, not buying anything. We've flagged it and are leaving the live setup alone for now — it feeds Google's own bidding, and DARPA sidesteps it anyway (clientco = money, GA4 = traffic).
- **Meta's old purchase values are way off.** Two 2024 campaigns recorded each purchase at $145,000–$217,000 (it should be around $500).
- **No cookie-consent banner** on any of the sites — a privacy/legal item to close.

## What we can actually control (the write side)

Both ad platforms are now wired for **read AND write** — meaning we can change settings from code, not just look at them:

- **Google Ads** — budgets, bid targets, on/off, keywords, conversion values.
- **Meta** — campaigns, ad sets, ads, budgets, audiences.

We set the **constraints** and let Google/Meta's own auction do the second-by-second bidding — we don't (and shouldn't) replace that.

## What is NOT built yet

The **self-adjusting model** — the part that reads all this and automatically shifts budget to whichever channel returns the most margin — **is designed but not built**. This document describes what's live today.

## Glossary (plain English)

- **BigQuery** — Google's database where all the data lands.
- **Cloud Run job** — a small program that runs every hour and copies data in.
- **GA4** — Google Analytics 4, the website tracking (traffic only).
- **GTM (Google Tag Manager)** — the thing that fires tracking pixels on the websites.
- **clientco / clientco** — the booking system and its API; where a sale actually completes and the real revenue lives.
- **Margin** — the profit per sale (what the company actually keeps), not just the sale price.
- **Lead** — a person who's interested (e.g. a team-building form fill), not yet a paid booking.
- **Conversion** — an action Google counts as valuable (a booking, a form fill, a page view — not all of them are real sales).

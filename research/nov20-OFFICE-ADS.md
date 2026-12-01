# How clientco Is Spending on Ads Right Now

**Date:** 2026-11-20

## The short version

The company spends about **$83 a day** (roughly **$2,500 a month**) on Google Ads, across **8 live campaigns** for the four brands. **Meta (Facebook/Instagram) ads are paused for the off-season** — nothing has been spent there since September 30.

## The 8 campaigns that are live right now

| Campaign | Brand | Last 30 days | Bookings* | Cost per booking |
|---|---|---|---|---|
| Activities and Tours | clientco | $720 | 13 | $55 |
| Wine Tours | clientco Wine Country | $442 | 5 | $88 |
| clientco Tour Center | clientco | $347 | 1 | $347 |
| clientco Winery Tour | clientco Wine Country | $295 | 115 | $2.57 |
| Website traffic – Search (clientco) | clientco | $228 | 15 | $16 |
| clientco Website traffic – Performance | clientco | $183 | 44 | $4 |
| clientco.com | clientco | $150 | 0 | — |
| Outdoor Ed | clientco | $121 | 0 | — |
| **Total** | | **$2,486** | **193** | **$13** |

\* "Bookings" here is what Google counts as a *conversion* — note that some of these are page views, not real purchases (see the notes below). Treat the cost-per-booking numbers as approximate.

## Budget vs. actual

- The daily budget set across the live campaigns is **$153 a day**.
- They are actually spending about **$83 a day** — roughly **half (54%)** of what's available.
- Year to date (2026): **$29,800**.

## Where the money goes, by brand

| Brand | Last 30 days | Share |
|---|---|---|
| clientco | $1,371 | 55% |
| clientco Wine Country | $738 | 30% |
| clientco (clientco) | $228 | 9% |
| clientco | $150 | 6% |

## Meta (Facebook / Instagram)

**Paused.** All 35 Meta campaigns are turned off for the winter. The last day anything was spent was **September 30 ($44)**. Summer 2026 total: **$7,571**.

## A few things worth knowing

- **The winery tour is the bargain** — $295 for ~115 bookings (about $2.57 each).
- **The tour-center campaign is expensive** — $347 for roughly 1 booking.
- **Every search ad is on "broad match"** (Google picks who sees it), and only **50 keywords** have ever actually spent money out of 8,286.
- **Conversion tracking is set up correctly** (Google Ads ID `AW-1071254412`), with an 87% optimization score.
- **Two campaigns are spending with zero bookings**: clientco ($150) and Outdoor Ed ($121).

---

## How the spending actually gets configured (the software stack)

The short answer: **it's all Google's own automation. There is no third-party software, and our DARPA pipeline does not touch the spend side (that half isn't built yet).** The office sets a few knobs by hand in the Google Ads website; Google's machine-learning does the rest, in real time.

Every live campaign runs on **Google's "Smart Bidding"** — Google's AI decides, second-by-second, how much to bid and who to show each ad to:

| Campaign | Channel | Bidding mode | Plain-English meaning |
|---|---|---|---|
| Activities and Tours | Search | Maximize conversion value (shared strategy) | Chase the highest-*value* bookings; budget shared with one other campaign |
| Wine Tours | Search | Maximize conversions, target $110/booking | Chase bookings, aim for ~$110 each |
| clientco Tour Center | Smart | Target spend | Fully automated — Google picks everything, just spend the budget |
| clientco Winery Tour | Smart | Target spend | Same — fully automated |
| clientco (clientco) | Search | Maximize conversions, target $10/booking | Chase bookings at ~$10 each |
| clientco Website traffic – Performance | **Performance Max** | Maximize conversion value, target 114.9% return | Google runs it across Search/YouTube/Display/etc., chasing a ~115% return |
| clientco | Search | Maximize conversions | Chase bookings, no target |
| Outdoor Ed | Search | Maximize conversions | Chase bookings, no target |

### The three things doing the actual work

1. **Google Ads Smart Bidding** — the machine-learning layer that sets every bid and decides spend allocation in real time. This is the "software" that is actually spending the money. (Modes above: Maximize Conversions, Maximize Conversion Value, Target Spend, Target ROAS.)
2. **Smart + Performance Max campaign types** — Google's fully-automated campaign products. On these, Google also picks the keywords, audiences and placements, not just the bid. (Tour Center, Winery Tour are "Smart"; clientco Performance is "Performance Max".)
3. **The native GA4 ↔ Google Ads link** — Google automatically feeds the websites' conversion/revenue data back into its bidding (auto-tagging is on). Google closes the loop by itself; we don't have to wire anything.

### What the office actually does by hand

In the Google Ads website (the GUI), a person sets:
- the **daily budget** for each campaign (the $153/day total),
- the **campaign type** (Search / Smart / Performance Max),
- and the **targets** (e.g. "$110 per booking", "115% return").

That's it. Google's AI does everything else — bidding, placement, who sees the ad, when.

**Not doing it:** our DARPA pipeline (the "automatically move money to the winners" half does not exist), and there is no external tool like Birch/Magics in the stack. The spend is 100% Google-native automation with quarterly human knob-turning.

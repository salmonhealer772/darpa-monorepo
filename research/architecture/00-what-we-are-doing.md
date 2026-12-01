# What we are doing here

**DARPA** is the project name for clientco's ad-data pipeline. This is the functional picture — the "what", not the "how".

The shape of the whole thing is three legs: **READ → DECIDE → WRITE**. We read what happened, decide what to change, and write the change back into the advertising platforms.

## The problem

Four brands — Adventure Co, clientco (clientco), Wine Country Tours, clientco — share one office, one team, and one Google Ads account, but their data sits in three separate silos that can't be joined:

- **Website analytics (GA4)** knows visits and revenue, organized by brand.
- **Google Ads** knows spend, but only by campaign *name* — no brand attached.
- **Meta (Facebook/Instagram) ads** knows spend, but only at the account level — no brand, no campaign.

So the one question the business actually needs answered — *"for every dollar we spend across Google and Meta, what did it return, per brand?"* — can't be answered today.

## The three legs

### 1. READ — get everything into one place

Pull the three sources into a warehouse, on a schedule, joined under one "which brand is this" key. This is **built and running**.

### 2. DECIDE — turn "what happened" into "what to change"

A self-adjusting (online-learning / bandit) model that reads daily spend + revenue and shifts budget toward what's returning. This is **designed but not built yet**.

### 3. WRITE — push the change into the ad platforms

The output of the system: the two advertising APIs we write into — **Google Ads** and **Meta Marketing**. This is **designed but not built yet**, and it is a first-class part of the architecture, not an afterthought.

## The pieces and what each does

| Piece | Leg | What it does |
|---|---|---|
| **Loaders (3)** | READ | Three scheduled jobs — one per source — that pull data in every hour and merge it without double-counting. |
| **Warehouse** | READ | The shared brand list + the mapping that turns "campaign name" / "account id" into "brand" + one wide daily view joining the three sources. |
| **Watchman** | READ | An hourly check on the *data itself* (fresh? duplicates? missing days? a job that claimed success but wrote nothing?) and a checkable **OK / DEGRADED / DOWN** status. No email, no paging. |
| **Decision model** *(planned)* | DECIDE | The self-adjusting model that reads daily spend + revenue and shifts budget across brands and channels. |
| **Write surface** *(planned)* | WRITE | The two APIs we write into — Google Ads and Meta — the things we can actually control. |

## What we can control (the write surface)

This is the "export" — what the system outputs into:

- **Google Ads** — set campaign budgets, adjust bid targets (target-ROAS / target-CPA), turn campaigns on/off, manage keywords, and set conversion values. *(Write access verified and **live** — production read + write confirmed working 2026-11-20.)*
- **Meta** — create/update campaigns, ad sets, and ads, set budgets, and manage audiences. *(Write access verified and ready — token never expires.)*

The key move on Google Ads: we can compute a real lifetime-value number and write it in as the conversion value, so Google bids on *customer value*, not just first-booking revenue.

## How the data flows

```
READ                          DECIDE                     WRITE
website (GA4) ─┐
Google Ads ────┼──► warehouse ──► decision model ──► Google Ads API  (budgets, bids, on/off)
Meta ──────────┘                    (bandit)           Meta Ads API   (campaigns, budgets)
                 │
                 └──► watchman ──► OK / DEGRADED / DOWN
```

## Where we are

- **Done (live):** READ — all three sources ingest hourly; the warehouse joins them; the watchman reports status.
- **Live access:** both write surfaces are unlocked — Google Ads production read + write confirmed working, Meta write verified and ready. Full spending and configuration control on both platforms, right now.
- **Next:** DECIDE + WRITE — build the model and the program that actually move budget. *(The *capability* to write is live; the code that uses it isn't built yet.)*

## Honesty rules baked into the design

1. **Meta is held as "unallocated."** Its data is account-level only — there's no honest way to split it by brand today. We show an "unassigned" bucket rather than guess.
2. **Some campaigns stay "unallocated" too.** "clientco Tour Center" (~$12k) is a storefront nobody can identify. We don't guess a brand and put real money in the wrong column.
3. **Raw website-event history is forward-only.** GA4's raw export can't be backfilled; the gap is recorded in a ledger as a known fact, not papered over.
4. **"Job finished" ≠ "data landed."** The watchman measures the data, not the exit code — a job can report success every hour while writing nothing.
5. **We don't replace Google's or Meta's auction.** Their bidding engines are better at the per-auction math than we ever will be. We set the constraints and values (budgets, targets, which conversions matter); they do the auction.

## Why it matters (in dollars)

- Google Ads was double-counting ~$3,000 of spend (269 duplicate rows) — fixed.
- Meta was missing ~$3,900 across 61 days it never re-fetched — recovered.
- Two brands' website data wasn't flowing into the warehouse at all — now flowing.
- The point isn't the plumbing; it's **more margin out of every ad dollar**, by seeing all four brands as one business and moving budget to where it returns.

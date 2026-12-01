# 08 — Write surface (Google Ads + Meta — the output)

This is the **output** leg of the system: the two advertising APIs we write into. It is designed but **not yet in production** — documented now because it is a first-class part of the architecture, not an afterthought.

## Why it's part of the architecture

READ and WATCH are useful, but the whole point of DARPA is to **close the loop**:

```
read what happened  ──►  decide what to change  ──►  write the change back into the ad platforms
```

Without the write surface, the system is a reporting tool. With it, it's a control system — and that's the difference between "here's what our spend did" and "we moved the money."

## Google Ads — what we can control

Write role **verified and live** (2026-11-20): production read returns real campaigns, and a `validateOnly` dry-run mutate returned success. The earlier Test-only access-level blocker is **resolved** — the project now has production (Explorer) access, so both read and write work.

| Control | What it does |
|---|---|
| **Budgets** | set / change a campaign's daily budget. |
| **Bid targets** | target-ROAS, target-CPA, maximize-conversions / maximize-conversion-value targets. |
| **Campaign on/off** | enable, pause, or remove a campaign. |
| **Keywords** | add, pause, or re-bid keywords. |
| **Conversion values** | set the value Google optimizes toward. |
| **Conversion selection** | point a campaign at the specific conversions that matter. |

The high-leverage move: Google optimizes on whatever conversion *value* we give it. We can compute a real lifetime-value number (from the booking system) and write it in as the conversion value — so Google bids on customer value, not first-booking revenue. That is the single thing that turns "conversion volume" into "value of customer acquired."

## Meta — what we can control

Write scope (`ads_management`) **verified and ready** — an invalid-create probe returned a *validation* error, not a permission error. Nothing is blocking production writes.

| Control | What it does |
|---|---|
| **Campaigns** | create, update, pause, change objective/status. |
| **Ad sets** | budget, targeting, schedule, status. |
| **Ads** | create / update creative. |
| **Audiences** | custom audiences (e.g. built from email lists). |

## The loop this completes

```
READ (daily spend + revenue)  ──►  DECIDE (bandit shifts budget)  ──►  WRITE (Google Ads + Meta)
        ▲                                                                        │
        └─────────────────── observe the result next cycle ──────────────────────┘
```

## Honest boundary

Google and Meta keep the auction. We are **not** re-implementing their bidding engines — that would be a losing trade. DARPA sets the **constraints and values** (budget ceilings, ROAS/CPA targets, which conversions matter, when to pause), and their native bidding does the per-auction math. DARPA is the decision-and-ledger layer *above* the auction, not a replacement for it.

## Current status

| Leg | State |
|---|---|
| READ (ingest + warehouse + watchman) | ✅ live |
| DECIDE (self-adjusting model) | ⏳ designed, not built |
| WRITE — Google Ads | ✅ live (production read + write verified 2026-11-20) |
| WRITE — Meta | ✅ live (write scope verified; token never expires) |

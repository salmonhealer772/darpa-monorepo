# clientco — Everything We Sell: Tracking + Revenue + Contribution Margin

> The tracking matrix — what clientco sells, whether it's tracked in clientco, what revenue it produces, and its **contribution margin** (revenue minus the per-unit cost of running that tour).

## The method (industry standard — Tourpreneur / BeaconPoint)

**Contribution margin** = (revenue − **variable** cost) ÷ revenue.

- **Variable (per-unit) cost** = guides · ferry · winery fees · food · gear · permits · NPS royalty. These scale with each trip you actually run.
- **Overhead** (manager, admin salaries, rent, marketing, insurance) is **not** per-tour — it's covered by the company's **20.3% net margin** (2023 P&L: $1.08M net on $5.34M revenue).
- Average ran-tour size is **capped at 8** (the cost-sheet max).

```mermaid
flowchart TD
    Rev["Revenue<br/>headcount × price-per-person"] --> CM["CONTRIBUTION MARGIN<br/>(revenue − variable cost) ÷ revenue"]
    Var["Variable per-unit cost<br/>guides · ferry · winery · food · gear · permits · NPS royalty"] --> CM
    CM --> Net["Net margin 20.3%<br/>covers overhead + profit"]
```

## Contribution margin, ranked (the 11 bookable trips)

```mermaid
xychart-beta
    title "Contribution margin % by tour"
    x-axis ["Ferry", "Funk Zone", "Wine Shuttle", "Wine Tour", "Surf 2hr", "Surf Day", "Sea Caves", "Harbor", "SUP", "Sunset", "Gaviota"]
    y-axis "margin %" 0 --> 70
    bar [7, 21, 22, 22, 23, 33, 43, 56, 56, 58, 66]
```

## Everything we sell

| What we sell | Track | Revenue | Avg booking size | Avg ran-tour size | Contribution margin |
|---|---|---|---|---|---|
| Gaviota Coast Kayak Tour | YES | totalCost | 1.8 | 5.8 | **56%** |
| Sunset Kayak Tour | YES | totalCost | 2.3 | 4.3 | **58%** |
| Harbor Wildlife Kayak Tour | YES | totalCost | 2.7 | 5.5 | **56%** |
| Stand Up Paddle Lesson | YES | totalCost | 4.0 | 4.0 | **56%** |
| Adventure Sea Caves Kayak Tour | YES | totalCost | 2.3 | 8 | **43%** \* |
| Surfing Lesson Full Day | YES | totalCost | 1.0 | 2.0 | **33%** |
| Funk Zone Wine & Food Walking Tour | YES | totalCost | 3.0 | 3.9 | **21%** |
| Santa Ynez Wine Tour | YES | totalCost | 2.2 | 3.5 | **22%** |
| Wine Country Shuttle | YES | totalCost | 3.3 | 3.6 | **22%** |
| Surf Lesson (2hr) | YES | totalCost | 1.7 | 1.7 | **23%** |
| Ferry Ticket (Round-Trip) Scorpion | YES | totalCost | 2.5 | 8 | **7%** |
| Private Custom Wine Country Tour | YES | totalCost | 7.7 | 8 | — |
| Private Adventure Sea Caves Kayak Tour | YES | totalCost | 7.3 | 7.3 | — |
| Private Sunset Kayak Tour | YES | totalCost | 4.0 | 4.0 | — |
| Private Santa Ynez Wine Tour (OTA) | YES | totalCost | 4.0 | 4.0 | — |
| Guide Gratuity (fee) | YES | totalCost | 2.4 | 2.4 | — |
| Private Harbor Wildlife Kayak Tour | YES | totalCost | — | — | — |
| Private Gaviota Coast Kayak Tour | YES | totalCost | — | — | — |
| Private SB Wine & Food Walking Tour | YES | totalCost | — | — | — |
| Cupcake and Wine Tour | YES | totalCost | — | — | — |
| Private Wine Country Shuttle | YES | totalCost | — | — | — |
| Private Surf Lesson (2hr) | YES | totalCost | — | — | — |
| Private Surfing Full Day | YES | totalCost | — | — | — |
| Private Stand Up Paddle Lesson | YES | totalCost | — | — | — |
| Rockclimbing | YES | totalCost | — | — | — |
| Shipping / Lost Item Fee | YES | totalCost | — | — | — |
| Sunscreen / lip balm / skincare | YES | product | — | — | — |
| Sunglasses (polarized / non / kids) | YES | product | — | — | — |
| Dry bags + phone pouches | YES | product | — | — | — |
| Water bottles (Nalgene / steel) | YES | product | — | — | — |
| ID Guides (birds/whales/fish/etc) | YES | product | — | — | — |
| Apparel (sun shirts, hats, shoes) | YES | product | — | — | — |
| Gratuity SKUs | YES | product | — | — | — |
| Misc (first aid, stickers, snacks) | YES | product | — | — | — |
| Team Building Programs | QUOTE-ONLY | none | — | — | — |
| Group Excursions | QUOTE-ONLY | none | — | — | — |
| Educational / School Groups | QUOTE-ONLY | none | — | — | — |
| Large Group / Private Group Tours | QUOTE-ONLY | none | — | — | — |
| clientco | QUOTE-ONLY | none | — | — | — |

## Missing tours (in clientco + P&L, should be added)

| tour | est. contribution margin |
|---|---|
| Discovery | ~41% |
| Ultimate | ~48% |
| Guided Snorkel | ~54% |
| Snorkel & Kayak | ~60% |

## Variable-cost source (office "Profitability by Tour Pricing Calculator")

- **Gaviota 66%** = "Haskells 2023" $161 + $1/guest @ $122
- **Harbor / SUP / Sunset** = "Fun Paddle" $121.34 single block (same 2hr harbor structure)
- **Santa Ynez Wine 22%** = "Wine Spring 2026" $415.97 + $78.76/guest @ $239
- **Wine Shuttle 22%** = "Wine Spring 2026" $415.97 flat @ $139
- **Funk Zone 21%** = "Wine Spring 2026" UWWT $174.60 + $70/guest @ $145
- **Surf 23% / 33%** = "Surf 2026" $184.57 (2hr) / $262.06 (full day)
- **Adventure Sea Caves 43%**\* = "CHI Profitability 2024" $499.55 variable (per-unit) @ 6 guests @ $219 + NPS royalty ~15%

> \* CHI (Adventure / Discovery / Ultimate / Snorkel) variable (per-unit) cost = the sheet's **"Cost to Run Tour" minus the Manager line** ($600, which is overhead not per-unit), plus the ~15% NPS park royalty. **43% is incl. NPS; ~59% before NPS.**
>
> "—" = 0 clientco bookings in the sample, or no cost source (private variants, retail COGS, group/quote-only).

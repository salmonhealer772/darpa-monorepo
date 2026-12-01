# Custom + Activate — who actually does it (the "empty box" is full of agencies)

**Date: 2026-11-22** · Research by the fleet (6 engineers, 6 angles), synthesized for DARPA positioning.

## The question this answers

DARPA's thesis is "custom + activate": build a custom data/measurement product per business, then *move their ad money* off that superior information (not just advise). Is anyone already doing this, or is the box empty?

**Answer: the box is not empty — it is full of ~17 firms, and every single one is a services firm (agency/consultancy), not a product company.** They deliver "custom + activate" with *people + media buying*, not a repeatable software/database product.

## The roster (grouped)

**Performance agencies with in-house data teams**
- **LGG Media** — revenue-attribution-first; builds tracking/revenue layer before any spend; $100K+/mo minimum.
- **Marketing Vallée** — RevOps rebuild + media as one P&L; ~$15K/mo retainer floor.
- **AdsRunner** — in-house measurement platform, productized end; $50K/mo ad-spend minimum.
- **Adwyre** ⚠️ — creative-data hybrid; self-reported facts don't cohere (founded 2026, "$2.4B spend since launch"); treat as an archetype, not a verified vendor.

**Done-for-you / white-glove analytics**
- **Power Digital** — `nova` platform (Snowflake) + media; "$10m+ annual revenue" client bar.
- **Tinuiti** — `Bliss Point` patented measurement + media; $4B under management.
- **fifty-five** — bespoke data products + media ops; strongest "custom build" case.
- **Wpromote** — `Polaris IQ` (BigQuery/Looker) + media; $3B guided.

**CDP / warehouse implementers who run media**
- **PMG** — `Alli` OS + Forward-Deployed Engineering + media AOR; $7B+ media.
- **Journey Further** — custom ETL from a *booking system* + predictive model + Google Ads API bid adjustment (closest single analogue — see below).
- **Monks** (S4/MightyHive) — consulting + media activation + implementation in one P&L.

**MMM firms that also execute**
- **Ovative Group** — `EMRge` per-client MMM + media; $1B+ managed.
- **Horizon Media** — `Blu` per-client measurement + full-service media.

**AI media-buying / growth-engineering**
- **Common Thread Collective** — `Prophit Engine` per-client forecast + dedicated engineer + media.

**Enterprise dedicated-instance**
- **Epsilon** (Publicis) — PeopleCloud + Epsilon Digital programmatic.
- **Merkle** (dentsu) — Merkury + dentsu media (activation split across group).
- **Choreograph** (WPP) — bespoke data/tech + WPP media (activation split across group).

## Four patterns that fall out

1. **The moat is reconciliation, not the model.** LGG refuses to optimize until tracked revenue matches the client's bank account within 5%. Vallée rebuilds the CRM so the number the media team optimizes is the number the CFO reports. These firms sell exactly DARPA's premise — *platform ROAS is fiction; whoever owns the reconciliation owns the budget decision* — and it is market-proven.

2. **The build is people, not product.** The artifact (warehouse, model, dashboard) is client-specific and does NOT compound. Margin comes from headcount leverage + media fees. This is the services trap.

3. **Enterprise/mid-market only.** Minimums run ~$15K/mo (Vallée) → $50K/mo (AdsRunner) → $100K/mo (LGG). **Nobody serves a thin-spend client.** That whitespace is wide open.

4. **The build is the sales motion.** LGG and Vallée run a scoped diagnostic/rebuild *first*, then convert it into the retainer. The custom product is the wedge, not the deliverable.

## The closest single analogue: Journey Further

They built a **custom ETL that extracts from a booking system** (Boots Hearingcare), layered a predictive model on top, then **dynamically adjusted Google Ads conversion values/bids via the API** ("dynamically adjusted conversion values at the ZIP code level to optimise bookings"). That is DARPA's exact architecture — *booking ledger → custom data → ad activation* — delivered as an agency. It is proof the loop is real.

## Strategic read for DARPA

- The "custom + activate" category is real and fundable, but the incumbents are **agencies that scale with headcount and only serve enterprise**.
- DARPA's claim: **productize the custom-database layer** (per-client data instance, like InnerTrends productized the warehouse) **with activation wired in** (like these 17 agencies), so it compounds and can serve the thin-spend client the agencies ignore.
- Sharpened one-liner: *we are not "ads software" (shelf SaaS), not "just a database" (InnerTrends), and not an agency (these 17). We are the productized version of what the agencies sell as billable hours.*

## Honest caveats
- Nearly all pricing/minimums are unpublished ("unknown") — agencies don't post rate cards.
- Adwyre's self-reported facts are internally inconsistent; do not use it in any market-size model without independent verification.

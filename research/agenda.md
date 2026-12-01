# DARPA — Line items (Aidan + Matthew)

1. [DONE] System design doc of what you have RIGHT NOW (Aidan called this "step one")
   Document the as-built pipeline: the 3 input APIs → hourly Cloud Run loaders → BigQuery tables. Matthew explicitly asked for this ("I'd like to see that layout/architecture for the current system — we don't even have that").
   MUST ALSO include the systems Will + the office have already set up and are running right now — especially the live Google Ads configuration that is actively spending ad money (campaigns, budgets, targeting, the default GUI setup). We have API visibility into it; document it as-is, not just our own pipeline.

2. Competitor research — Birch + Magics (the two Chris screen-shared)
   What they offer, how they price (scales with spend), and their "value layer" — Birch's pitch is granular rules + AI-with-governance/overrides, vs. competitors who "throw the whole thing at AI."

3. [DONE] API capability discovery — the thing Dan kept hammering
   At a granular level: what can we actually control via the Meta Marketing API and Google Ads API? (budget allocation, targeting, bid strategy, campaign structure, scheduling, audience exclusions). This is what tells you what the "Linux box" is even allowed to do.

4. Build the visibility/dashboard layer FIRST (before any ad-config)
   Dan's two dashboards:
   - A — "where does my Google ad spend go, and how effective is it today" (spend → clicks → purchase → margin)
   - B — "who visits my sites" (visitor demo profile)

5. Pick the middle-layer software (the "Linux box")
   You floated Google Meridian / PyMC as candidates. Pick and justify it — that's the engine that reads BigQuery and drives ad config.

6. Full-pipeline system design doc (target state) → email to Bob + CK, then defend it at Wednesday's engineering meeting.

# The middle-layer engine — decision: PyMC-Marketing

**Date: 2026-11-22** · Agenda item #5 · Decision, not options.

## The pick

**PyMC-Marketing** (open-source, PyMC Labs, Python). Google Meridian is rejected for this use case.

## Why (specific to DARPA)

1. **Flexibility for a non-standard problem.** DARPA is not a standard MMM (geo / video / organic-search / brand lift). It is cross-channel *LTV* budget shifting joined to a *booking ledger*. PyMC-Marketing gives full control over model structure + priors; Meridian is a fixed, Google-flavored model that assumes the standard marketing case.
2. **CLV, not just MMM.** PyMC-Marketing ships BG/NBD + Gamma-Gamma lifetime-value models built in. The objective is lifetime value, so CLV is required — Meridian has no CLV layer.
3. **Flexible priors for the thin stream (revenue).** Spend + traffic is ~3 years deep — GA4 ≈1,101 days, Google Ads ≈1,101 days, Meta ≈462 spend-days — so the MMM half is NOT prior-dominated. The thin stream is clientco (the booking ledger / revenue), at 10 days, so the LTV/CLV join is prior-dominated until it accumulates or is backfilled. PyMC lets business priors carry that part; Meridian's fixed structure does not.
4. **Aimed-exploration budget optimizer built in.** PyMC-Marketing's optimizer moves a small slice of budget toward where the posterior is least certain — the right behavior while clientco (revenue) is still thin. Pure bandits (Thompson/UCB) "learn to earn, not to learn" and stop improving; aimed-exploration MMM beats them even at small scale. This supersedes the earlier "hand-rolled Bayesian bandit" idea.

## The honest caveat + phased plan

The spend + traffic data is **3 years deep — enough for a real MMM now.** The only thin stream is **clientco (revenue), at 10 days.** So the sequence is:

- **Now:** run the MMM on 3 years of spend → traffic/attribution; carry the LTV/CLV on priors until clientco accumulates (or is backfilled).
- **As clientco grows (or backfills):** graduate to full LTV-grade MMM + CLV on the same stack.

PyMC-Marketing is the one library that does both ends of that path. Meridian would only win if DARPA were doing standard Google geo/video MMM — which it is not.

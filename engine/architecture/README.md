# Engine architecture (design first, code second)

The place to work out the design of the 2 engine jobs BEFORE implementing them.

## The 2 jobs and the data flow
```
clientco (+ cost table)
   └─► [mmm-act · step 1: builder] ──► daily_contribution_margin (the MMM target)

daily_contribution_margin + daily_google_ads + daily_meta + daily_ga4
   + clientco_booking_google_ads_attribution  (calibration prior)
   └─► [mmm-learn]  (bi-weekly)  ──► fitted model (trace)

fitted model + live budgets
   └─► [mmm-act]  (weekly, four steps in sequence)
         step 1 builder   →   daily_contribution_margin
         step 2 decide    →   decisions (approved)
         step 3 apply     →   Google Ads (shadow)
         step 4 eval      →   decision_outcomes (scoreboard)
```

## Open questions to resolve here (from SDD §13)
1. **Model identification** — can 9 campaigns be separated, or are they collinear? (fewer channels? priors?)
2. **Spend ceiling basis** — the real hard cap, on what measured basis?

## Design areas to write up before code
- [ ] Data contract for each step (input tables / output tables / columns) — cross-check SDD §8.
- [ ] The learn→decide handoff: what the trace/artifact is, where it is persisted.
- [ ] The apply shadow→live gate: exact rule + who flips it.
- [ ] The eval schema + how lift is computed per decision.
- [ ] The Dockerfile build context (shared src/ + per-job main.py) + deploy.sh.

## Related
- SDD: `system-design-doc-v1.md` (§6 engine, §8 contracts, §9 guardrails, §10 deploy).
- Per-job SDDs: [`learn-SDD.md`](learn-SDD.md) (learn) + [`act-SDD.md`](act-SDD.md) (act).
- Shared code: `engine/src/`.
- Jobs: `engine/jobs/`.

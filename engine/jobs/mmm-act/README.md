# mmm-act

The weekly "run the engine" job: executes the four engine steps **in order**, in one container, once a week. Runs WEEKLY.

## The four steps (in order)

1. **builder** — `contribution_margin_builder.py`: materialize `daily_contribution_margin` (the MMM target `y`).
2. **decide** — `decide.py`: load the fitted model, `optimize_budget`, clamp through guardrails, write `decisions` (`status=approved`).
3. **apply** — `apply.py`: claim approved `decisions`, re-clamp, write to Google Ads (SHADOW by default — never live until §10.2 signs off).
4. **eval** — `eval.py`: score each decision's lift into `decision_outcomes`; feed the shadow→live gate.

## Entry point
`main.py` — calls the four steps in sequence; each step is a function in `engine/src/`.

## Shared code it imports
`engine/src/` (contribution_margin_builder.py, decide.py, apply.py, eval.py, module.py, guardrails.py, campaigns.py, ads.py, bq.py)

## Design / architecture
See `engine/architecture/act-SDD.md` — the full SDD for this job.

## Status
STUB — scaffolded 2026-11-29. Logic not yet implemented.

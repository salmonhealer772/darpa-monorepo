-- darpa.decision_outcomes — the eval scoreboard (`act-SDD.md` §8, verbatim).
--
-- WHO WRITES IT: `src/eval.py` (step 4 of the act job), one scored row per
-- decision. `decide.py` does not touch this table; it only writes `decisions`.
--
-- RELEASE NOTE — schema divergence, flagged, not silently reconciled:
--   `src/eval.py` already carries an inline `OUTCOMES_DDL` whose column set is
--   a SUPERSET of the block below (it adds `metric`, `window_days`,
--   `pre_days`/`post_days`, the explicit control-arm columns, `lift_abs`, the
--   shadow columns `would_be_budget`/`projected_lift`/`projected_mpd_delta`,
--   and partitions/clusters on different keys). `eval.py`'s DDL is what the
--   code writes against today.
--   This file records the SDD §8 contract exactly as specified so the two are
--   visible side by side. Before the table is first created in production,
--   someone must decide which column set is authoritative — `eval.py`'s
--   insert path is the one that will actually run, so if it goes first the
--   statement below will be a no-op `IF NOT EXISTS` against a different
--   layout. This is a documentation conflict in the repo, not something
--   decide.py can resolve by guessing.

CREATE TABLE IF NOT EXISTS `darpa-pipeline.darpa.decision_outcomes` (
  decision_id STRING NOT NULL,
  campaign_id STRING,
  action STRING,
  applied_at TIMESTAMP,
  pre_window_start DATE,
  pre_window_end DATE,
  post_window_start DATE,
  post_window_end DATE,
  spend FLOAT64,
  contribution_margin FLOAT64,
  contribution_margin_per_dollar FLOAT64,
  control_campaigns ARRAY<STRING>,
  counterfactual FLOAT64,
  lift_estimate FLOAT64,
  lift_naive FLOAT64,
  incremental_contribution_margin FLOAT64,
  sufficient_data BOOL,
  verdict STRING,
  shadow BOOL,
  would_be_budget FLOAT64,
  projected_lift FLOAT64,
  evaluated_at TIMESTAMP,
  evaluator_version STRING
) PARTITION BY DATE(applied_at) CLUSTER BY decision_id;

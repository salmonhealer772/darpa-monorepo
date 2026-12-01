#!/usr/bin/env bash
# Create/replace the DARPA brand dimension, mapping tables and unified daily view.
# Run ON the darpa host (lima-ubuntu) as root, from anywhere.
#
#   bash apply.sh
#
# Idempotent: every file is CREATE OR REPLACE (tables) or a full INSERT that follows
# its own CREATE OR REPLACE, so re-running rebuilds the same objects. Run the whole
# script, never a bare INSERT file, or you will append duplicate dim rows.
#
# Read-only with respect to daily_ga4 / daily_google_ads / daily_meta: this script
# creates objects in the `darpa` dataset and never writes to the three source tables.
set -euo pipefail

KEY="${SA_KEY:-/srv/nov18/creds/clientco-marketing-key.json}"
PROJECT=darpa-pipeline
HERE="$(cd "$(dirname "$0")" && pwd)"

FILES=(
  01_dim_brand.sql
  02_dim_brand_rows.sql
  03_dim_ga4_property.sql
  04_dim_ga4_property_rows.sql
  05_dim_campaign.sql
  06_dim_campaign_rows.sql
  07_vw_daily_performance.sql
)

gcloud auth activate-service-account --key-file="$KEY" --project="$PROJECT" >/dev/null

for f in "${FILES[@]}"; do
  echo ">>> ${f}"
  bq query --project_id="$PROJECT" --use_legacy_sql=false --quiet < "${HERE}/${f}"
done

echo ">>> done: dim_brand, dim_ga4_property, dim_campaign, vw_daily_performance"

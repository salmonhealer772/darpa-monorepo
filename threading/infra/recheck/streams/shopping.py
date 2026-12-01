"""Shopping / Performance Max resources -> `google_ads.*`.

B5 of the 2026-11-28 stream expansion. Four resources, all read-only on the Ads
account:

  * shopping_performance_view          (ranged, day-keyed)  — Shopping spend/metrics
  * asset_group_signal                 (snapshot, no date)  — PMax audience/theme signals
  * asset_group_product_group_view     (ranged, day-keyed)  — PMax product-group metrics
  * product_group_view                 (ranged, day-keyed)  — Shopping product-group metrics

Everything goes through the frozen contract in `streams.framework`:

    Stream(name, table, mode, query, schema, merge_keys, days=30, defaults={})
    run_streams(streams)  ->  {name: rows}

`ranged` means the GAQL already carries `WHERE segments.date DURING LAST_{days}_DAYS`
(so the framework runs it once); `snapshot` means no date segment at all. The
framework adds `customer_id` and `last_seen_at` to every row and MERGE-writes on
`merge_keys`, so re-running a day is idempotent and never double-counts.

V23 FIELD REALITY (probed live against customer REDACTED on 2026-11-28)
------------------------------------------------------------------------
The dispatch brief listed `shopping_performance_view.product_id`,
`.product_title`, `.campaign`, `.ad_group` and `product_group_view.product_group`.
API v23 rejects every one of those as UNRECOGNIZED_FIELD — the only selectable
attribute left on `shopping_performance_view` and on `product_group_view` is
`resource_name`, so the product-level detail is simply not queryable any more.
Same for `asset_group_signal.audience`: v23 only exposes the nested
`asset_group_signal.audience.audience` (a bare `.audience` is "may not be used in
SELECT"). So each query below is the v23-legal form of the brief's intent:
resource key + metrics + date, with no field invented to match a dead spec.
Every query was executed live with the job's own identity before this was
committed; results are in the deploy report.

Account context for the empty product tables: the only PMax campaign in the
account is `clientco_Website traffic-Performance` (website-traffic objective, no
product feed) and there is one `asset_group_signal` row; with no retail Shopping
campaign there are legitimately zero product-group / shopping-performance rows in
the last 30 days. Empty here means "no such activity", not "broken query" — the
queries return HTTP 200.

Schema column names follow the shipped convention: the resource prefix
(`shopping_performance_view.`), `metrics.` and `segments.` prefixes are dropped,
and any remaining dotted path is flattened onto the bare name, so
`segments.date` -> `date` and `asset_group_signal.audience.audience` -> `audience`.
"""
from __future__ import annotations

import os

try:  # imported as `streams.shopping`
    from .framework import Stream
except ImportError:  # imported as a top-level module
    from framework import Stream

DATASET = os.environ.get("ADS_DATASET", "google_ads")

# `run_streams()` prefixes the project itself (`f"{project}.{stream.table}"`), so a
# stream's `table` is DATASET.table only — never project-qualified.
TABLE = f"{DATASET}.shopping_performance_view"
SIGNAL_TABLE = f"{DATASET}.asset_group_signal"
ASSET_GROUP_PRODUCT_TABLE = f"{DATASET}.asset_group_product_group_view"
PRODUCT_GROUP_TABLE = f"{DATASET}.product_group_view"

DAYS = 30

SHOPPING_PERFORMANCE_VIEW = Stream(
    name="shopping_performance_view",
    table=TABLE,
    mode="ranged",
    query=f"""SELECT shopping_performance_view.resource_name,
       metrics.impressions,
       metrics.clicks,
       metrics.cost_micros,
       metrics.conversions,
       metrics.conversions_value,
       segments.date
FROM shopping_performance_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("cost_micros", "INT64", "NULLABLE"),
        ("conversions", "FLOAT64", "NULLABLE"),
        ("conversions_value", "FLOAT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

ASSET_GROUP_SIGNAL = Stream(
    name="asset_group_signal",
    table=SIGNAL_TABLE,
    mode="snapshot",
    query="""SELECT asset_group_signal.resource_name,
       asset_group_signal.asset_group,
       asset_group_signal.audience.audience,
       asset_group_signal.search_theme.text
FROM asset_group_signal""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("asset_group", "STRING", "NULLABLE"),
        ("audience", "STRING", "NULLABLE"),
        ("search_theme_text", "STRING", "NULLABLE"),
    ],
    merge_keys=("resource_name",),
)

ASSET_GROUP_PRODUCT_GROUP_VIEW = Stream(
    name="asset_group_product_group_view",
    table=ASSET_GROUP_PRODUCT_TABLE,
    mode="ranged",
    query=f"""SELECT asset_group_product_group_view.resource_name,
       asset_group_product_group_view.asset_group,
       metrics.impressions,
       metrics.clicks,
       segments.date
FROM asset_group_product_group_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("asset_group", "STRING", "NULLABLE"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

PRODUCT_GROUP_VIEW = Stream(
    name="product_group_view",
    table=PRODUCT_GROUP_TABLE,
    mode="ranged",
    query=f"""SELECT product_group_view.resource_name,
       metrics.impressions,
       metrics.clicks,
       segments.date
FROM product_group_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

# The order run_streams() consumes them in; `main.py` splices this list in with
# the other four resource groups.
STREAMS = [
    SHOPPING_PERFORMANCE_VIEW,
    ASSET_GROUP_SIGNAL,
    ASSET_GROUP_PRODUCT_GROUP_VIEW,
    PRODUCT_GROUP_VIEW,
]

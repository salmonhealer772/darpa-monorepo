"""Search-term / placement / landing-page granularity -> `google_ads.*`.

B3 of the 2026-11-28 stream expansion. Seven resources, all read-only on the Ads
account — the literal "who exactly clicked what":

  * search_term_view               (ranged)  — the queries people typed, per ad group
  * campaign_search_term_view      (ranged)  — campaign-level search terms (incl. auto/PMax)
  * paid_organic_search_term_view  (ranged)  — paid vs organic term overlap
  * detail_placement_view          (ranged)  — exact site/YouTube/app placements
  * landing_page_view              (ranged)  — landing pages clicks hit (unexpanded URL)
  * expanded_landing_page_view     (ranged)  — same, after expansion/final URL
  * display_keyword_view           (ranged)  — Display keyword metrics

Everything goes through the frozen contract in `streams.framework`:

    Stream(name, table, mode, query, schema, merge_keys, days=30, defaults={})
    run_streams(streams)  ->  {name: rows}

`ranged` means the GAQL already carries `WHERE segments.date DURING LAST_{days}_DAYS`,
so the framework runs each query once and MERGE-writes the rows on `merge_keys`
(idempotent by day). The framework adds `customer_id` and `last_seen_at`.

Schema column names follow the shipped convention: the resource prefix
(`search_term_view.`), `metrics.` and `segments.` prefixes are stripped, and any
remaining dotted path is flattened with `_`. Hence `segments.date` -> `date`,
`search_term_view.search_term` -> `search_term`, `campaign.id` -> `campaign_id`.

Two fields the v23 API rejects (verified live 2026-11-28) are deliberately absent:
`campaign_search_term_view.status` and `display_keyword_view.keyword` both return
UNRECOGNIZED_FIELD in Google Ads API v23. The rows are kept; only those columns
are dropped (display_keyword_view is keyed on its resource_name instead).

Empty results are legitimate here: this account runs no Display campaigns, so
`display_keyword_view` and `detail_placement_view` may return 0 rows. The
framework logs and continues on empty — that is not an error.

PII: search terms are user-typed and can contain names/emails. Nothing in this
module logs a search term; only counts.
"""
from __future__ import annotations

import os

from streams.framework import Stream

DATASET = os.environ.get("ADS_DATASET", "google_ads")

DAYS = 30


def _table(name: str) -> str:
    # `run_streams` prefixes the project itself, so `table` is dataset.table.
    return f"{DATASET}.{name}"


SEARCH_TERM_VIEW = Stream(
    name="search_term_view",
    table=_table("search_term_view"),
    mode="ranged",
    query=f"""SELECT campaign.id,
       campaign.name,
       ad_group.id,
       search_term_view.search_term,
       search_term_view.status,
       metrics.impressions,
       metrics.clicks,
       metrics.cost_micros,
       metrics.conversions,
       segments.date
FROM search_term_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("campaign_id", "STRING", "NULLABLE"),
        ("campaign_name", "STRING", "NULLABLE"),
        ("ad_group_id", "STRING", "NULLABLE"),
        ("search_term", "STRING", "REQUIRED"),
        ("status", "STRING", "NULLABLE"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("cost_micros", "INT64", "NULLABLE"),
        ("conversions", "FLOAT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("search_term", "ad_group_id", "campaign_id", "date"),
    days=DAYS,
)

CAMPAIGN_SEARCH_TERM_VIEW = Stream(
    name="campaign_search_term_view",
    table=_table("campaign_search_term_view"),
    mode="ranged",
    # No campaign_search_term_view.status: UNRECOGNIZED_FIELD in v23.
    query=f"""SELECT campaign.id,
       campaign.name,
       campaign_search_term_view.search_term,
       metrics.impressions,
       metrics.clicks,
       metrics.cost_micros,
       metrics.conversions,
       segments.date
FROM campaign_search_term_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("campaign_id", "STRING", "NULLABLE"),
        ("campaign_name", "STRING", "NULLABLE"),
        ("search_term", "STRING", "REQUIRED"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("cost_micros", "INT64", "NULLABLE"),
        ("conversions", "FLOAT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("search_term", "campaign_id", "date"),
    days=DAYS,
)

PAID_ORGANIC_SEARCH_TERM_VIEW = Stream(
    name="paid_organic_search_term_view",
    table=_table("paid_organic_search_term_view"),
    mode="ranged",
    query=f"""SELECT campaign.id,
       paid_organic_search_term_view.search_term,
       metrics.impressions,
       metrics.clicks,
       segments.date
FROM paid_organic_search_term_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("campaign_id", "STRING", "NULLABLE"),
        ("search_term", "STRING", "REQUIRED"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("search_term", "campaign_id", "date"),
    days=DAYS,
)

DETAIL_PLACEMENT_VIEW = Stream(
    name="detail_placement_view",
    table=_table("detail_placement_view"),
    mode="ranged",
    query=f"""SELECT detail_placement_view.resource_name,
       detail_placement_view.placement,
       detail_placement_view.display_name,
       detail_placement_view.group_placement_target_url,
       metrics.impressions,
       metrics.clicks,
       segments.date
FROM detail_placement_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("placement", "STRING", "NULLABLE"),
        ("display_name", "STRING", "NULLABLE"),
        ("group_placement_target_url", "STRING", "NULLABLE"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

LANDING_PAGE_VIEW = Stream(
    name="landing_page_view",
    table=_table("landing_page_view"),
    mode="ranged",
    query=f"""SELECT landing_page_view.resource_name,
       landing_page_view.unexpanded_final_url,
       metrics.impressions,
       metrics.clicks,
       segments.date
FROM landing_page_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("unexpanded_final_url", "STRING", "NULLABLE"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

EXPANDED_LANDING_PAGE_VIEW = Stream(
    name="expanded_landing_page_view",
    table=_table("expanded_landing_page_view"),
    mode="ranged",
    query=f"""SELECT expanded_landing_page_view.resource_name,
       expanded_landing_page_view.expanded_final_url,
       metrics.impressions,
       metrics.clicks,
       segments.date
FROM expanded_landing_page_view
WHERE segments.date DURING LAST_{DAYS}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("expanded_final_url", "STRING", "NULLABLE"),
        ("impressions", "INT64", "NULLABLE"),
        ("clicks", "INT64", "NULLABLE"),
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

DISPLAY_KEYWORD_VIEW = Stream(
    name="display_keyword_view",
    table=_table("display_keyword_view"),
    mode="ranged",
    # No display_keyword_view.keyword: UNRECOGNIZED_FIELD in v23 (resource_name only).
    query=f"""SELECT display_keyword_view.resource_name,
       metrics.impressions,
       metrics.clicks,
       segments.date
FROM display_keyword_view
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
    SEARCH_TERM_VIEW,
    CAMPAIGN_SEARCH_TERM_VIEW,
    PAID_ORGANIC_SEARCH_TERM_VIEW,
    DETAIL_PLACEMENT_VIEW,
    LANDING_PAGE_VIEW,
    EXPANDED_LANDING_PAGE_VIEW,
    DISPLAY_KEYWORD_VIEW,
]

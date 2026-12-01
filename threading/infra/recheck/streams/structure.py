"""Google Ads campaign **structure** resources -> `google_ads.*`.

What is actually running in the account: campaigns, ad groups, ads, keywords and
other criteria, budgets, bidding strategies, and the creative assets (plus the
asset-group layer Performance Max uses). Everything here is read-only against
the Ads API and MERGE-idempotent in BigQuery.

Column naming: every column is the flattened GAQL field path in snake_case,
exactly as `framework._flatten` produces it (`campaign.id` -> `campaign_id`,
`metrics.cost_micros` -> `metrics_cost_micros`, `segments.date` ->
`segments_date`). Explicit full paths rather than bare leaves so that rows which
carry several ids (`campaign.id` + `ad_group.id`) never resolve ambiguously.

Notes on two deliberate deviations from the brief's shorthand merge keys:

* `ad_group_criterion` merges on (ad_group_id, criterion_id) and
  `campaign_criterion` on (campaign_id, criterion_id). Criterion ids are only
  unique *within* their parent: merging on criterion_id alone collapses 8614
  ad-group criteria to 3566 rows and 5415 campaign criteria to 3007 (verified
  live 2026-11-28), silently losing rows.
* `campaign.start_date` / `campaign.end_date` are UNRECOGNIZED_FIELD in Ads API
  v23 (verified live); they are dropped and the row is kept, per the brief.
"""
try:  # imported as `streams.structure`
    from .framework import Stream
except ImportError:  # imported as a top-level module
    from framework import Stream

METRICS = [
    ("metrics_impressions", "INT64", "NULLABLE"),
    ("metrics_clicks", "INT64", "NULLABLE"),
    ("metrics_cost_micros", "INT64", "NULLABLE"),
    ("metrics_conversions", "FLOAT64", "NULLABLE"),
    ("metrics_conversions_value", "FLOAT64", "NULLABLE"),
]

STREAMS = [
    Stream(
        name="campaign",
        table="google_ads.campaign",
        mode="ranged",
        query=(
            "SELECT campaign.id, campaign.name, campaign.status, "
            "campaign.advertising_channel_type, campaign.serving_status, "
            "metrics.impressions, metrics.clicks, metrics.cost_micros, "
            "metrics.conversions, metrics.conversions_value, segments.date "
            "FROM campaign WHERE segments.date DURING LAST_30_DAYS"
        ),
        schema=[
            ("campaign_id", "INT64", "REQUIRED"),
            ("campaign_name", "STRING", "NULLABLE"),
            ("campaign_status", "STRING", "NULLABLE"),
            ("campaign_advertising_channel_type", "STRING", "NULLABLE"),
            ("campaign_serving_status", "STRING", "NULLABLE"),
            *METRICS,
            ("segments_date", "DATE", "REQUIRED"),
        ],
        merge_keys=["campaign_id", "segments_date"],
    ),
    Stream(
        name="ad_group",
        table="google_ads.ad_group",
        mode="ranged",
        query=(
            "SELECT campaign.id, ad_group.id, ad_group.name, ad_group.status, "
            "ad_group.type, metrics.impressions, metrics.clicks, "
            "metrics.cost_micros, metrics.conversions, "
            "metrics.conversions_value, segments.date "
            "FROM ad_group WHERE segments.date DURING LAST_30_DAYS"
        ),
        schema=[
            ("campaign_id", "INT64", "NULLABLE"),
            ("ad_group_id", "INT64", "REQUIRED"),
            ("ad_group_name", "STRING", "NULLABLE"),
            ("ad_group_status", "STRING", "NULLABLE"),
            ("ad_group_type", "STRING", "NULLABLE"),
            *METRICS,
            ("segments_date", "DATE", "REQUIRED"),
        ],
        merge_keys=["ad_group_id", "segments_date"],
    ),
    Stream(
        name="ad_group_ad",
        table="google_ads.ad_group_ad",
        mode="ranged",
        query=(
            "SELECT ad_group.id, ad_group_ad.ad.id, ad_group_ad.status, "
            "ad_group_ad.ad.type, ad_group_ad.ad.final_urls, "
            "metrics.impressions, metrics.clicks, metrics.cost_micros, "
            "metrics.conversions, metrics.conversions_value, segments.date "
            "FROM ad_group_ad WHERE segments.date DURING LAST_30_DAYS"
        ),
        schema=[
            ("ad_group_id", "INT64", "NULLABLE"),
            ("ad_group_ad_ad_id", "INT64", "REQUIRED"),
            ("ad_group_ad_status", "STRING", "NULLABLE"),
            ("ad_group_ad_ad_type", "STRING", "NULLABLE"),
            # Repeated in the API; _flatten keeps the list, _coerce JSON-encodes it.
            ("ad_group_ad_ad_final_urls", "STRING", "NULLABLE"),
            *METRICS,
            ("segments_date", "DATE", "REQUIRED"),
        ],
        merge_keys=["ad_group_ad_ad_id", "segments_date"],
    ),
    Stream(
        name="ad_group_criterion",
        table="google_ads.ad_group_criterion",
        mode="snapshot",
        query=(
            "SELECT ad_group.id, ad_group_criterion.criterion_id, "
            "ad_group_criterion.keyword.text, "
            "ad_group_criterion.keyword.match_type, ad_group_criterion.type, "
            "ad_group_criterion.status, "
            "ad_group_criterion.quality_info.quality_score "
            "FROM ad_group_criterion"
        ),
        schema=[
            ("ad_group_id", "INT64", "REQUIRED"),
            ("ad_group_criterion_criterion_id", "INT64", "REQUIRED"),
            ("ad_group_criterion_keyword_text", "STRING", "NULLABLE"),
            ("ad_group_criterion_keyword_match_type", "STRING", "NULLABLE"),
            ("ad_group_criterion_type", "STRING", "NULLABLE"),
            ("ad_group_criterion_status", "STRING", "NULLABLE"),
            ("ad_group_criterion_quality_info_quality_score", "INT64", "NULLABLE"),
        ],
        merge_keys=["ad_group_id", "ad_group_criterion_criterion_id"],
    ),
    Stream(
        name="campaign_criterion",
        table="google_ads.campaign_criterion",
        mode="snapshot",
        query=(
            "SELECT campaign.id, campaign_criterion.criterion_id, "
            "campaign_criterion.type, campaign_criterion.status, "
            "campaign_criterion.keyword.text FROM campaign_criterion"
        ),
        schema=[
            ("campaign_id", "INT64", "REQUIRED"),
            ("campaign_criterion_criterion_id", "INT64", "REQUIRED"),
            ("campaign_criterion_type", "STRING", "NULLABLE"),
            ("campaign_criterion_status", "STRING", "NULLABLE"),
            ("campaign_criterion_keyword_text", "STRING", "NULLABLE"),
        ],
        merge_keys=["campaign_id", "campaign_criterion_criterion_id"],
    ),
    Stream(
        name="campaign_budget",
        table="google_ads.campaign_budget",
        mode="snapshot",
        query=(
            "SELECT campaign_budget.resource_name, campaign_budget.name, "
            "campaign_budget.amount_micros, campaign_budget.status "
            "FROM campaign_budget"
        ),
        schema=[
            ("campaign_budget_resource_name", "STRING", "REQUIRED"),
            ("campaign_budget_name", "STRING", "NULLABLE"),
            ("campaign_budget_amount_micros", "INT64", "NULLABLE"),
            ("campaign_budget_status", "STRING", "NULLABLE"),
        ],
        merge_keys=["campaign_budget_resource_name"],
    ),
    Stream(
        name="bidding_strategy",
        table="google_ads.bidding_strategy",
        mode="snapshot",
        query=(
            "SELECT bidding_strategy.resource_name, bidding_strategy.name, "
            "bidding_strategy.type, bidding_strategy.status FROM bidding_strategy"
        ),
        schema=[
            ("bidding_strategy_resource_name", "STRING", "REQUIRED"),
            ("bidding_strategy_name", "STRING", "NULLABLE"),
            ("bidding_strategy_type", "STRING", "NULLABLE"),
            ("bidding_strategy_status", "STRING", "NULLABLE"),
        ],
        merge_keys=["bidding_strategy_resource_name"],
    ),
    Stream(
        name="asset",
        table="google_ads.asset",
        mode="snapshot",
        query=(
            "SELECT asset.resource_name, asset.name, asset.type, "
            "asset.text_asset.text, asset.image_asset.full_size.url FROM asset"
        ),
        schema=[
            ("asset_resource_name", "STRING", "REQUIRED"),
            ("asset_name", "STRING", "NULLABLE"),
            ("asset_type", "STRING", "NULLABLE"),
            ("asset_text_asset_text", "STRING", "NULLABLE"),
            ("asset_image_asset_full_size_url", "STRING", "NULLABLE"),
        ],
        merge_keys=["asset_resource_name"],
    ),
    Stream(
        name="asset_group",
        table="google_ads.asset_group",
        mode="snapshot",
        query=(
            "SELECT asset_group.resource_name, asset_group.name, "
            "asset_group.status, asset_group.campaign FROM asset_group"
        ),
        schema=[
            ("asset_group_resource_name", "STRING", "REQUIRED"),
            ("asset_group_name", "STRING", "NULLABLE"),
            ("asset_group_status", "STRING", "NULLABLE"),
            ("asset_group_campaign", "STRING", "NULLABLE"),
        ],
        merge_keys=["asset_group_resource_name"],
    ),
    Stream(
        name="asset_group_asset",
        table="google_ads.asset_group_asset",
        mode="snapshot",
        query=(
            "SELECT asset_group_asset.resource_name, "
            "asset_group_asset.asset_group, asset_group_asset.asset, "
            "asset_group_asset.field_type FROM asset_group_asset"
        ),
        schema=[
            ("asset_group_asset_resource_name", "STRING", "REQUIRED"),
            ("asset_group_asset_asset_group", "STRING", "NULLABLE"),
            ("asset_group_asset_asset", "STRING", "NULLABLE"),
            ("asset_group_asset_field_type", "STRING", "NULLABLE"),
        ],
        merge_keys=["asset_group_asset_resource_name"],
    ),
    Stream(
        name="ad_group_ad_asset_view",
        table="google_ads.ad_group_ad_asset_view",
        mode="ranged",
        query=(
            "SELECT ad_group_ad_asset_view.resource_name, ad_group.id, asset.id, "
            "ad_group_ad_asset_view.field_type, metrics.impressions, "
            "segments.date FROM ad_group_ad_asset_view "
            "WHERE segments.date DURING LAST_30_DAYS"
        ),
        schema=[
            ("ad_group_ad_asset_view_resource_name", "STRING", "REQUIRED"),
            ("ad_group_id", "INT64", "NULLABLE"),
            ("asset_id", "INT64", "NULLABLE"),
            ("ad_group_ad_asset_view_field_type", "STRING", "NULLABLE"),
            ("metrics_impressions", "INT64", "NULLABLE"),
            ("segments_date", "DATE", "REQUIRED"),
        ],
        merge_keys=["ad_group_ad_asset_view_resource_name", "segments_date"],
    ),
]

# darpa-pipeline:google_ads

## Tables

| Name | Columns | Description | Type |
| ---- | ------- | ------- | ---- |
| [ad_group](ad_group.md) | 13 | Google Ads ad_group stream (ranged); MERGE-idempotent on ad_group_id, segments_date. Source: googleAds:searchStream. | TABLE |
| [ad_group_ad](ad_group_ad.md) | 13 | Google Ads ad_group_ad stream (ranged); MERGE-idempotent on ad_group_ad_ad_id, segments_date. Source: googleAds:searchStream. | TABLE |
| [ad_group_ad_asset_view](ad_group_ad_asset_view.md) | 8 | Google Ads ad_group_ad_asset_view stream (ranged); MERGE-idempotent on ad_group_ad_asset_view_resource_name, segments_date. Source: googleAds:searchStream. | TABLE |
| [ad_group_audience_view](ad_group_audience_view.md) | 10 | Google Ads ad_group_audience_view stream (ranged); MERGE-idempotent on ad_group_audience_view_resource_name, date. Source: googleAds:searchStream. | TABLE |
| [ad_group_criterion](ad_group_criterion.md) | 9 | Google Ads ad_group_criterion stream (snapshot); MERGE-idempotent on ad_group_id, ad_group_criterion_criterion_id. Source: googleAds:searchStream. | TABLE |
| [age_range_view](age_range_view.md) | 9 | Google Ads age_range_view stream (ranged); MERGE-idempotent on age_range_view_resource_name, date. Source: googleAds:searchStream. | TABLE |
| [asset](asset.md) | 7 | Google Ads asset stream (snapshot); MERGE-idempotent on asset_resource_name. Source: googleAds:searchStream. | TABLE |
| [asset_group](asset_group.md) | 6 | Google Ads asset_group stream (snapshot); MERGE-idempotent on asset_group_resource_name. Source: googleAds:searchStream. | TABLE |
| [asset_group_asset](asset_group_asset.md) | 6 | Google Ads asset_group_asset stream (snapshot); MERGE-idempotent on asset_group_asset_resource_name. Source: googleAds:searchStream. | TABLE |
| [asset_group_product_group_view](asset_group_product_group_view.md) | 7 | Google Ads asset_group_product_group_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [asset_group_signal](asset_group_signal.md) | 6 | Google Ads asset_group_signal stream (snapshot); MERGE-idempotent on resource_name. Source: googleAds:searchStream. | TABLE |
| [audience](audience.md) | 8 | Google Ads audience stream (snapshot); MERGE-idempotent on resource_name. Source: googleAds:searchStream. | TABLE |
| [bidding_strategy](bidding_strategy.md) | 6 | Google Ads bidding_strategy stream (snapshot); MERGE-idempotent on bidding_strategy_resource_name. Source: googleAds:searchStream. | TABLE |
| [campaign](campaign.md) | 13 | Google Ads campaign stream (ranged); MERGE-idempotent on campaign_id, segments_date. Source: googleAds:searchStream. | TABLE |
| [campaign_audience_view](campaign_audience_view.md) | 10 | Google Ads campaign_audience_view stream (ranged); MERGE-idempotent on campaign_audience_view_resource_name, date. Source: googleAds:searchStream. | TABLE |
| [campaign_budget](campaign_budget.md) | 6 | Google Ads campaign_budget stream (snapshot); MERGE-idempotent on campaign_budget_resource_name. Source: googleAds:searchStream. | TABLE |
| [campaign_criterion](campaign_criterion.md) | 7 | Google Ads campaign_criterion stream (snapshot); MERGE-idempotent on campaign_id, campaign_criterion_criterion_id. Source: googleAds:searchStream. | TABLE |
| [campaign_search_term_view](campaign_search_term_view.md) | 10 | Google Ads campaign_search_term_view stream (ranged); MERGE-idempotent on search_term, campaign_id, date. Source: googleAds:searchStream. | TABLE |
| [click_view](click_view.md) | 8 | Google Ads click_view stream (single_day); MERGE-idempotent on gclid, date. Source: googleAds:searchStream. | TABLE |
| [conversion_action](conversion_action.md) | 8 | Google Ads conversion_action stream (snapshot); MERGE-idempotent on resource_name. Source: googleAds:searchStream. | TABLE |
| [customer](customer.md) | 9 | Google Ads customer stream (snapshot); MERGE-idempotent on id. Source: googleAds:searchStream. | TABLE |
| [customer_client](customer_client.md) | 7 | Google Ads customer_client stream (snapshot); MERGE-idempotent on id. Source: googleAds:searchStream. | TABLE |
| [customer_user_access](customer_user_access.md) | 5 | Google Ads customer_user_access stream (snapshot); MERGE-idempotent on email_address. Source: googleAds:searchStream. | TABLE |
| [detail_placement_view](detail_placement_view.md) | 9 | Google Ads detail_placement_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [display_keyword_view](display_keyword_view.md) | 6 | Google Ads display_keyword_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [distance_view](distance_view.md) | 9 | Google Ads distance_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [expanded_landing_page_view](expanded_landing_page_view.md) | 7 | Google Ads expanded_landing_page_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [gender_view](gender_view.md) | 9 | Google Ads gender_view stream (ranged); MERGE-idempotent on gender_view_resource_name, date. Source: googleAds:searchStream. | TABLE |
| [geographic_view](geographic_view.md) | 10 | Google Ads geographic_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [landing_page_view](landing_page_view.md) | 7 | Google Ads landing_page_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [location_view](location_view.md) | 10 | Google Ads location_view stream (ranged); MERGE-idempotent on location_view_resource_name, date. Source: googleAds:searchStream. | TABLE |
| [paid_organic_search_term_view](paid_organic_search_term_view.md) | 7 | Google Ads paid_organic_search_term_view stream (ranged); MERGE-idempotent on search_term, campaign_id, date. Source: googleAds:searchStream. | TABLE |
| [product_group_view](product_group_view.md) | 6 | Google Ads product_group_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [search_term_view](search_term_view.md) | 12 | Google Ads search_term_view stream (ranged); MERGE-idempotent on search_term, ad_group_id, campaign_id, date. Source: googleAds:searchStream. | TABLE |
| [shopping_performance_view](shopping_performance_view.md) | 9 | Google Ads shopping_performance_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [topic_view](topic_view.md) | 9 | Google Ads topic_view stream (ranged); MERGE-idempotent on resource_name, date. Source: googleAds:searchStream. | TABLE |
| [user_interest](user_interest.md) | 6 | Google Ads user_interest stream (snapshot); MERGE-idempotent on resource_name. Source: googleAds:searchStream. | TABLE |

## Relations

![er](schema.svg)

---

> Generated by [tbls](https://github.com/k1LoW/tbls)
